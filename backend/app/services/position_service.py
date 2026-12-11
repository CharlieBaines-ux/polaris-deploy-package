from app.core.scope import as_scope
from app.core.search import LIKE_ESCAPE, contains_pattern
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    BusinessUnit, CostCentre, Country, Department, Division, Employee, EmployeeAssignment,
    LegalEntity, Position, PositionBaseline, PositionOccupant, WorkLocation,
)
from app.schemas.employee import AssignmentInput
from app.schemas.position import BaselineInput, PositionCreate
from app.services.effective_dating_service import (
    EffectiveDatingError, add_version, as_at_clause, get_as_at, history,
)
from app.services.employee_service import DomainError, NotFound, _eid, _Lookup, resolve_assignment

_NON_BASELINE = {"position_id"}


def get_position(session: Session, position_id: str) -> Position:
    pos = session.scalars(select(Position).where(Position.position_id == position_id)).first()
    if pos is None:
        raise NotFound(position_id)
    return pos


def _baseline_values(session: Session, b: BaselineInput) -> dict[str, Any]:
    vals = {k: v for k, v in resolve_assignment(session, b.assignment).items() if k not in _NON_BASELINE}
    vals.update(approved_fte=b.approved_fte, salary_min=b.salary_min, salary_max=b.salary_max,
                currency_code=b.currency_code, approved_cost=b.approved_cost)
    return vals


def create_position(session: Session, data: PositionCreate) -> Position:
    if session.scalar(select(Position.id).where(Position.position_id == data.position_id)):
        raise DomainError(f"Position ID already exists: {data.position_id}")
    pred = None
    if data.predecessor_position_id:
        pred = get_position(session, data.predecessor_position_id)
    values = _baseline_values(session, data.baseline)
    pos = Position(position_id=data.position_id, planned_start_date=data.planned_start_date,
                   predecessor_pk=pred.id if pred else None)
    session.add(pos)
    session.flush()
    session.add(PositionBaseline(position_pk=pos.id, effective_from=data.effective_from or date.today(),
                                 **values))
    session.flush()
    return pos


def approve(session: Session, pos: Position, on: date) -> Position:
    if pos.status not in ("proposed", "pending_approval"):
        raise DomainError(f"Cannot approve a position in status '{pos.status}'")
    pos.status, pos.approval_date = "approved", on
    return pos


def change_status(session: Session, pos: Position, status: str, as_at: date) -> Position:
    check_status_change(session, pos, status, as_at)
    pos.status = status
    return pos


def check_status_change(session: Session, pos: Position, status: str, as_at: date) -> None:
    if pos.status == "closed":
        raise DomainError("A closed position cannot be changed")
    if status == "approved":
        if pos.status != "frozen":
            raise DomainError("Only a frozen position can be re-opened this way; use approve for new positions")
    elif status == "closed" and occupied_fte(session, pos, as_at) > 0:
        raise DomainError("Cannot close an occupied position; vacate it first")
    elif pos.status in ("proposed", "pending_approval") and status == "frozen":
        raise DomainError("Only approved positions can be frozen")


def amend_baseline(session: Session, pos: Position, effective_from: date, b: BaselineInput, reason: str,
                   via_workflow: bool = False):
    if pos.status == "closed":
        raise DomainError("A closed position cannot be amended")
    if pos.status != "proposed" and not via_workflow:
        raise DomainError("An approved baseline is protected: change it through a headcount change request")
    return add_version(session, PositionBaseline, "position_pk", pos.id,
                       _baseline_values(session, b), effective_from, reason)


def occupied_fte(session: Session, pos: Position, as_at: date) -> Decimal:
    rows = session.scalars(select(PositionOccupant).where(
        PositionOccupant.position_pk == pos.id, as_at_clause(PositionOccupant, as_at)))
    return sum((r.fte for r in rows), Decimal("0"))


def occupy(session: Session, pos: Position, employee_id: str, effective_from: date, fte: Decimal,
           authorised_exception: bool, reason: str | None) -> PositionOccupant:
    if pos.status != "approved":
        raise DomainError(f"Position is '{pos.status}'; only approved positions can be occupied")
    base = get_as_at(session, PositionBaseline, "position_pk", pos.id, effective_from)
    if base is None:
        raise DomainError("Position has no approved baseline in force on that date")
    emp = session.scalars(select(Employee).where(Employee.employee_id == employee_id)).first()
    if emp is None:
        raise DomainError(f"Unknown employee: {employee_id}")
    clash = session.scalars(select(PositionOccupant).where(
        PositionOccupant.employee_pk == emp.id,
        (PositionOccupant.effective_to.is_(None)) | (PositionOccupant.effective_to > effective_from))).first()
    if clash:
        raise DomainError("Employee already occupies a position over this period; vacate it first")
    total = occupied_fte(session, pos, effective_from) + fte
    if total > base.approved_fte and not authorised_exception:
        raise DomainError(f"Occupancy {total} FTE exceeds approved {base.approved_fte} FTE; "
                          "an explicitly authorised exception is required")
    if authorised_exception and not reason:
        raise DomainError("An authorised exception requires a reason")
    occ = PositionOccupant(position_pk=pos.id, employee_pk=emp.id, effective_from=effective_from,
                           fte=fte, authorised_exception=authorised_exception, change_reason=reason)
    session.add(occ)
    session.flush()
    from app.services import recruitment_service as rec_svc  # a seat filled directly shrinks the untouched auto vacancy
    rec_svc.trim_auto(session, pos, effective_from)
    return occ


def vacate(session: Session, pos: Position, employee_id: str, effective_to: date) -> PositionOccupant:
    emp = session.scalars(select(Employee).where(Employee.employee_id == employee_id)).first()
    occ = session.scalars(select(PositionOccupant).where(
        PositionOccupant.position_pk == pos.id, PositionOccupant.employee_pk == (emp.id if emp else None),
        PositionOccupant.effective_to.is_(None))).first()
    if occ is None:
        raise DomainError("Employee is not currently an occupant of this position")
    if effective_to <= occ.effective_from:
        raise EffectiveDatingError("effective_to must be after the occupancy start")
    occ.effective_to = effective_to
    return occ


def _visible_occupants(session: Session, occupants, as_at: date, scope_bu_ids) -> list[str | None]:
    out = []
    for o in occupants:
        if scope_bu_ids is not None:
            a = get_as_at(session, EmployeeAssignment, "employee_pk", o.employee_pk, as_at)
            if a is None or (a.business_unit_id, a.division_id, a.legal_entity_id) not in as_scope(scope_bu_ids):
                continue
        out.append(_eid(session, o.employee_pk))
    return out


_PAY_FIELDS = ("salary_min", "salary_max", "approved_cost")


def _row(session: Session, pos: Position, base: PositionBaseline, as_at: date, lk: _Lookup,
         include_comp: bool = True, occ_scope=None) -> dict[str, Any]:
    occ = occupied_fte(session, pos, as_at)
    occupants = session.scalars(select(PositionOccupant).where(
        PositionOccupant.position_pk == pos.id, as_at_clause(PositionOccupant, as_at)))
    vacant = max(base.approved_fte - occ, Decimal("0"))
    if pos.status == "approved":
        eff = "occupied" if occ > 0 and vacant == 0 else ("part_filled" if occ > 0 else "vacant")
    else:
        eff = pos.status
    out = {
        "position_id": pos.position_id, "status": pos.status, "effective_status": eff,
        "business_unit": lk.code(BusinessUnit, base.business_unit_id),
        "division": lk.code(Division, base.division_id), "department": lk.code(Department, base.department_id),
        "legal_entity": lk.code(LegalEntity, base.legal_entity_id), "country": lk.code(Country, base.country_id),
        "work_location": lk.code(WorkLocation, base.work_location_id),
        "cost_centre": lk.code(CostCentre, base.cost_centre_id),
        "job_title": base.job_title, "grade": base.grade, "manager_id": _eid(session, base.manager_pk),
        "approved_fte": str(base.approved_fte), "occupied_fte": str(occ), "vacant_fte": str(vacant),
        "over_occupied": occ > base.approved_fte,
        "salary_min": str(base.salary_min) if base.salary_min is not None else None,
        "salary_max": str(base.salary_max) if base.salary_max is not None else None,
        "currency_code": base.currency_code,
        "approved_cost": str(base.approved_cost) if base.approved_cost is not None else None,
        "occupants": _visible_occupants(session, occupants, as_at, occ_scope),
        "approval_date": pos.approval_date, "planned_start_date": pos.planned_start_date,
        "as_at": as_at.isoformat(),
    }
    if not include_comp:
        for f in _PAY_FIELDS:
            out.pop(f)
    return out


def list_positions(session: Session, as_at: date, *, scoped: bool, scope_bu_ids, status: str | None,
                   q: str | None, include_comp: bool = True) -> list[dict[str, Any]]:
    stmt = (select(Position, PositionBaseline).join(PositionBaseline, PositionBaseline.position_pk == Position.id)
            .where(as_at_clause(PositionBaseline, as_at)).order_by(Position.position_id))
    if scoped:
        stmt = stmt.where(as_scope(scope_bu_ids).clause(PositionBaseline.business_unit_id, PositionBaseline.division_id,
                                                         PositionBaseline.legal_entity_id))
    if q:
        like = contains_pattern(q)
        stmt = stmt.where(Position.position_id.ilike(like, escape=LIKE_ESCAPE)
                          | PositionBaseline.job_title.ilike(like, escape=LIKE_ESCAPE))
    lk = _Lookup(session)
    rows = [_row(session, p, b, as_at, lk, include_comp, scope_bu_ids if scoped else None)
            for p, b in session.execute(stmt)]
    return [r for r in rows if status is None or r["effective_status"] == status]


def position_detail(session: Session, pos: Position, as_at: date, include_comp: bool = True,
                    occ_scope=None) -> dict[str, Any] | None:
    base = get_as_at(session, PositionBaseline, "position_pk", pos.id, as_at)
    return _row(session, pos, base, as_at, _Lookup(session), include_comp, occ_scope) if base else None


def baseline_history(session: Session, pos: Position, include_comp: bool = True) -> list[dict[str, Any]]:
    out = []
    for b in history(session, PositionBaseline, "position_pk", pos.id):
        row = {"effective_from": b.effective_from, "effective_to": b.effective_to, "reason": b.change_reason,
               "job_title": b.job_title, "grade": b.grade, "approved_fte": str(b.approved_fte),
               "currency_code": b.currency_code}
        if include_comp:
            row["approved_cost"] = str(b.approved_cost) if b.approved_cost is not None else None
        out.append(row)
    return out


def reconcile(session: Session, as_at: date) -> dict[str, Any]:
    """Cross-check positions, occupancy and employee records (spec phase-3 exit criterion)."""
    rows = list_positions(session, as_at, scoped=False, scope_bu_ids=None, status=None, q=None)
    approved = [r for r in rows if r["status"] == "approved"]
    pos_by_id = {r["position_id"]: r for r in rows}
    mismatches = []
    for a in session.scalars(select(EmployeeAssignment).where(as_at_clause(EmployeeAssignment, as_at))):
        eid = _eid(session, a.employee_pk)
        occupies = [pid for pid, r in pos_by_id.items() if eid in r["occupants"]]
        claimed = a.position_id
        if claimed and claimed not in occupies:
            mismatches.append({"employee_id": eid, "issue": "employee_record_position_not_occupied",
                               "claimed": claimed, "occupied": occupies})
        elif occupies and claimed not in occupies:
            mismatches.append({"employee_id": eid, "issue": "occupant_without_employee_record_link",
                               "claimed": claimed, "occupied": occupies})
    return {
        "as_at": as_at.isoformat(), "positions": len(rows), "approved_positions": len(approved),
        "approved_fte": str(sum((Decimal(r["approved_fte"]) for r in approved), Decimal("0"))),
        "occupied_fte": str(sum((Decimal(r["occupied_fte"]) for r in approved), Decimal("0"))),
        "vacant_fte": str(sum((Decimal(r["vacant_fte"]) for r in approved), Decimal("0"))),
        "vacant_positions": [r["position_id"] for r in approved if r["effective_status"] == "vacant"],
        "over_occupied": [r["position_id"] for r in approved if r["over_occupied"]],
        "mismatches": mismatches,
    }
