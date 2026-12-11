"""Financial years, budget versions, actuals and budget-vs-actual variance (spec 16.1)."""
import uuid
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    ActualCost, Budget, BudgetLine, BusinessUnit, CostCentre, Country, Department, Division, Employee,
    FinancialYear, ForecastPeriod, ForecastVersion, LegalEntity,
)
from app.core.scope import as_scope
from app.schemas.finance import LineInput
from app.services.employee_service import DomainError, NotFound, _Lookup
from app.services.fx_conversion_service import Converter, convert, fx_note, money

ZERO = Decimal(0)
VARIANCE_REPORT = "budget_variance"
DIM_MODELS = {"business_unit": (BusinessUnit, "business_unit_id"), "division": (Division, "division_id"),
              "department": (Department, "department_id"), "legal_entity": (LegalEntity, "legal_entity_id"),
              "country": (Country, "country_id"), "cost_centre": (CostCentre, "cost_centre_id")}
GROUP_BYS = (*DIM_MODELS, "category")


# ---------------- years ----------------
def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    return date(d.year + m // 12, m % 12 + 1, 1)


def year_periods(y: FinancialYear) -> list[str]:
    return [f"{(d := _add_months(y.start_date, i)).year}-{d.month:02d}" for i in range(12)]


def create_year(session: Session, label: str, start: date, actor: uuid.UUID) -> FinancialYear:
    if start.day != 1:
        raise DomainError("A financial year starts on the first day of a month")
    end = _add_months(start, 12)
    if session.scalar(select(FinancialYear.id).where(FinancialYear.label == label)):
        raise DomainError(f"Financial year already exists: {label}")
    if session.scalar(select(FinancialYear.id).where(FinancialYear.start_date < end, FinancialYear.end_date > start)):
        raise DomainError("The financial year overlaps an existing one")
    y = FinancialYear(label=label, start_date=start, end_date=end, created_by=actor)
    session.add(y)
    session.flush()
    return y


def get_year(session: Session, label: str) -> FinancialYear:
    y = session.scalars(select(FinancialYear).where(FinancialYear.label == label)).first()
    if y is None:
        raise NotFound(label)
    return y


def year_for(session: Session, d: date) -> FinancialYear | None:
    return session.scalars(select(FinancialYear).where(FinancialYear.start_date <= d, FinancialYear.end_date > d)).first()


def year_view(y: FinancialYear) -> dict[str, Any]:
    return {"label": y.label, "start_date": y.start_date, "end_date": y.end_date, "periods": year_periods(y)}


# ---------------- lines (shared by budgets and actuals) ----------------
def _code_pk(session: Session, model, code: str | None, label: str):
    if code is None:
        return None
    row = session.scalars(select(model).where(model.code == code)).first()
    if row is None:
        raise DomainError(f"Unknown {label}: {code}")
    return row


def allowed_currencies(session: Session) -> set[str]:
    return set(session.scalars(select(Country.currency_code))) | {"USD"}


def line_values(session: Session, ln: LineInput) -> dict[str, Any]:
    bu = _code_pk(session, BusinessUnit, ln.business_unit, "business unit")
    div = _code_pk(session, Division, ln.division, "division")
    dep = _code_pk(session, Department, ln.department, "department")
    if div and div.business_unit_id != bu.id:
        raise DomainError("Division does not belong to the business unit")
    if dep and (not div or dep.division_id != div.id):
        raise DomainError("Department must belong to the stated division")
    if ln.currency_code not in allowed_currencies(session):
        raise DomainError(f"Currency must be USD or a configured country currency: {ln.currency_code}")
    vals: dict[str, Any] = {"business_unit_id": bu.id, "division_id": div.id if div else None,
                            "department_id": dep.id if dep else None}
    for name, model, col in (("legal_entity", LegalEntity, "legal_entity_id"), ("country", Country, "country_id"),
                             ("cost_centre", CostCentre, "cost_centre_id")):
        row = _code_pk(session, model, getattr(ln, name), name.replace("_", " "))
        vals[col] = row.id if row else None
    for eid, col in ((ln.slt_member_employee_id, "slt_member_pk"), (ln.exco_employee_id, "exco_pk")):
        pk = session.scalar(select(Employee.id).where(Employee.employee_id == eid)) if eid else None
        if eid and pk is None:
            raise DomainError(f"Unknown employee: {eid}")
        vals[col] = pk
    vals |= {"period": ln.period, "category": ln.category, "currency_code": ln.currency_code, "amount": ln.amount}
    vals["line_key"] = "|".join([ln.period, ln.category, *(str(vals[c] or "") for c in (
        "business_unit_id", "division_id", "department_id", "legal_entity_id", "country_id", "cost_centre_id",
        "slt_member_pk", "exco_pk"))])
    return vals


def _build(session: Session, lines: list[LineInput], allowed: set[str] | None) -> list[dict[str, Any]]:
    out, seen = [], set()
    for i, ln in enumerate(lines, start=1):
        try:
            v = line_values(session, ln)
            if allowed is not None and ln.period not in allowed:
                raise DomainError(f"Period {ln.period} is outside the financial year")
        except DomainError as exc:
            raise DomainError(f"Line {i}: {exc}") from None
        if v["line_key"] in seen:
            raise DomainError(f"Line {i}: duplicate of an earlier line (same period, category and dimensions)")
        seen.add(v["line_key"])
        out.append(v)
    return out


# ---------------- budgets ----------------
def get_budget(session: Session, ref: str) -> Budget:
    b = session.scalars(select(Budget).where(Budget.budget_ref == ref)).first()
    if b is None:
        raise NotFound(ref)
    return b


def create_budget(session: Session, year: FinancialYear, actor: uuid.UUID) -> Budget:
    if session.scalar(select(Budget.id).where(Budget.year_pk == year.id,
                                              Budget.status.in_(("draft", "pending_approval")))):
        raise DomainError("This year already has an open budget version; finish or cancel it first")
    n = (session.scalar(select(func.max(Budget.version)).where(Budget.year_pk == year.id)) or 0) + 1
    b = Budget(budget_ref=f"BUD-{year.label}-v{n}", year_pk=year.id, version=n, created_by=actor,
               contributors=[str(actor)])
    session.add(b)
    session.flush()
    return b


def _contribute(b: Budget, actor: uuid.UUID | None) -> None:
    if actor is not None and str(actor) not in (b.contributors or []):
        b.contributors = [*(b.contributors or []), str(actor)]  # reassign so the JSON change is tracked


def set_lines(session: Session, b: Budget, lines: list[LineInput], actor: uuid.UUID | None = None) -> int:
    if b.status != "draft":
        raise DomainError(f"Budget is '{b.status}': only a draft can be edited; raise a new version")
    year = session.get(FinancialYear, b.year_pk)
    rows = _build(session, lines, set(year_periods(year)))
    for old in session.scalars(select(BudgetLine).where(BudgetLine.budget_pk == b.id)):
        session.delete(old)
    session.flush()
    session.add_all([BudgetLine(budget_pk=b.id, **r) for r in rows])
    _contribute(b, actor)
    session.flush()
    return len(rows)


def line_count(session: Session, b: Budget) -> int:
    return session.scalar(select(func.count()).select_from(BudgetLine).where(BudgetLine.budget_pk == b.id)) or 0


def approve_budget(session: Session, b: Budget) -> None:
    from datetime import UTC, datetime

    from app.core.audit import record_audit

    if b.status != "pending_approval":
        raise DomainError(f"Budget is '{b.status}': only a budget pending approval can be approved")
    for old in session.scalars(select(Budget).where(Budget.year_pk == b.year_pk, Budget.status == "approved")):
        old.status = "superseded"  # version history is kept, never deleted
        record_audit(session, action="supersede", object_type="budget", object_id=old.budget_ref,
                     after={"superseded_by": b.budget_ref}, source="approval")
    b.status, b.approved_at = "approved", datetime.now(UTC)


def check_append(session: Session, b: Budget, lines: list[LineInput]) -> None:
    if b.status != "draft":
        raise DomainError(f"{b.budget_ref} is '{b.status}': lines can only be added to a draft")
    year = session.get(FinancialYear, b.year_pk)
    rows = _build(session, lines, set(year_periods(year)))
    existing = set(session.scalars(select(BudgetLine.line_key).where(BudgetLine.budget_pk == b.id)))
    clash = [r["line_key"] for r in rows if r["line_key"] in existing]
    if clash:
        raise DomainError(f"{len(clash)} line(s) already exist in {b.budget_ref}; imports only add")


def append_lines(session: Session, b: Budget, lines: list[LineInput], actor: uuid.UUID | None = None) -> int:
    check_append(session, b, lines)
    _contribute(b, actor)
    year = session.get(FinancialYear, b.year_pk)
    session.add_all([BudgetLine(budget_pk=b.id, **r) for r in _build(session, lines, set(year_periods(year)))])
    session.flush()
    return len(lines)


def check_actuals(session: Session, lines: list[LineInput]) -> None:
    _inside_a_year(session, lines)
    rows = _build(session, lines, None)
    if session.scalar(select(ActualCost.id).where(ActualCost.line_key.in_([r["line_key"] for r in rows])).limit(1)):
        raise DomainError("Some rows already exist for the same period, category and dimensions; actuals are never overwritten")


def approved_budget(session: Session, year: FinancialYear) -> Budget | None:
    return session.scalars(select(Budget).where(Budget.year_pk == year.id, Budget.status == "approved")).first()


def _in(model, scope):
    """Filter clause limiting rows of a dimensioned table to a scope (None = no limit). A table with no legal entity
    column (forecast periods) matches an entity scope never: those figures are not split by entity."""
    if scope is None:
        return sa.true()
    return as_scope(scope).clause(model.business_unit_id, getattr(model, "division_id", model.business_unit_id),
                                  getattr(model, "legal_entity_id", None))


def budget_view(session: Session, b: Budget, with_lines: bool = False, scope=None) -> dict[str, Any]:
    year = session.get(FinancialYear, b.year_pk)
    n = session.scalar(select(func.count()).select_from(BudgetLine).where(
        BudgetLine.budget_pk == b.id, _in(BudgetLine, scope)))
    out = {"budget_ref": b.budget_ref, "year": year.label, "version": b.version, "status": b.status, "lines": n,
           "approved_at": b.approved_at}
    if with_lines:
        lk = _Lookup(session)
        out["line_items"] = [_line_out(session, r, lk) for r in session.scalars(
            select(BudgetLine).where(BudgetLine.budget_pk == b.id, _in(BudgetLine, scope))
            .order_by(BudgetLine.period, BudgetLine.category))]
    return out


def _dims_out(r, lk: _Lookup) -> dict[str, Any]:
    return {k: lk.code(m, getattr(r, col)) for k, (m, col) in DIM_MODELS.items()}


def _line_out(session: Session, r, lk: _Lookup) -> dict[str, Any]:
    return {"period": r.period, "category": r.category, **_dims_out(r, lk), "currency_code": r.currency_code,
            "amount": str(r.amount)}


# ---------------- actuals ----------------
def _inside_a_year(session: Session, lines: list[LineInput]) -> None:
    years = list(session.scalars(select(FinancialYear)))
    covered = {p for y in years for p in year_periods(y)}
    bad = sorted({ln.period for ln in lines} - covered)
    if bad:
        raise DomainError(f"Actuals must fall inside a defined financial year; no year covers: {', '.join(bad[:5])}")


def add_actuals(session: Session, lines: list[LineInput], source: str, actor: uuid.UUID) -> int:
    _inside_a_year(session, lines)
    rows = _build(session, lines, None)
    keys = [r["line_key"] for r in rows]
    existing = set(session.scalars(select(ActualCost.line_key).where(ActualCost.line_key.in_(keys))))
    if existing:
        raise DomainError(f"{len(existing)} row(s) already exist for the same period, category and dimensions; "
                          "actuals are never overwritten")
    session.add_all([ActualCost(source=source, created_by=actor, **r) for r in rows])
    session.flush()
    return len(rows)


# ---------------- variance ----------------
def _conv(session: Session, amount: Decimal, frm: str, to: str, as_at: date, notes: set[str], report: str) -> Decimal:
    c = convert(session, amount, frm, to, as_at, report)
    if c["fx"]:
        notes.add(fx_note(c["fx"], frm, to))
    return c["amount"]


def _pct(variance: Decimal, budget: Decimal) -> str | None:
    return str((variance / budget * 100).quantize(Decimal("0.01"), ROUND_HALF_UP)) if budget else None


def _filter_ids(session: Session, filters: dict[str, list[str]] | None) -> dict[str, list]:
    """Resolve filter codes to ids (a code that does not exist is refused, never ignored)."""
    out: dict[str, list] = {}
    for dim, codes in (filters or {}).items():
        if not codes:
            continue
        if dim == "category":
            out[dim] = list(codes)
            continue
        model = DIM_MODELS[dim][0]
        found = {c.code: c.id for c in session.scalars(select(model).where(model.code.in_(codes)))}
        missing = sorted(set(codes) - set(found))
        if missing:
            raise DomainError(f"Unknown {dim.replace('_', ' ')}: {', '.join(missing)}")
        out[dim] = [found[c] for c in codes if c in found]
    return out


def _keep(r, ids: dict[str, list], dims: tuple[str, ...]) -> bool:
    for dim, vals in ids.items():
        if dim in dims:
            attr = "category" if dim == "category" else DIM_MODELS[dim][1]
            if getattr(r, attr) not in vals:
                return False
    return True


def variance(session: Session, year: FinancialYear, group_by: str, currency: str, rate_date: date,
             scope=None, filters: dict[str, list[str]] | None = None) -> dict[str, Any]:
    ids = _filter_ids(session, filters)
    # Forecast rows carry only business unit and category, so grouping or filtering by any other
    # dimension leaves the forecast out (never guessed).
    forecast_dims = {"business_unit", "category"}
    forecast_ok = set(ids) <= forecast_dims and group_by in forecast_dims
    periods = year_periods(year)
    idx = {p: i for i, p in enumerate(periods)}
    lk = _Lookup(session)
    conv = Converter(session, currency, rate_date, VARIANCE_REPORT)
    bud = approved_budget(session, year)

    def key(r) -> str:
        return r.category if group_by == "category" else (lk.code(DIM_MODELS[group_by][0], getattr(
            r, DIM_MODELS[group_by][1])) or "(unassigned)")

    groups: dict[str, dict[str, list[Decimal]]] = defaultdict(lambda: {k: [ZERO] * 12 for k in ("budget", "actual", "forecast")})
    if bud:
        for r in session.scalars(select(BudgetLine).where(BudgetLine.budget_pk == bud.id,
                                                          _in(BudgetLine, scope))):
            if _keep(r, ids, (*DIM_MODELS, "category")):
                groups[key(r)]["budget"][idx[r.period]] += conv(r.amount, r.currency_code)
    for r in session.scalars(select(ActualCost).where(ActualCost.period.in_(periods),
                                                      _in(ActualCost, scope))):
        if _keep(r, ids, (*DIM_MODELS, "category")):
            groups[key(r)]["actual"][idx[r.period]] += conv(r.amount, r.currency_code)
    fc = latest_forecast(session)
    if fc is not None and forecast_ok:
        for r in session.scalars(select(ForecastPeriod).where(ForecastPeriod.forecast_pk == fc.id,
                                                              _in(ForecastPeriod, scope))):
            if r.period in idx and _keep(r, ids, ("business_unit", "category")):
                code = r.category if group_by == "category" else lk.code(BusinessUnit, r.business_unit_id)
                amt = conv(r.amount, fc.currency_code)
                groups[code]["forecast"][idx[r.period]] += amt
    rows, tot = [], {k: ZERO for k in ("budget", "actual", "forecast")}
    for name in sorted(groups):
        g = groups[name]
        var = [a - b for a, b in zip(g["actual"], g["budget"], strict=True)]
        rows.append({"group": name, **{k: [str(money(v)) for v in g[k]] for k in g}, "variance": [str(money(v)) for v in var],
                     "variance_pct": [_pct(v, b) for v, b in zip(var, g["budget"], strict=True)]})
        for k in tot:
            tot[k] += sum(g[k], ZERO)
    t_var = tot["actual"] - tot["budget"]
    cutoff = f"{rate_date.year}-{rate_date.month:02d}"
    month = lambda k: [sum((Decimal(r[k][i]) for r in rows), ZERO) for i in range(len(periods))]  # noqa: E731
    started = periods[0] <= cutoff  # a year that has not begun has no run rate to project
    return {"projection": run_rate_projection(periods, month("actual"), month("budget"), cutoff) if started else None,
            "cost_table": cost_table({"periods": periods, "groups": rows}, cutoff) if started else None,
            "year_end_forecast": (year_end_forecast(periods, month("actual"), month("forecast"), month("budget"), cutoff,
                                                    fc.forecast_ref if fc else None) if started and forecast_ok else None),
            "year": year.label, "periods": periods, "group_by": group_by, "currency": currency,
            "budget_ref": bud.budget_ref if bud else None, "forecast_ref": fc.forecast_ref if fc else None,
            "filters": {k: list(v) for k, v in (filters or {}).items() if v}, "forecast_available": forecast_ok,
            "rate_date": rate_date.isoformat(), "fx_notes": sorted(conv.notes), "groups": rows,
            "totals": {"budget": str(money(tot["budget"])), "actual": str(money(tot["actual"])),
                       "forecast": str(money(tot["forecast"])), "variance": str(money(t_var)),
                       "variance_pct": _pct(t_var, tot["budget"])}}


def latest_forecast(session: Session) -> ForecastVersion | None:
    return session.scalars(select(ForecastVersion).order_by(ForecastVersion.created_at.desc(),
                                                            ForecastVersion.forecast_ref.desc())).first()


RUN_RATE_MONTHS = 3  # the current run rate is the average of the latest three months of actuals


def run_rate_projection(periods: list[str], actual: list[Decimal], budget: list[Decimal], cutoff: str) -> dict[str, Any]:
    """Current run rate and projected financial-year end.

    Run rate = average monthly actual over the latest RUN_RATE_MONTHS months ending at the last month with
    actuals (on or before the as-at month). Projected year end = actuals to date + run rate x every month after
    the last actual month, so months not yet posted are projected, never assumed to be zero. A straight-line
    projection, not a forecast: it knows nothing of seasonality, hires or leavers.
    """
    done = [i for i, p in enumerate(periods) if p <= cutoff]
    last = max((i for i in done if actual[i] != 0), default=None)
    if last is None:
        return {"available": False, "reason": "No actuals have been posted yet this financial year, so there is no run rate."}
    first = min(i for i in done if actual[i] != 0)  # months before actuals began are not part of the run rate
    window = list(range(max(first, last - RUN_RATE_MONTHS + 1), last + 1))
    rate = sum((actual[i] for i in window), ZERO) / len(window)
    remaining = len(periods) - 1 - last
    to_date = sum((actual[i] for i in done), ZERO)
    projected = to_date + rate * remaining
    full_budget = sum(budget, ZERO)
    return {"available": True, "basis_periods": [periods[i] for i in window], "monthly_run_rate": str(money(rate)),
            "year_end_period": periods[-1], "months_remaining": remaining,
            "projected_fy_end": str(money(projected)),
            "full_year_budget": str(money(full_budget)) if full_budget else None,
            "projected_variance": str(money(projected - full_budget)) if full_budget else None,
            "projected_variance_pct": _pct(projected - full_budget, full_budget)}


def cost_table(v: dict[str, Any], cutoff: str) -> dict[str, Any]:
    """Per category and in total: full-year budget, year to date budget and actual, projected full-year cost at the
    current run rate (to the financial year end) and the variances. `v` is a `variance()` result."""
    periods = v["periods"]
    n = len(periods)
    done = [i for i, p in enumerate(periods) if p <= cutoff]

    def row(name: str, actual: list[Decimal], budget: list[Decimal]) -> dict[str, Any]:
        p = run_rate_projection(periods, actual, budget, cutoff)
        ytd_b = sum((budget[i] for i in done), ZERO)
        ytd_a = sum((actual[i] for i in done), ZERO)
        full = sum(budget, ZERO)
        rate = Decimal(p["monthly_run_rate"]) if p["available"] else ZERO
        projected = Decimal(p["projected_fy_end"]) if p["available"] else ytd_a  # no actuals yet: nothing spent
        return {"category": name, "full_year_budget": str(money(full)), "ytd_budget": str(money(ytd_b)),
                "ytd_actual": str(money(ytd_a)), "ytd_variance": str(money(ytd_a - ytd_b)),
                "ytd_variance_pct": _pct(ytd_a - ytd_b, ytd_b), "monthly_run_rate": str(money(rate)),
                "projected_fy_cost": str(money(projected)),
                "projected_variance": str(money(projected - full)) if full else None,
                "projected_variance_pct": _pct(projected - full, full)}

    col = lambda g, k: [Decimal(g[k][i]) for i in range(n)]  # noqa: E731
    rows = [row(g["group"], col(g, "actual"), col(g, "budget")) for g in v["groups"]]
    rows.sort(key=lambda r: (r["category"] != "employee_cost", r["category"]))  # salary first
    tot_a = [sum((Decimal(g["actual"][i]) for g in v["groups"]), ZERO) for i in range(n)]
    tot_b = [sum((Decimal(g["budget"][i]) for g in v["groups"]), ZERO) for i in range(n)]
    return {"year_end_period": periods[-1], "rows": rows, "total": row("total", tot_a, tot_b)}


def year_end_forecast(periods: list[str], actual: list[Decimal], forecast: list[Decimal], budget: list[Decimal],
                      cutoff: str, forecast_ref: str | None) -> dict[str, Any]:
    """Estimated financial-year-end variance: actuals to date + the latest forecast for every month after the last
    month with actuals, against the full-year approved budget. Forecast months that are already actual are ignored."""
    if forecast_ref is None:
        return {"available": False, "reason": "No forecast has been run, so there is no forecast year end."}
    done = [i for i, p in enumerate(periods) if p <= cutoff]
    last = max((i for i in done if actual[i] != 0), default=-1)
    rest = list(range(last + 1, len(periods)))  # every month after the last actual, so unposted months use the forecast
    covered = [i for i in rest if forecast[i] != 0]
    if rest and not covered:
        return {"available": False, "reason": "The latest forecast does not cover any month after the last month with actuals."}
    to_date = sum((actual[i] for i in done), ZERO)
    remaining = sum((forecast[i] for i in rest), ZERO)
    end = to_date + remaining
    full_budget = sum(budget, ZERO)
    return {"available": True, "forecast_ref": forecast_ref, "year_end_period": periods[-1], "actuals_to_date": str(money(to_date)),
            "forecast_remaining": str(money(remaining)), "forecast_fy_end": str(money(end)),
            "months_remaining": len(rest), "months_without_forecast": len(rest) - len(covered),
            "full_year_budget": str(money(full_budget)) if full_budget else None,
            "forecast_variance": str(money(end - full_budget)) if full_budget else None,
            "forecast_variance_pct": _pct(end - full_budget, full_budget)}


def year_to_date(session: Session, year: FinancialYear, as_at: date, currency: str) -> dict[str, Any]:
    """Budget and actual from the start of the year to the as-at month, inclusive."""
    cutoff = f"{as_at.year}-{as_at.month:02d}"
    v = variance(session, year, "category", currency, as_at)
    idx = [i for i, p in enumerate(v["periods"]) if p <= cutoff]
    ytd = lambda k: sum((Decimal(r[k][i]) for r in v["groups"] for i in idx), ZERO)  # noqa: E731
    b, a = ytd("budget"), ytd("actual")
    month = lambda k: [sum((Decimal(r[k][i]) for r in v["groups"]), ZERO) for i in range(len(v["periods"]))]  # noqa: E731
    return {"year": year.label, "budget_ref": v["budget_ref"], "ytd_budget": str(money(b)), "ytd_actual": str(money(a)),
            "ytd_variance": str(money(a - b)), "ytd_variance_pct": _pct(a - b, b), "forecast_ref": v["forecast_ref"],
            "projection": run_rate_projection(v["periods"], month("actual"), month("budget"), cutoff),
            "cost_table": cost_table(v, cutoff),
            "year_end_forecast": (year_end_forecast(v["periods"], month("actual"), month("forecast"), month("budget"),
                                                    cutoff, v["forecast_ref"]) if v["forecast_available"] else
                                  {"available": False, "reason": "The forecast cannot be shown for this view."}),
            "currency": currency, "fx_notes": v["fx_notes"]}
