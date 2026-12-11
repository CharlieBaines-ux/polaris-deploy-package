"""Alerts (spec 17.4), composed from existing records. Read-only.

No thresholds are invented: every alert is a rule the records already express (an approved baseline exceeded,
a flag computed by the offer engine, a date on a record, the external-workforce alert windows).
Severity is `high` only for a breached rule, `medium` for missing ownership, otherwise `info`.
"""
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.scope import as_scope
from app.models import EmploymentRecord, OfferRequest, Position, Starter
from app.services import external_service as ext_svc
from app.services import offer_service as offer_svc
from app.services import position_service as pos_svc
from app.services.employee_service import DomainError

CAP = 500  # alerts returned; per-type counts always cover everything
TYPES = ("approval_awaiting", "position_over_occupied", "position_vacant", "position_no_manager", "offer_exception",
         "planned_starter", "expected_leaver", "external")
OFFER_OPEN = ("draft", "pending_approval")
OFFER_FLAGS = (("salary_above_range", "salary is above the position salary range"),
               ("salary_below_range", "salary is below the position salary range"),
               ("over_total_cost", "annual cost is above the position's approved cost"),
               ("salary_above_vacancy_range", "salary is above the vacancy's proposed range"),
               ("non_standard_pay", "includes sign-on, commission or equity"))


def _alert(kind: str, severity: str, ref: str, message: str, when: date | None = None, bu: str | None = None):
    return {"type": kind, "severity": severity, "reference": ref, "message": message,
            "date": when.isoformat() if when else None, "business_unit": bu}


def _positions(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        if r["status"] != "approved":
            continue
        pid, bu = r["position_id"], r["business_unit"]
        if r["over_occupied"]:
            out.append(_alert("position_over_occupied", "high", pid,
                              f"Occupied FTE {r['occupied_fte']} is above approved FTE {r['approved_fte']}", bu=bu))
        if r["effective_status"] == "vacant":
            out.append(_alert("position_vacant", "info", pid, "Approved position is vacant", bu=bu))
        if r["manager_id"] is None:
            out.append(_alert("position_no_manager", "medium", pid, "Approved position has no manager", bu=bu))
    return out


def _offers(session: Session, as_at: date, scoped: bool, scope_bu_ids) -> list[dict[str, Any]]:
    out = []
    for o in session.scalars(select(OfferRequest).where(OfferRequest.status.in_(OFFER_OPEN))
                             .order_by(OfferRequest.offer_ref)):
        v = offer_svc.current_version(session, o)
        pos = session.get(Position, o.position_pk)
        if scoped:
            try:
                base = offer_svc._baseline_for(session, pos, as_at)
            except DomainError:
                continue  # no baseline to place the offer in a business unit: not shown to scoped users
            if (base.business_unit_id, base.division_id, base.legal_entity_id) not in as_scope(scope_bu_ids):
                continue
        why = [text for flag, text in OFFER_FLAGS if (v.computed or {}).get(flag)]
        if why:
            out.append(_alert("offer_exception", "high", o.offer_ref, f"{pos.position_id}: " + "; ".join(why),
                              v.start_date))
    return out


def _people(session: Session, as_at: date, scoped: bool, scope_bu_ids) -> list[dict[str, Any]]:
    from app.services import dashboard_service as dash

    out = []
    emps = dash._employees(session, as_at, [], scoped, scope_bu_ids)
    pks = {e.id: e.employee_id for e in emps}
    if pks:
        for pk, d in session.execute(select(EmploymentRecord.employee_pk, EmploymentRecord.expected_leave_date).where(
                EmploymentRecord.employee_pk.in_(list(pks)), EmploymentRecord.expected_leave_date >= as_at,
                EmploymentRecord.actual_last_working_date.is_(None)).order_by(EmploymentRecord.expected_leave_date)):
            out.append(_alert("expected_leaver", "info", pks[pk], "Expected to leave", d))
    return out


def _starters(session: Session, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ok = {r["position_id"] for r in rows}
    return [_alert("planned_starter", "info", s.starter_ref, f"Pending starter for {p.position_id}", s.expected_start_date)
            for s, p in session.execute(select(Starter, Position).join(Position, Position.id == Starter.position_pk)
                                        .where(Starter.status == "pending").order_by(Starter.expected_start_date))
            if p.position_id in ok]


def build(session: Session, *, as_at: date, scoped: bool, scope_bu_ids, inbox: list[tuple[Any, Any]] | None,
          can_positions: bool, can_offers: bool, can_recruitment: bool, can_external: bool, can_employees: bool,
          only: str | None = None) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    if inbox:
        items += [_alert("approval_awaiting", "info", r.subject_id, f"{r.title} — waiting at step '{s.name}'")
                  for r, s in inbox]
    rows = (pos_svc.list_positions(session, as_at, scoped=scoped, scope_bu_ids=scope_bu_ids, status=None, q=None,
                                   include_comp=False) if can_positions else [])
    if can_positions:
        items += _positions(rows)
    if can_offers:
        items += _offers(session, as_at, scoped, scope_bu_ids)
    if can_recruitment and can_positions:
        items += _starters(session, rows)
    if can_employees:
        items += _people(session, as_at, scoped, scope_bu_ids)
    if can_external:
        items += [{**a, "type": "external", "detail_type": a["type"], "business_unit": None,
                   "date": a["date"].isoformat() if a.get("date") else None}
                  for a in ext_svc.alerts(session, as_at, scoped, scope_bu_ids)]
    counts: dict[str, int] = {}
    for a in items:
        counts[a["type"]] = counts.get(a["type"], 0) + 1
    if only:
        items = [a for a in items if a["type"] == only]
    rank = {"high": 0, "medium": 1, "info": 2, "low": 3}
    items.sort(key=lambda a: (rank.get(a["severity"], 2), a["type"], a["date"] or "9999", a["reference"]))
    return {"as_at": as_at.isoformat(), "alerts": items[:CAP], "total": len(items), "truncated": len(items) > CAP,
            "counts": counts}
