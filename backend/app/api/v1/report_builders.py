"""Report catalogue (spec 17.3). Every builder calls the same functions the app's list endpoints use, with the
caller's principal, so scope and pay-visibility rules are the ones already enforced there; a report never has a
data path of its own. Builders return a table: columns, rows, optional total row, notes."""
import uuid
from app.core.chiefs import not_chief
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Callable

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.scope import as_scope
from app.api.deps import Principal
from app.api.v1 import costs, external, finance, offers, positions, recruitment, scorecards
from app.core.permissions import Perm
from app.models import Employee, EmployeeAssignment, EmploymentRecord
from app.services import cost_calculation_service as calc
from app.services import dashboard_service as dash
from app.services import employee_service as emp_svc
from app.services import finance_service as fin
from app.services import position_service as pos_svc
from app.services.effective_dating_service import as_at_clause
from app.services.fx_conversion_service import FxError

MAX_PERIOD_DAYS = 731  # period reports (starters/leavers) are bounded like the dashboard
MAX_ROWS = 10_000  # rows returned or exported per report; the true total is always reported
ORG = ("business_unit", "division", "department", "legal_entity", "country", "cost_centre")
GROUP_DIMS = (*ORG, "grade")
ZERO = Decimal(0)

# name -> (label, kind, options). kind: date | text | select | currency
PARAMS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "as_at": ("As at", "date", ()), "period_from": ("Period from", "date", ()),
    "currency": ("Reporting currency", "currency", ()),
    "group_by": ("Group by", "select", GROUP_DIMS),
    "cost_group_by": ("Group by", "select", ORG),
    "budget_group_by": ("Group by", "select", (*ORG, "category")),
    "status": ("Status", "text", ()), "year": ("Financial year", "text", ()),
    "forecast_ref": ("Forecast", "text", ()),
    **{k: (k.replace("_", " ").capitalize() + " (code)", "text", ()) for k in ORG},
}
PARAM_NAME = {"cost_group_by": "group_by", "budget_group_by": "group_by"}


@dataclass
class Ctx:
    session: Session
    p: Principal
    q: dict[str, str]
    as_at: date
    period_from: date

    @property
    def currency(self) -> str:
        return self.q.get("currency", "USD")

    def org(self) -> dict[str, str]:
        return {k: self.q[k] for k in ORG if self.q.get(k)}


def col(key: str, label: str, kind: str = "text") -> dict[str, str]:
    return {"key": key, "label": label, "type": kind}


def table(cols: list[dict[str, str]], rows: list[dict[str, Any]], *, notes: list[str] | None = None,
          total_row: dict[str, Any] | None = None, total: int | None = None) -> dict[str, Any]:
    """``total``: the true row count when ``rows`` is already one page fetched from the database."""
    n = len(rows) if total is None else total
    return {"columns": cols, "rows": rows[:MAX_ROWS], "total": n, "truncated": n > len(rows[:MAX_ROWS]),
            "notes": notes or [], "total_row": total_row}


def drill(**params: str) -> dict[str, Any]:
    return {"report": "employee_listing", "params": params}


# ---------------- employees ----------------
def _org_conds(c: Ctx) -> list[Any]:
    """Organisation filters as query conditions. An unknown code matches nobody (an empty report, as before)."""
    conds = []
    for name, code in c.org().items():
        model, column = dash.ORG_FILTERS[name]
        pk = c.session.scalar(select(model.id).where(model.code == code))
        conds.append(getattr(EmployeeAssignment, column) == (pk or uuid.uuid4()))
    return conds


def _employee_page(c: Ctx, limit: int | None) -> tuple[int, list[dict[str, Any]]]:
    return emp_svc.list_views(c.session, c.as_at, include_comp=False, scope_bu_ids=c.p.scope_bu_ids,
                              scoped=c.p.is_scoped, q=None, limit=limit, offset=0, conds=_org_conds(c))


def _employees(c: Ctx) -> list[dict[str, Any]]:
    """Everyone in scope and filter, for reports that aggregate (they need every row; the filter runs in the query)."""
    return _employee_page(c, None)[1]


def employee_listing(c: Ctx) -> dict[str, Any]:
    cols = [col("employee_id", "Employee ID"), col("job_title", "Job title"), col("grade", "Grade"),
            col("business_unit", "Business unit"), col("division", "Division"), col("department", "Department"),
            col("legal_entity", "Entity"), col("country", "Country"), col("work_location", "Location"),
            col("cost_centre", "Cost centre"), col("fte", "FTE", "number"), col("contract_type", "Contract"),
            col("lifecycle_status", "Status"), col("start_date", "Start date", "date"), col("manager_id", "Manager"),
            col("slt_member_id", "SLT member"), col("exco_id", "ExCo member")]
    total, rows = _employee_page(c, MAX_ROWS)
    return table(cols, rows, total=total)


def headcount_fte(c: Ctx) -> dict[str, Any]:
    dim = c.q.get("group_by", "business_unit")
    groups: dict[str, list] = defaultdict(lambda: [0, ZERO])
    for r in _employees(c):
        g = groups[r.get(dim) or "(unassigned)"]
        g[0] += 1
        g[1] += Decimal(r["fte"] or 0)
    rows = [{"group": k, "headcount": v[0], "fte": str(v[1]), "drill": drill(**{dim: k}) if dim in ORG else None}
            for k, v in sorted(groups.items())]
    total = {"group": "Total", "headcount": sum(v[0] for v in groups.values()), "fte": str(sum((v[1] for v in groups.values()), ZERO))}
    return table([col("group", dim.replace("_", " ").capitalize()), col("headcount", "Headcount", "number"),
                  col("fte", "FTE", "number")], rows, total_row=total)


def organisation(c: Ctx) -> dict[str, Any]:
    org = c.org()
    tree: dict[tuple, dict[str, Any]] = {}

    def node(bu, div, dep):
        return tree.setdefault((bu, div, dep), {"business_unit": bu, "division": div, "department": dep,
                                                "headcount": 0, "fte": ZERO, "approved_fte": None, "vacant_fte": None})

    for r in _employees(c):
        n = node(r["business_unit"], r["division"], r["department"])
        n["headcount"] += 1
        n["fte"] += Decimal(r["fte"] or 0)
    notes = []
    if c.p.can(Perm.POSITION_VIEW):
        for r in pos_svc.list_positions(c.session, c.as_at, scoped=c.p.is_scoped, scope_bu_ids=c.p.scope_bu_ids,
                                        status=None, q=None, include_comp=False):
            if r["status"] != "approved" or not all(r.get(k) == v for k, v in org.items()):
                continue
            n = node(r["business_unit"], r["division"], r["department"])
            n["approved_fte"] = (n["approved_fte"] or ZERO) + Decimal(r["approved_fte"])
            n["vacant_fte"] = (n["vacant_fte"] or ZERO) + Decimal(r["vacant_fte"])
    else:
        notes.append("Approved and vacant FTE are not shown: your role has no position access.")
    rows = [{**n, "fte": str(n["fte"]), "approved_fte": None if n["approved_fte"] is None else str(n["approved_fte"]),
             "vacant_fte": None if n["vacant_fte"] is None else str(n["vacant_fte"]),
             "drill": drill(business_unit=k[0], division=k[1], department=k[2])} for k, n in sorted(tree.items())]
    cols = [col("business_unit", "Business unit"), col("division", "Division"), col("department", "Department"),
            col("headcount", "Headcount", "number"), col("fte", "FTE", "number"),
            col("approved_fte", "Approved FTE", "number"), col("vacant_fte", "Vacant FTE", "number")]
    return table(cols, rows, notes=notes)


# ---------------- cost ----------------
def _calc_pass(c: Ctx) -> tuple[list[dict[str, Any]], int]:
    """Cost for every employee in the caller's scope, in the reporting currency (a missing FX rate refuses)."""
    s = c.session
    ccy = costs._check_currency(s, c.currency)
    stmt = (select(Employee).join(EmployeeAssignment, EmployeeAssignment.employee_pk == Employee.id)
            .where(as_at_clause(EmployeeAssignment, c.as_at), not_chief()).order_by(Employee.employee_id))
    if c.p.is_scoped:
        stmt = stmt.where(as_scope(c.p.scope_bu_ids).clause(EmployeeAssignment.business_unit_id,
                                                            EmployeeAssignment.division_id,
            EmployeeAssignment.legal_entity_id))
    ctx, out, skipped = calc.CalcContext(s), [], 0
    for e in s.scalars(stmt):
        try:
            out.append(calc.calculate(s, e, c.as_at, ccy, "staff_cost", ctx))
        except FxError as exc:
            raise HTTPException(422, str(exc)) from None
        except emp_svc.DomainError:
            skipped += 1
    return out, skipped


def staff_cost(c: Ctx) -> dict[str, Any]:
    dim = c.q.get("group_by", "business_unit")
    d = costs.summary(c.as_at, dim, c.currency, "staff_cost", c.session, c.p)
    rows = [{"group": g["group"], "headcount": g["headcount"], "fte": g["fte"], "total_fte_cost": g["total_fte_cost"],
             "total_actual_cost": g["total_actual_cost"], "drill": drill(**{dim: g["group"]})} for g in d["groups"]]
    notes = [f"Amounts in {d['reporting_currency']}, annual, as at {d['as_at']}."]
    if d["skipped"]:
        notes.append(f"{len(d['skipped'])} employee(s) could not be costed and are left out.")
    if d["warnings"]:
        notes.append(f"{len(d['warnings'])} calculation warning(s); cost may be understated.")
    cols = [col("group", dim.replace("_", " ").capitalize()), col("headcount", "Headcount", "number"),
            col("fte", "FTE", "number"), col("total_fte_cost", "Full-time-equivalent cost", "money"),
            col("total_actual_cost", "Actual cost (FTE-adjusted)", "money")]
    return table(cols, rows, notes=notes, total_row={"group": "Total", "total_actual_cost": d["grand_total_actual_cost"]})


def cost_breakdown(c: Ctx) -> dict[str, Any]:
    results, skipped = _calc_pass(c)
    by: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for r in results:
        for ln in r["lines"]:
            by[ln["component"]] += ln.get("actual_amount_reporting", ln["actual_amount"])
    total = sum(by.values(), ZERO)
    rows = [{"component": k.replace("_", " "), "total": str(v), "share": str((v / total * 100).quantize(Decimal("0.01"))) if total else None}
            for k, v in by.items()]
    notes = [f"Amounts in {c.currency}, annual, FTE-adjusted, as at {c.as_at}; {len(results)} employee(s)."]
    if skipped:
        notes.append(f"{skipped} employee(s) could not be costed and are left out.")
    return table([col("component", "Cost component"), col("total", "Amount", "money"), col("share", "Share of total (%)", "number")],
                 rows, notes=notes, total_row={"component": "Total", "total": str(total)})


def currency_report(c: Ctx) -> dict[str, Any]:
    results, skipped = _calc_pass(c)
    by: dict[str, dict[str, Any]] = {}
    for r in results:
        g = by.setdefault(r["payroll_currency"], {"currency": r["payroll_currency"], "headcount": 0, "native": ZERO,
                                                  "reporting": ZERO, "rate": None, "rate_date": None, "rate_type": None})
        g["headcount"] += 1
        g["native"] += r["total_actual_cost"]
        g["reporting"] += r.get("total_actual_cost_reporting", r["total_actual_cost"])
        if r.get("fx"):
            g.setdefault("seen", set()).add((r["fx"]["rate"], r["fx"]["rate_date"], r["fx"]["rate_type"]))
    rows = []
    for _, g in sorted(by.items()):
        seen = g.pop("seen", set())
        if len(seen) == 1:  # one rate for the whole currency; several rates are never collapsed into one
            g["rate"], g["rate_date"], g["rate_type"] = next(iter(seen))
        rows.append({**g, "native": str(g["native"]), "reporting": str(g["reporting"])})
    notes = [f"Reporting currency {c.currency}; rates follow the Finance FX policy for staff cost; a blank rate means several rates applied."]
    if skipped:
        notes.append(f"{skipped} employee(s) could not be costed and are left out.")
    cols = [col("currency", "Payroll currency"), col("headcount", "Headcount", "number"),
            col("native", "Actual cost (payroll currency)", "money"), col("reporting", f"Actual cost ({c.currency})", "money"),
            col("rate", "Rate", "number"), col("rate_type", "Rate type"), col("rate_date", "Rate date", "date")]
    return table(cols, rows, notes=notes)


# ---------------- positions, recruitment, offers ----------------
def position_report(c: Ctx) -> dict[str, Any]:
    org = c.org()
    rows = [r for r in positions.list_positions(c.as_at, c.q.get("status") or None, None, c.session, c.p)
            if all(r.get(k) == v for k, v in org.items())]
    cols = [col("position_id", "Position"), col("status", "Status"), col("effective_status", "Occupancy"),
            col("business_unit", "Business unit"), col("division", "Division"), col("department", "Department"),
            col("job_title", "Job title"), col("grade", "Grade"), col("approved_fte", "Approved FTE", "number"),
            col("occupied_fte", "Occupied FTE", "number"), col("vacant_fte", "Vacant FTE", "number"),
            col("over_occupied", "Over approved FTE"), col("manager_id", "Manager")]
    if c.p.can(Perm.COMPENSATION_VIEW):
        cols += [col("currency_code", "Currency"), col("salary_min", "Salary min", "money"),
                 col("salary_max", "Salary max", "money"), col("approved_cost", "Approved cost", "money")]
    return table(cols, rows)


def recruitment_report(c: Ctx) -> dict[str, Any]:
    rows = recruitment.list_vacancies(c.q.get("status") or None, c.session, c.p)
    cols = [col("vacancy_ref", "Vacancy"), col("position_id", "Position"), col("status", "Status"),
            col("fte", "FTE", "number"), col("remaining_fte", "Remaining FTE", "number"), col("opened_on", "Opened", "date"),
            col("target_start_date", "Target start", "date"), col("hiring_manager_id", "Hiring manager"),
            col("slt_owner_id", "SLT owner"), col("agency", "Agency"), col("replacement_for", "Replacement for")]
    if c.p.can(Perm.COMPENSATION_VIEW):
        cols += [col("currency_code", "Currency"), col("proposed_salary_min", "Proposed salary min", "money"),
                 col("proposed_salary_max", "Proposed salary max", "money")]
    return table(cols, rows)


def offer_approval(c: Ctx) -> dict[str, Any]:
    want = c.q.get("status")
    rows = [{**o, "start_date": (o.get("terms") or {}).get("start_date")} for o in offers.list_offers(c.session, c.p)
            if not want or o["status"] == want]
    cols = [col("offer_ref", "Offer"), col("status", "Status"), col("position_id", "Position"),
            col("candidate_name", "Candidate"), col("business_unit", "Business unit"), col("job_title", "Job title"),
            col("grade", "Grade"), col("start_date", "Start date", "date"), col("current_version", "Version", "number"),
            col("approved_version", "Approved version", "number"), col("issued_at", "Issued", "date")]
    return table(cols, rows)


def starter_leaver(c: Ctx) -> dict[str, Any]:
    s, rows = c.session, []
    for st in recruitment.list_starters(None, s, c.p):
        if st["status"] == "pending":
            rows.append({"kind": "pending_starter", "reference": st["starter_ref"], "detail": f"{st['position_id']} · {st['offer_ref']}",
                         "date": st["expected_start_date"], "status": st["status"]})
        elif st["actual_start_date"] and c.period_from <= st["actual_start_date"] <= c.as_at:
            rows.append({"kind": "starter", "reference": st["employee_id"] or st["starter_ref"], "detail": st["position_id"],
                         "date": st["actual_start_date"], "status": st["status"]})
    sc, ids = c.p.is_scoped, c.p.scope_bu_ids
    for r, eid in s.execute(select(EmploymentRecord, Employee.employee_id).join(Employee, Employee.id == EmploymentRecord.employee_pk)
                            .where(EmploymentRecord.actual_last_working_date.between(c.period_from, c.as_at))):
        if dash._matches(s, r.employee_pk, r.actual_last_working_date, [], sc, ids):
            rows.append({"kind": "leaver", "reference": eid, "detail": "", "date": r.actual_last_working_date, "status": r.lifecycle_status})
    current = {e.id: e.employee_id for e in dash._employees(s, c.as_at, [], sc, ids)}
    for r, eid in s.execute(select(EmploymentRecord, Employee.employee_id).join(Employee, Employee.id == EmploymentRecord.employee_pk)
                            .where(EmploymentRecord.expected_leave_date >= c.as_at,
                                   EmploymentRecord.actual_last_working_date.is_(None))):
        if r.employee_pk in current:
            rows.append({"kind": "expected_leaver", "reference": eid, "detail": "", "date": r.expected_leave_date, "status": r.lifecycle_status})
    rows.sort(key=lambda r: (r["kind"], str(r["date"]), r["reference"]))
    cols = [col("kind", "Type"), col("reference", "Reference"), col("detail", "Detail"), col("date", "Date", "date"), col("status", "Status")]
    return table(cols, rows, notes=[f"Starters and leavers from {c.period_from} to {c.as_at}; pending starters and expected leavers from {c.as_at}."])


def external_report(c: Ctx) -> dict[str, Any]:
    rows = []
    for e in external.list_engagements(c.as_at, c.q.get("status") or None, c.session, c.p):
        rows.append({
            "engagement_id": e["engagement_id"], "engagement_type": e["engagement_type"], "status": e["status"],
            "contractor": (e["contractor"] or {}).get("name"), "provider": (e["provider"] or {}).get("name"),
            "hiring_manager": e["hiring_manager"], "slt_owner": e["slt_owner"], "legal_entity": e["legal_entity"],
            "country": e["country"], "start_date": e["start_date"], "end_date": e["end_date"],
            "renewal_date": e["renewal_date"],
            "allocations": ", ".join(f"{a['business_unit']} {a['percent']}%" for a in e["allocations"]),
            "currency_code": e.get("currency_code"), "total_contract_value": e.get("total_contract_value")})
    cols = [col("engagement_id", "Engagement"), col("engagement_type", "Type"), col("status", "Status"), col("contractor", "Contractor"),
            col("provider", "Provider"), col("hiring_manager", "Hiring manager"), col("slt_owner", "SLT owner"),
            col("legal_entity", "Entity"), col("country", "Country"), col("start_date", "Start", "date"),
            col("end_date", "End", "date"), col("renewal_date", "Renewal", "date"), col("allocations", "Allocation")]
    if c.p.can(Perm.COMPENSATION_VIEW):
        cols += [col("currency_code", "Currency"), col("total_contract_value", "Contract value", "money")]
    return table(cols, rows)


# ---------------- budget and forecast ----------------
def budget_report(c: Ctx) -> dict[str, Any]:
    dim = c.q.get("group_by", "business_unit")
    label = c.q.get("year")
    if not label:
        y = fin.year_for(c.session, c.as_at)
        if y is None:
            raise HTTPException(422, "No financial year is defined for this date; give a financial year.")
        label = y.label
    none: list[str] = []
    v = finance.variance(label, dim, c.currency, c.as_at, none, none, none, none, none, none, none, c.session, c.p)
    cutoff = f"{c.as_at.year}-{c.as_at.month:02d}"
    done = [i for i, p in enumerate(v["periods"]) if p <= cutoff]
    rest = [i for i, p in enumerate(v["periods"]) if p > cutoff]
    s = lambda g, k, idx: sum((Decimal(g[k][i]) for i in idx), ZERO)  # noqa: E731
    rows, tb, ta, tf = [], ZERO, ZERO, ZERO
    for g in v["groups"]:
        b, a = s(g, "budget", done), s(g, "actual", done)
        f = s(g, "forecast", rest) if v["forecast_available"] else None
        tb, ta = tb + b, ta + a
        tf += f or ZERO
        rows.append({"group": g["group"], "budget": str(b), "actual": str(a), "variance": str(a - b),
                     "variance_pct": fin._pct(a - b, b), "forecast_rest": None if f is None else str(f),
                     "drill": drill(**{dim: g["group"]}) if dim in ORG and g["group"] != "(unassigned)" else None})
    notes = [f"{v['year']} in {v['currency']}, year to date to {cutoff}; variance = actual - budget; "
             f"budget {v['budget_ref'] or 'none approved'}; forecast {v['forecast_ref'] or 'none'}."]
    if not v["forecast_available"]:
        notes.append("Forecast is split only by business unit and category, so it is left out for this grouping.")
    cols = [col("group", dim.replace("_", " ").capitalize()), col("budget", "Budget YTD", "money"), col("actual", "Actual YTD", "money"),
            col("variance", "Variance", "money"), col("variance_pct", "Variance %", "number"),
            col("forecast_rest", "Forecast, rest of year", "money")]
    return table(cols, rows, notes=notes, total_row={"group": "Total", "budget": str(tb), "actual": str(ta),
                                                     "variance": str(ta - tb), "variance_pct": fin._pct(ta - tb, tb),
                                                     "forecast_rest": str(tf) if v["forecast_available"] else None})


def forecast_report(c: Ctx) -> dict[str, Any]:
    ref = c.q.get("forecast_ref")
    if not ref:
        listed = finance.list_forecasts(c.session, c.p)
        if not listed:
            raise HTTPException(422, "No forecast has been run yet.")
        ref = listed[0]["forecast_ref"]
    f = finance.get_forecast(ref, c.session, c.p)
    cats = sorted(f["totals"])
    rows = []
    for i, p in enumerate(f["periods"]):
        row: dict[str, Any] = {"period": p, **{k: f["totals"][k][i] for k in cats}}
        row["total"] = str(sum((Decimal(f["totals"][k][i]) for k in cats), ZERO))
        if f["headcount"]:
            row["headcount"] = f["headcount"][i]
        rows.append(row)
    cols = [col("period", "Month")] + [col(k, k.replace("_", " ").capitalize(), "money") for k in cats] + [col("total", "Total", "money")]
    if f["headcount"]:
        cols.append(col("headcount", "Headcount", "number"))
    notes = [f"{f['forecast_ref']} in {f['currency']}, from {f['start_period']} for {f['horizon_months']} months."]
    if f["warnings"]:
        notes.append(f"{len(f['warnings'])} warning(s) on this forecast; see Budgets & Forecasts.")
    return table(cols, rows, notes=notes)


# ---------------- SLT scorecard ----------------
def slt_scorecard(c: Ctx) -> dict[str, Any]:
    bu = c.q.get("business_unit")
    if not bu:
        raise HTTPException(422, "business_unit is required")
    d = scorecards.slt_scorecard(bu, c.as_at, c.period_from, c.currency, c.session, c.p)
    rows: list[dict[str, Any]] = []

    def add(section: str, metric: str, value: Any) -> None:
        if value is not None:
            rows.append({"section": section, "metric": metric, "value": str(value)})

    w, m = d["workforce"], d["movements"]
    add("Workforce", "Headcount", w["headcount"]); add("Workforce", "FTE", w["fte"])
    add("Workforce", "Approved FTE", w["approved_fte"]); add("Workforce", "FTE vs approved", w["fte_vs_approved"])
    add("People", "Starters in period", m["starters"]); add("People", "Leavers in period", m["leavers"])
    add("People", "Expected leavers", m["expected_leavers_total"])
    if (r := d.get("recruitment")):
        add("Recruitment", "Open vacancies", r["open_vacancies"]); add("Recruitment", "Open vacancy FTE", r["open_vacancy_fte"])
        add("Recruitment", "Pending starters", r["pending_starters_total"])
    if (k := d.get("cost")) and k["reporting"]:
        add("Cost", f"Fully loaded run rate ({k['reporting']['currency']})", k["reporting"]["fully_loaded"])
        add("Cost", f"Base salary ({k['reporting']['currency']})", k["reporting"]["base_salary"])
    if (b := d.get("budget")) and b["available"]:
        for key, name in (("ytd_budget", "Budget YTD"), ("ytd_actual", "Actual YTD"), ("ytd_variance", "Variance YTD"),
                          ("full_year_budget", "Full-year budget"), ("forecast_remaining", "Forecast, rest of year")):
            add("Budget", f"{name} ({b['currency']})", b[key])
        for kv in b["key_variances"]:
            add("Budget", f"{kv['category'].replace('_', ' ').capitalize()} variance YTD", kv["variance"])
    if (x := d.get("external")):
        add("External", "Active engagements", x["active_engagements"]); add("External", "Ending or renewing soon", x["expiring_soon"])
        add("External", "Overdue", x["overdue"])
        if x["money"]:
            add("External", f"Commitment ({x['money']['currency']})", x["money"]["commitment"])
            add("External", f"Spend to date ({x['money']['currency']})", x["money"]["spend"])
    return table([col("section", "Section"), col("metric", "Measure"), col("value", "Value", "number")], rows,
                 notes=[f"{d['business_unit']['code']} · {d['business_unit']['name']}, as at {d['as_at']}, period from {d['period_from']}."])


@dataclass(frozen=True)
class Report:
    key: str
    title: str
    description: str
    perms: tuple[Perm, ...]
    params: tuple[str, ...]
    build: Callable[[Ctx], dict[str, Any]]
    required: tuple[str, ...] = field(default=())


_ORG = ("as_at", *ORG)
CATALOGUE: tuple[Report, ...] = (
    Report("employee_listing", "Employee listing", "Everyone in scope on the date, with organisation and reporting lines (no pay).",
           (Perm.EMPLOYEE_VIEW,), _ORG, employee_listing),
    Report("organisation", "Organisation", "Business unit, division and department with headcount, FTE and approved/vacant FTE.",
           (Perm.EMPLOYEE_VIEW,), _ORG, organisation),
    Report("headcount_fte", "Headcount and FTE", "Headcount and FTE grouped by an organisation dimension, with drill-down.",
           (Perm.EMPLOYEE_VIEW,), ("group_by", *_ORG), headcount_fte),
    Report("staff_cost", "Staff cost", "Annual FTE-adjusted employee cost by dimension in a reporting currency.",
           (Perm.COMPENSATION_VIEW,), ("as_at", "cost_group_by", "currency"), staff_cost),
    Report("cost_breakdown", "Cost breakdown", "Employee cost by component: base salary, social security, pension, bonus and others.",
           (Perm.COMPENSATION_VIEW,), ("as_at", "currency"), cost_breakdown),
    Report("currency", "Currency", "Cost in each payroll currency and the rate used to convert it.",
           (Perm.COMPENSATION_VIEW,), ("as_at", "currency"), currency_report),
    Report("position", "Positions", "Approved positions with occupancy; pay ranges only with compensation access.",
           (Perm.POSITION_VIEW,), ("as_at", "status", *ORG), position_report),
    Report("recruitment", "Recruitment", "Vacancies with owners and target start dates.",
           (Perm.RECRUITMENT_VIEW,), ("status",), recruitment_report),
    Report("offer_approval", "Offer approval", "Offers and where each stands in approval.",
           (Perm.OFFER_VIEW,), ("status",), offer_approval),
    Report("starter_leaver", "Starters and leavers", "Starters, pending starters, leavers and expected leavers.",
           (Perm.EMPLOYEE_VIEW, Perm.RECRUITMENT_VIEW), ("as_at", "period_from"), starter_leaver),
    Report("external_workforce", "External workforce", "Engagements with contractors and providers, dates and allocations.",
           (Perm.EXTERNAL_VIEW,), ("as_at", "status"), external_report),
    Report("budget", "Budget vs actual", "Budget, actual and variance year to date by dimension, with drill-down.",
           (Perm.BUDGET_VIEW,), ("as_at", "budget_group_by", "currency", "year"), budget_report),
    Report("forecast", "Forecast", "The workforce forecast by month and cost category.",
           (Perm.BUDGET_VIEW,), ("forecast_ref",), forecast_report),
    Report("slt_scorecard", "SLT scorecard", "One business unit's scorecard as a table.",
           (Perm.EMPLOYEE_VIEW,), ("business_unit", "as_at", "period_from", "currency"), slt_scorecard, ("business_unit",)),
)
BY_KEY = {r.key: r for r in CATALOGUE}


def param_defs(r: Report) -> list[dict[str, Any]]:
    out = []
    for name in r.params:
        label, kind, options = PARAMS.get(name, (name.replace("_", " ").capitalize(), "text", ()))
        out.append({"name": PARAM_NAME.get(name, name), "label": label, "kind": kind, "options": list(options),
                    "required": PARAM_NAME.get(name, name) in r.required})
    return out
