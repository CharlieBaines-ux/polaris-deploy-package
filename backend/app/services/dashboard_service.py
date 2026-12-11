"""Executive dashboard read model (spec 17.1). Read-only; every figure comes from the system of record.

Measures that depend on modules not built yet (budget/forecast, recruitment) are declared unavailable,
never estimated. Money is only produced when the caller may see compensation.
"""
import uuid
from app.core.chiefs import not_chief
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.scope import as_scope
from app.models import (
    BusinessUnit, CostCentre, Country, Department, Division, Employee, EmployeeAssignment, EmployeeCapacity,
    EmploymentRecord, LegalEntity,
)
from app.services import cost_calculation_service as calc
from app.services import employee_service as emp_svc
from app.services import external_service as ext_svc
from app.services import position_service as pos_svc
from app.services import recruitment_service as rec_svc
from app.services.effective_dating_service import as_at_clause, get_as_at
from app.services.fx_conversion_service import FxError, money

ZERO = Decimal(0)
ORG_FILTERS = {  # filter name -> (reference model, assignment column)
    "business_unit": (BusinessUnit, "business_unit_id"), "division": (Division, "division_id"),
    "department": (Department, "department_id"), "legal_entity": (LegalEntity, "legal_entity_id"),
    "country": (Country, "country_id"), "cost_centre": (CostCentre, "cost_centre_id"),
}
UNAVAILABLE: dict[str, str] = {}  # every Phase 1-8 measure now exists; kept so the response shape is stable
EXPIRY_TYPES = ("engagement_expiry", "engagement_renewal", "provider_contract_expiry", "provider_renewal")
OVERDUE_TYPES = tuple(t + "_overdue" for t in EXPIRY_TYPES)
ALERT_WINDOW_DAYS = 90  # the window the external-workforce alerts already use; not a dashboard invention


@dataclass
class Filters:
    org: dict[str, str] = field(default_factory=dict)  # filter name -> reference code
    slt: str | None = None
    exco: str | None = None

    def echo(self) -> dict[str, str | None]:
        return {**{k: self.org.get(k) for k in ORG_FILTERS}, "slt": self.slt, "exco": self.exco}


def _resolve(session: Session, f: Filters) -> list[Any]:
    """Turn filter codes into assignment conditions; an unknown code is an error, not an empty result."""
    conds: list[Any] = []
    for name, code in f.org.items():
        model, col = ORG_FILTERS[name]
        row = session.scalars(select(model).where(model.code == code)).first()
        if row is None:
            raise emp_svc.DomainError(f"Unknown {name.replace('_', ' ')}: {code}")
        conds.append(getattr(EmployeeAssignment, col) == row.id)
    for label, eid, col in (("SLT member", f.slt, "slt_member_pk"), ("ExCo member", f.exco, "exco_pk")):
        if eid:
            pk = session.scalar(select(Employee.id).where(Employee.employee_id == eid))
            # Unknown IDs match nobody (same as an out-of-scope ID), so the filter is not an existence oracle.
            conds.append(getattr(EmployeeAssignment, col) == (pk or uuid.uuid4()))
    return conds


def _employees(session: Session, as_at: date, conds: list[Any], scoped: bool, scope_bu_ids) -> list[Employee]:
    stmt = (select(Employee).join(EmployeeAssignment, EmployeeAssignment.employee_pk == Employee.id)
            .where(as_at_clause(EmployeeAssignment, as_at), not_chief(), *conds).order_by(Employee.employee_id))
    if scoped:
        stmt = stmt.where(as_scope(scope_bu_ids).clause(EmployeeAssignment.business_unit_id, EmployeeAssignment.division_id,
            EmployeeAssignment.legal_entity_id))
    return list(session.scalars(stmt))


BREAKDOWNS = (  # response key -> (reference model, assignment column)
    ("business_unit", BusinessUnit, "business_unit_id"), ("division", Division, "division_id"),
    ("department", Department, "department_id"), ("country", Country, "country_id"),
    ("legal_entity", LegalEntity, "legal_entity_id"), ("grade", None, "grade"),
)


def _workforce(session: Session, emps: list[Employee], as_at: date) -> dict[str, Any]:
    """Headcount and FTE in total and split by each organisation dimension (the same filtered, scoped population)."""
    lk = emp_svc._Lookup(session)
    groups: dict[str, dict[str, dict[str, Any]]] = {k: defaultdict(lambda: {"headcount": 0, "fte": ZERO})
                                                    for k, _, _ in BREAKDOWNS}
    total = ZERO
    for e in emps:
        asg = get_as_at(session, EmployeeAssignment, "employee_pk", e.id, as_at)
        cap = get_as_at(session, EmployeeCapacity, "employee_pk", e.id, as_at)
        fte = cap.fte if cap else ZERO
        total += fte
        for key, model, col in BREAKDOWNS:
            label = asg.grade if model is None else lk.code(model, getattr(asg, col))
            g = groups[key][label or "(unassigned)"]
            g["headcount"] += 1
            g["fte"] += fte
    rows = {k: [{"group": n, "headcount": v["headcount"], "fte": str(v["fte"])} for n, v in sorted(g.items())]
            for k, g in groups.items()}
    return {"headcount": len(emps), "fte": str(total), "by_business_unit": rows["business_unit"], "breakdowns": rows}


def _matches(session: Session, pk, on: date, conds: list[Any], scoped: bool, scope_bu_ids) -> bool:
    """Did this employee sit inside the filters (and the caller's scope) on the given date?"""
    stmt = select(EmployeeAssignment.id).where(EmployeeAssignment.employee_pk == pk,
                                               as_at_clause(EmployeeAssignment, on), *conds)
    if scoped:
        stmt = stmt.where(as_scope(scope_bu_ids).clause(EmployeeAssignment.business_unit_id, EmployeeAssignment.division_id,
            EmployeeAssignment.legal_entity_id))
    return session.scalar(stmt.limit(1)) is not None


def _movements(session: Session, emps: list[Employee], as_at: date, period_from: date, conds: list[Any],
               scoped: bool, scope_bu_ids) -> dict[str, int]:
    """Starters/leavers are judged on the organisation the person was in on the day they started/left."""
    starters = leavers = 0
    for r in session.scalars(select(EmploymentRecord).where(
            (EmploymentRecord.start_date.between(period_from, as_at))
            | (EmploymentRecord.actual_last_working_date.between(period_from, as_at)))):
        if period_from <= r.start_date <= as_at and _matches(session, r.employee_pk, r.start_date, conds,
                                                              scoped, scope_bu_ids):
            starters += 1
        last = r.actual_last_working_date
        if last and period_from <= last <= as_at and _matches(session, r.employee_pk, last, conds, scoped, scope_bu_ids):
            leavers += 1
    pks = [e.id for e in emps]
    notice: int | None = None  # lifecycle status is a current snapshot, so it is meaningless for past dates
    if pks and as_at >= date.today():
        notice = 0
        notice = sum(r.lifecycle_status == "notice" for r in session.scalars(
            select(EmploymentRecord).where(EmploymentRecord.employee_pk.in_(pks))))
    return {"starters": starters, "leavers": leavers, "on_notice": notice}


def _positions(session: Session, as_at: date, f: Filters, scoped: bool, scope_bu_ids) -> dict[str, Any]:
    if f.slt or f.exco:
        return {"available": False, "reason": "Positions are not linked to SLT or ExCo members, so these filters "
                                              "cannot be applied to position measures."}
    rows = pos_svc.list_positions(session, as_at, scoped=scoped, scope_bu_ids=scope_bu_ids, status=None, q=None,
                                  include_comp=False)
    rows = [r for r in rows if r["status"] == "approved" and all(r[k] == v for k, v in f.org.items())]
    s = lambda key: str(sum((Decimal(r[key]) for r in rows), ZERO))  # noqa: E731
    return {"available": True, "approved_positions": len(rows), "approved_fte": s("approved_fte"),
            "occupied_fte": s("occupied_fte"), "vacant_fte": s("vacant_fte"),
            "vacant_positions": sum(r["effective_status"] == "vacant" for r in rows),
            "over_occupied": sum(bool(r["over_occupied"]) for r in rows)}


def _cost(session: Session, emps: list[Employee], as_at: date, currency: str, report_type: str) -> dict[str, Any]:
    base: dict[str, Decimal] = defaultdict(lambda: ZERO)
    loaded: dict[str, Decimal] = defaultdict(lambda: ZERO)
    rep_base = rep_loaded = ZERO
    fx_status: str | None = None
    skipped = warnings = 0
    ctx = calc.CalcContext(session)
    try:
        calc.resolve_policy(session, report_type)  # a rate type is never assumed
    except FxError as exc:
        fx_status = str(exc)
    for e in emps:
        try:
            c = calc.calculate(session, e, as_at, currency if fx_status is None else None, report_type, ctx)
        except FxError as exc:
            fx_status = str(exc)  # one missing rate makes the converted total untrustworthy: show native only
            c = calc.calculate(session, e, as_at, None, report_type, ctx)
        except emp_svc.DomainError:
            skipped += 1
            continue
        ccy = c["payroll_currency"]
        base[ccy] += c["lines"][0]["actual_amount"]
        loaded[ccy] += c["total_actual_cost"]
        warnings += len(c["warnings"])
        if fx_status is None:
            same = "total_actual_cost_reporting" not in c
            rep_base += c["lines"][0]["actual_amount" if same else "actual_amount_reporting"]
            rep_loaded += c["total_actual_cost" if same else "total_actual_cost_reporting"]
    fmt = lambda d: {k: str(money(v)) for k, v in sorted(d.items())}  # noqa: E731
    reporting = None if fx_status else {"currency": currency, "base_salary": str(money(rep_base)),
                                        "fully_loaded": str(money(rep_loaded))}
    return {"base_salary_by_currency": fmt(base), "fully_loaded_by_currency": fmt(loaded), "reporting": reporting,
            "fx_status": fx_status or "ok", "skipped_employees": skipped, "complete": skipped == 0,
            "warnings": warnings}


def _external(session: Session, as_at: date, f: Filters, currency: str, include_money: bool,
              scoped: bool, scope_bu_ids) -> dict[str, Any]:
    if f.slt or f.exco or len(f.org) > 1:
        return {"available": False, "reason": "External workforce can be filtered by at most one organisation "
                                              "dimension (allocations are split by percentage); SLT/ExCo are not supported."}
    active = ext_svc.list_engagements(session, as_at, status="active", scoped=scoped, scope_bu_ids=scope_bu_ids,
                                      include_money=False)
    every = ext_svc.alerts(session, as_at, scoped, scope_bu_ids)
    soon = sorted((a for a in every if a["type"] in EXPIRY_TYPES), key=lambda a: (a["date"] or as_at, a["reference"]))
    late = sorted((a for a in every if a["type"] in OVERDUE_TYPES), key=lambda a: (a["date"] or as_at, a["reference"]))
    out: dict[str, Any] = {"available": True, "active_engagements": len(active), "window_days": ALERT_WINDOW_DAYS,
                           "expiring_soon": len(soon), "overdue": len(late), "upcoming": (late + soon)[:5], "money": None,
                           "org_filter_applied": bool(f.org)}
    if not include_money or scoped:  # scoped roles never get company-wide external money
        return out
    try:
        group_by = next(iter(f.org), "business_unit")
        s = ext_svc.summary(session, as_at, group_by, currency, "external_cost", statuses=("approved", "active"))
        rows = [g for g in s["groups"] if not f.org or g["group"] == f.org[group_by]]
        if scoped:
            rows = [g for g in rows if g["group"] != "(unallocated)"]
        out["money"] = {"currency": currency,
                        "commitment": str(sum((Decimal(g["commitment"]) for g in rows), ZERO)),
                        "spend": str(sum((Decimal(g["spend"]) for g in rows), ZERO))}
    except FxError as exc:
        out["money_unavailable"] = str(exc)
    return out


def _finance(session: Session, as_at: date, currency: str) -> dict[str, Any]:
    from app.services import finance_service as fin

    y = fin.year_for(session, as_at)
    if y is None:
        return {"available": False, "reason": "No financial year is defined for this date; Finance sets the financial year."}
    try:
        return {"available": True, **fin.year_to_date(session, y, as_at, currency)}
    except FxError as exc:
        return {"available": False, "reason": str(exc)}


def executive(session: Session, *, as_at: date, period_from: date, f: Filters, currency: str, scoped: bool,
              scope_bu_ids, can_see_money: bool, can_see_external: bool, can_see_positions: bool = True,
              can_see_finance: bool = False) -> dict[str, Any]:
    conds = _resolve(session, f)
    emps = _employees(session, as_at, conds, scoped, scope_bu_ids)
    out: dict[str, Any] = {
        "as_at": as_at.isoformat(), "period_from": period_from.isoformat(), "filters": f.echo(),
        "reporting_currency": currency, "workforce": _workforce(session, emps, as_at),
        "movements": _movements(session, emps, as_at, period_from, conds, scoped, scope_bu_ids),
        "unavailable": UNAVAILABLE,
    }
    if can_see_positions:
        out["positions"] = _positions(session, as_at, f, scoped, scope_bu_ids)
        out["recruitment"] = (rec_svc.open_summary(session, scoped=scoped, scope_bu_ids=scope_bu_ids, org=f.org, as_at=as_at)
                              if not (f.slt or f.exco) else {"available": False,
                              "reason": "Vacancies are not linked to SLT or ExCo members."})
    if can_see_money:
        out["cost"] = _cost(session, emps, as_at, currency, "staff_cost")
    if can_see_finance:
        out["finance"] = _finance(session, as_at, currency)
    if can_see_external:
        out["external"] = _external(session, as_at, f, currency, can_see_money, scoped, scope_bu_ids)
    return out
