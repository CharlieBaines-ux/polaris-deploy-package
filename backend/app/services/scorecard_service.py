"""SLT scorecards (spec 17.2). Read-only.

A scorecard covers one business unit: that is the unit SLT scope is defined on, and the only organisation level
that positions, vacancies, budgets and external allocations all carry. Callers check scope before calling.
Money blocks are only built when the caller may see them; nothing is estimated where a basis is missing.
"""
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.scope import Scope, as_scope
from app.models import BusinessUnit, Division, EmployeeAssignment, EmploymentRecord, Employee, Position, Starter
from app.services import dashboard_service as dash
from app.services import external_service as ext_svc
from app.services import finance_service as fin
from app.services import position_service as pos_svc
from app.services import recruitment_service as rec_svc
from app.services.fx_conversion_service import FxError, money

ZERO = Decimal(0)
LIST_CAP = 200  # people listed per block; the total is always reported alongside


def units(session: Session, scoped: bool, scope_bu_ids) -> list[dict[str, Any]]:
    """Scorecards the caller may open: a business unit (``whole_unit``) and/or its divisions. An SLT member manages a
    division, so they get the division(s) only; whole-unit callers (HR, finance, ExCo of that unit) get both."""
    scope = as_scope(scope_bu_ids)
    out = []
    for b in session.scalars(select(BusinessUnit).order_by(BusinessUnit.code)):
        whole = not scoped or b.id in scope.bu_ids
        divs = [d for d in session.scalars(select(Division).where(Division.business_unit_id == b.id).order_by(Division.code))
                if whole or d.id in scope.division_ids]
        if whole or divs:
            out.append({"code": b.code, "name": b.name, "whole_unit": whole,
                        "divisions": [{"code": d.code, "name": d.name} for d in divs]})
    return out


def _org(bu: BusinessUnit, division) -> dict[str, str]:
    return {"business_unit": bu.code, **({"division": division.code} if division else {})}


def _workforce(session: Session, bu: BusinessUnit, division, scope: Scope, emps, as_at: date,
               can_see_positions: bool) -> dict[str, Any]:
    w = dash._workforce(session, emps, as_at)
    out = {"headcount": w["headcount"], "fte": w["fte"], "by_division": w["breakdowns"]["division"],
           "by_department": w["breakdowns"]["department"], "approved_fte": None, "fte_vs_approved": None}
    if can_see_positions:
        pos = dash._positions(session, as_at, dash.Filters(org=_org(bu, division)), True, scope)
        out["approved_fte"] = pos["approved_fte"]
        out["fte_vs_approved"] = str(Decimal(w["fte"]) - Decimal(pos["approved_fte"]))
        out["positions"] = pos
    return out


def _expected_leavers(session: Session, emps, as_at: date) -> tuple[list[dict[str, str]], int]:
    pks = [e.id for e in emps]
    if not pks:
        return [], 0
    rows = session.execute(
        select(Employee.employee_id, EmploymentRecord.expected_leave_date)
        .join(EmploymentRecord, EmploymentRecord.employee_pk == Employee.id)
        .where(Employee.id.in_(pks), EmploymentRecord.expected_leave_date >= as_at,
               EmploymentRecord.actual_last_working_date.is_(None))
        .order_by(EmploymentRecord.expected_leave_date, Employee.employee_id)).all()
    return [{"employee_id": eid, "expected_leave_date": d.isoformat()} for eid, d in rows[:LIST_CAP]], len(rows)


def _pending_starters(session: Session, bu: BusinessUnit, division, scope: Scope, as_at: date) -> tuple[list[dict[str, str]], int]:
    in_bu = {r["position_id"] for r in pos_svc.list_positions(session, as_at, scoped=True, scope_bu_ids=scope,
                                                               status=None, q=None, include_comp=False)
             if division is None or r["division"] == division.code}
    rows = sorted(((s.starter_ref, p.position_id, s.expected_start_date) for s, p in session.execute(
        select(Starter, Position).join(Position, Position.id == Starter.position_pk).where(Starter.status == "pending"))
        if p.position_id in in_bu), key=lambda r: (r[2], r[0]))
    return [{"starter_ref": ref, "position_id": pid, "expected_start_date": d.isoformat()}
            for ref, pid, d in rows[:LIST_CAP]], len(rows)


def _external(session: Session, bu: BusinessUnit, division, scope: Scope, as_at: date, currency: str,
              include_money: bool) -> dict[str, Any]:
    active = ext_svc.list_engagements(session, as_at, status="active", scoped=True, scope_bu_ids=scope,
                                      include_money=False)
    every = ext_svc.alerts(session, as_at, True, scope)
    out: dict[str, Any] = {"active_engagements": len(active), "window_days": dash.ALERT_WINDOW_DAYS,
                           "expiring_soon": sum(a["type"] in dash.EXPIRY_TYPES for a in every),
                           "overdue": sum(a["type"] in dash.OVERDUE_TYPES for a in every), "money": None}
    if not include_money:
        return out
    try:
        by, code = ("division", division.code) if division else ("business_unit", bu.code)
        s = ext_svc.summary(session, as_at, by, currency, "external_cost", statuses=("approved", "active"))
        row = next((g for g in s["groups"] if g["group"] == code), None)
        out["money"] = {"currency": currency, "commitment": row["commitment"] if row else "0.00",
                        "spend": row["spend"] if row else "0.00"}
    except FxError as exc:
        out["money_unavailable"] = str(exc)
    return out


def _budget(session: Session, bu: BusinessUnit, division, as_at: date, currency: str) -> dict[str, Any]:
    year = fin.year_for(session, as_at)
    if year is None:
        return {"available": False, "reason": "No financial year is defined for this date; Finance sets the financial year."}
    try:
        v = fin.variance(session, year, "category", currency, as_at, scope=[bu.id],
                         filters={"business_unit": [bu.code], **({"division": [division.code]} if division else {})})
    except FxError as exc:
        return {"available": False, "reason": str(exc)}
    cutoff = f"{as_at.year}-{as_at.month:02d}"
    done = [i for i, p in enumerate(v["periods"]) if p <= cutoff]
    rest = [i for i, p in enumerate(v["periods"]) if p > cutoff]
    tot = lambda g, k, idx: sum((Decimal(g[k][i]) for i in idx), ZERO)  # noqa: E731
    keys = []
    for g in v["groups"]:
        b, a = tot(g, "budget", done), tot(g, "actual", done)
        keys.append({"category": g["group"], "ytd_budget": str(money(b)), "ytd_actual": str(money(a)),
                     "variance": str(money(a - b)), "variance_pct": fin._pct(a - b, b)})
    keys.sort(key=lambda k: (-abs(Decimal(k["variance"])), k["category"]))
    every = range(len(v["periods"]))
    b = sum((tot(g, "budget", done) for g in v["groups"]), ZERO)
    a = sum((tot(g, "actual", done) for g in v["groups"]), ZERO)
    out = {"available": True, "year": year.label, "budget_ref": v["budget_ref"], "currency": currency,
           "periods_to_date": [v["periods"][i] for i in done], "ytd_budget": str(money(b)), "ytd_actual": str(money(a)),
           "ytd_variance": str(money(a - b)), "ytd_variance_pct": fin._pct(a - b, b),
           "full_year_budget": str(money(sum((tot(g, "budget", every) for g in v["groups"]), ZERO))),
           "projection": fin.run_rate_projection(
               v["periods"], [sum((Decimal(g["actual"][i]) for g in v["groups"]), ZERO) for i in every],
               [sum((Decimal(g["budget"][i]) for g in v["groups"]), ZERO) for i in every], cutoff),
           "cost_table": fin.cost_table(v, cutoff),
           "year_end_forecast": (fin.year_end_forecast(
               v["periods"], [sum((Decimal(g["actual"][i]) for g in v["groups"]), ZERO) for i in every],
               [sum((Decimal(g["forecast"][i]) for g in v["groups"]), ZERO) for i in every],
               [sum((Decimal(g["budget"][i]) for g in v["groups"]), ZERO) for i in every], cutoff, v["forecast_ref"])
               if v["forecast_available"] else
               {"available": False, "reason": "The forecast has no division split, so a division scorecard has no forecast year end."}),
           "key_variances": keys, "forecast_ref": v["forecast_ref"], "forecast_remaining": None,
           "fx_notes": v["fx_notes"]}
    if v["forecast_ref"] and v["forecast_available"]:
        out["forecast_remaining"] = str(money(sum((tot(g, "forecast", rest) for g in v["groups"]), ZERO)))
    return out


def slt_scorecard(session: Session, *, bu: BusinessUnit, division=None, scope: Scope | None = None, as_at: date,
                  period_from: date, currency: str,
                  can_see_money: bool, can_see_budget: bool, can_see_positions: bool,
                  can_see_external: bool, can_see_recruitment: bool = False) -> dict[str, Any]:
    scope = scope or Scope(bu_ids=frozenset({bu.id}))  # what the caller may see: the unit, or only their division
    conds = [EmployeeAssignment.business_unit_id == bu.id]
    if division is not None:
        conds.append(EmployeeAssignment.division_id == division.id)
    emps = dash._employees(session, as_at, conds, False, None)
    leavers, leavers_total = _expected_leavers(session, emps, as_at)
    mv = dash._movements(session, emps, as_at, period_from, conds, False, None)
    out: dict[str, Any] = {
        "business_unit": {"code": bu.code, "name": bu.name},
        "division": {"code": division.code, "name": division.name} if division else None, "as_at": as_at.isoformat(),
        "period_from": period_from.isoformat(), "reporting_currency": currency,
        "workforce": _workforce(session, bu, division, scope, emps, as_at, can_see_positions),
        "movements": {**mv, "expected_leavers": leavers, "expected_leavers_total": leavers_total},
    }
    if can_see_recruitment:
        starters, starters_total = _pending_starters(session, bu, division, scope, as_at)
        out["recruitment"] = {**rec_svc.open_summary(session, scoped=True, scope_bu_ids=scope,
                                                     org=_org(bu, division), as_at=as_at),
                              "pending_starter_list": starters, "pending_starters_total": starters_total}
    if can_see_money:
        out["cost"] = dash._cost(session, emps, as_at, currency, "staff_cost")
    if can_see_budget:
        out["budget"] = _budget(session, bu, division, as_at, currency)
    if can_see_external:
        out["external"] = _external(session, bu, division, scope, as_at, currency, can_see_money)
    return out
