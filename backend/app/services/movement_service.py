"""Employee movements (spec 14.4): effective-dated changes that go through the approval engine.

A movement is only a proposal until its approval completes; `apply` then performs the change, in this
module and nowhere else, so governed fields are never edited around the workflow.
"""
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import BusinessUnit, Division, Employee, LegalEntity, EmployeeAssignment, EmployeeCapacity, EmployeeCompensation, EmploymentRecord
from app.models.movement import EmployeeMovement
from app.models.position import PositionOccupant
from app.schemas.employee import AssignmentInput, CompensationInput
from app.services import employee_service as emp_svc
from app.services import position_service as pos_svc
from app.services.effective_dating_service import EffectiveDatingError, as_at_clause, get_as_at
from app.services.employee_service import DomainError, NotFound

ASSIGN_FIELDS = ("business_unit", "division", "department", "legal_entity", "country", "work_location", "cost_centre",
                 "job_title", "grade", "manager_employee_id", "slt_member_employee_id", "exco_employee_id")
VIEW_TO_INPUT = {"manager_id": "manager_employee_id", "slt_member_id": "slt_member_employee_id",
                 "exco_id": "exco_employee_id"}
ZERO = Decimal(0)


def get_movement(session: Session, ref: str) -> EmployeeMovement:
    mv = session.scalars(select(EmployeeMovement).where(EmployeeMovement.movement_ref == ref)).first()
    if mv is None:
        raise NotFound(ref)
    return mv


def _merged_assignment(session: Session, emp: Employee, eff: date, change: dict) -> dict[str, Any]:
    cur = emp_svc.view(session, emp, eff, include_comp=False)
    if cur is None:
        raise DomainError("The employee is not employed on the effective date")
    base = {k: cur[k] for k in ("business_unit", "division", "department", "legal_entity", "country",
                                "work_location", "cost_centre", "job_title", "grade", "position_id")}
    base |= {VIEW_TO_INPUT[k]: cur[k] for k in VIEW_TO_INPUT}
    return base | change


def _target_unit(session: Session, merged: dict[str, Any]):
    div = session.scalars(select(Division).where(Division.code == merged.get("division"))).first()
    bu = session.scalars(select(BusinessUnit).where(BusinessUnit.code == merged.get("business_unit"))).first()
    ent = session.scalars(select(LegalEntity).where(LegalEntity.code == merged.get("legal_entity"))).first()
    return (bu.id, div.id, ent.id) if bu is not None and div is not None and ent is not None else None


def validate_change(session: Session, emp: Employee, kind: str, eff: date, change: dict) -> dict[str, Any]:
    """Normalise and test the proposal now, so a doomed movement is never submitted."""
    try:
        if kind == "assignment":
            allowed = {*ASSIGN_FIELDS, "position_id"}
            if not change or set(change) - allowed:
                raise DomainError(f"Assignment changes may only set: {', '.join(sorted(allowed))}")
            merged = _merged_assignment(session, emp, eff, change)
            emp_svc.resolve_assignment(session, AssignmentInput(**{k: v for k, v in merged.items() if k != "position_id"},
                                                                position_id=merged.get("position_id")))
            if change.get("position_id"):
                pos = pos_svc.get_position(session, change["position_id"])  # NotFound -> refused now, not at approval
                if pos.status != "approved":
                    raise DomainError(f"Position {pos.position_id} is '{pos.status}': only an approved position can be filled")
            return {k: (None if v == "" else v) for k, v in change.items()}
        if kind == "capacity":
            if set(change) != {"fte"}:
                raise DomainError("A capacity change takes exactly one field: fte")
            fte = Decimal(str(change["fte"]))
            if not ZERO < fte <= Decimal("1.5"):
                raise DomainError("FTE must be above 0 and at most 1.5")
            return {"fte": str(fte)}
        if set(change) != {"base_salary", "currency_code"}:
            raise DomainError("A compensation change takes base_salary and currency_code")
        c = CompensationInput(**change)
        return {"base_salary": str(c.base_salary), "currency_code": c.currency_code}
    except (ValidationError, ArithmeticError, ValueError) as exc:
        raise DomainError(f"Invalid change: {exc}") from None


def create_movement(session: Session, emp: Employee, kind: str, eff: date, reason: str, change: dict,
                    actor: uuid.UUID) -> EmployeeMovement:
    rec = session.scalars(select(EmploymentRecord).where(EmploymentRecord.employee_pk == emp.id)).one()
    if eff < rec.start_date:
        raise DomainError("The effective date precedes the employee's start date")
    if get_as_at(session, EmployeeAssignment, "employee_pk", emp.id, eff) is None:
        raise DomainError("The employee is not employed on the effective date")
    clean = validate_change(session, emp, kind, eff, change)
    n = (session.scalar(select(func.count()).select_from(EmployeeMovement)) or 0) + 1
    mv = EmployeeMovement(movement_ref=f"MOV-{n:05d}", employee_pk=emp.id, kind=kind, effective_from=eff,
                          reason=reason, change=clean, created_by=actor)
    session.add(mv)
    session.flush()
    return mv


def cancel_draft(session: Session, mv: EmployeeMovement) -> None:
    if mv.status != "draft":
        raise DomainError(f"Movement is {mv.status}")
    mv.status = "cancelled"


# ---------------- routing context ----------------
NO_BASELINE_PCT = "100000.00"  # no prior salary: treat as the largest possible rise so it never skips a threshold step


def _pct(before: Decimal, after: Decimal) -> str | None:
    if not before:
        return NO_BASELINE_PCT
    return str(((after - before) / before * 100).quantize(Decimal("0.01"), ROUND_HALF_UP))


def context(session: Session, mv: EmployeeMovement) -> dict[str, Any]:
    emp = session.get(Employee, mv.employee_pk)
    eff = mv.effective_from
    cur = emp_svc.view(session, emp, eff, include_comp=True)
    a = get_as_at(session, EmployeeAssignment, "employee_pk", emp.id, eff)
    ctx: dict[str, Any] = {"movement_ref": mv.movement_ref, "kind": mv.kind, "effective_from": eff.isoformat(),
                           "employee_id": emp.employee_id, "business_unit_id": str(a.business_unit_id),
                           "division_id": str(a.division_id), "legal_entity_id": str(a.legal_entity_id), "grade": cur["grade"], "new_grade": cur["grade"], "position_change": False,
                           "bu_change": False, "salary_change_pct": None}
    if mv.kind == "assignment":
        merged = _merged_assignment(session, emp, eff, mv.change)
        ctx["new_grade"] = merged["grade"]
        ctx["position_change"] = "position_id" in mv.change and (merged.get("position_id") or None) != (
            current_position_id(session, emp, eff, cur["position_id"]))
        ctx["bu_change"] = merged["business_unit"] != cur["business_unit"]
        # Where the person lands: the approver must manage the destination as well as the origin.
        target = _target_unit(session, merged)
        if target is not None:
            (ctx["new_business_unit_id"], ctx["new_division_id"], ctx["new_legal_entity_id"]) = (str(i) for i in target)
    elif mv.kind == "capacity":
        ctx |= {"fte_before": cur["fte"], "fte_after": mv.change["fte"]}
    else:
        before = Decimal(cur["salary"]["base_salary"]) if cur["salary"] else ZERO
        after = Decimal(mv.change["base_salary"])
        # Pay figures stay out of the routing context (approvers who cannot view pay can see it); only ratios route.
        ctx |= {"salary_change_pct": _pct(before, after),
                "currency_changed": bool(cur["salary"] and cur["salary"]["currency_code"] != mv.change["currency_code"])}
    return ctx


# ---------------- applying an approved movement ----------------
def _occupancy(session: Session, emp: Employee, eff: date) -> PositionOccupant | None:
    return session.scalars(select(PositionOccupant).where(
        PositionOccupant.employee_pk == emp.id, as_at_clause(PositionOccupant, eff))).first()


def current_position_id(session: Session, emp: Employee, eff: date, assigned: str | None = None) -> str | None:
    """The seat the person actually holds: occupancy is authoritative, the assignment link is the fallback."""
    occ = _occupancy(session, emp, eff)
    if occ is not None:
        return session.get(pos_svc.Position, occ.position_pk).position_id
    return assigned or None


def _move_seat(session: Session, emp: Employee, eff: date, old_pid: str | None, new_pid: str | None,
               fte: Decimal) -> None:
    try:
        if old_pid:
            pos_svc.vacate(session, pos_svc.get_position(session, old_pid), emp.employee_id, eff)
        if new_pid:
            pos_svc.occupy(session, pos_svc.get_position(session, new_pid), emp.employee_id, eff, fte, False, None)
    except EffectiveDatingError as exc:
        raise DomainError(str(exc)) from None


def take_snapshot(session: Session, mv: EmployeeMovement) -> dict[str, Any]:
    """What the approver's routing was based on; apply refuses if the record has moved on since."""
    emp, eff = session.get(Employee, mv.employee_pk), mv.effective_from
    cur = emp_svc.view(session, emp, eff, include_comp=True)
    if mv.kind == "assignment":
        return {k: cur[k] for k in ("business_unit", "division", "department", "legal_entity", "country",
                                    "work_location", "cost_centre", "job_title", "grade", "manager_id")} | {
            "seat": current_position_id(session, emp, eff, cur["position_id"])}
    if mv.kind == "capacity":
        return {"fte": cur["fte"]}
    return {"salary": cur["salary"]["base_salary"] if cur["salary"] else None,
            "currency": cur["salary"]["currency_code"] if cur["salary"] else None}


def apply(session: Session, mv: EmployeeMovement) -> None:
    if mv.status != "pending_approval":
        raise DomainError(f"Movement is '{mv.status}': only a movement pending approval can be applied")
    if mv.snapshot is not None and take_snapshot(session, mv) != mv.snapshot:
        raise DomainError("The employee record changed after this movement was submitted; cancel it and raise a new one")
    emp, eff = session.get(Employee, mv.employee_pk), mv.effective_from
    if mv.kind == "assignment":
        cur = emp_svc.view(session, emp, eff, include_comp=False)
        merged = _merged_assignment(session, emp, eff, mv.change)
        emp_svc.change_assignment(session, emp, eff, AssignmentInput(**merged), mv.reason)
        old = current_position_id(session, emp, eff, cur["position_id"])
        new = merged.get("position_id") or None
        if "position_id" not in mv.change:  # not a seat change: leave the seat alone
            new = old
        if old != new:
            cap = get_as_at(session, EmployeeCapacity, "employee_pk", emp.id, eff)
            occ = _occupancy(session, emp, eff)
            if occ is not None and occ.effective_from == eff:  # seat started the same day: replace it, nothing to end
                session.delete(occ)
                session.flush()
                old = None
            _move_seat(session, emp, eff, old, new, cap.fte)
    elif mv.kind == "capacity":
        fte = Decimal(mv.change["fte"])
        emp_svc.change_capacity(session, emp, eff, fte, mv.reason)
        occ = _occupancy(session, emp, eff)
        if occ is not None:
            pos = session.get(pos_svc.Position, occ.position_pk)
            if occ.effective_from == eff:  # starts on the same day: resize in place, still within approved FTE
                if pos_svc.occupied_fte(session, pos, eff) - occ.fte + fte > _approved(session, pos, eff):
                    raise DomainError("The new FTE would exceed the position's approved FTE")
                occ.fte = fte
            else:
                _move_seat(session, emp, eff, pos.position_id, pos.position_id, fte)
    else:
        emp_svc.change_compensation(session, emp, eff, Decimal(mv.change["base_salary"]), mv.change["currency_code"],
                                    mv.reason)
    mv.status, mv.applied_at = "applied", datetime.now(UTC)


def _approved(session: Session, pos, eff: date) -> Decimal:
    base = get_as_at(session, pos_svc.PositionBaseline, "position_pk", pos.id, eff)
    return base.approved_fte if base else ZERO


def view(session: Session, mv: EmployeeMovement, include_money: bool) -> dict[str, Any]:
    emp = session.get(Employee, mv.employee_pk)
    hide = mv.kind == "compensation" and not include_money
    return {"movement_ref": mv.movement_ref, "employee_id": emp.employee_id, "kind": mv.kind,
            "effective_from": mv.effective_from, "reason": mv.reason, "status": mv.status,
            "change": None if hide else mv.change, "applied_at": mv.applied_at}


# ---------------- leavers: what happens to the seat (spec 14.3) ----------------
def leave_with_outcome(session: Session, emp: Employee, last_day: date, outcome: str, reason: str | None,
                       replacement: bool, actor: uuid.UUID) -> dict[str, Any]:
    """Records the exit, ends occupancy (set_leaver), then applies the authorised outcome for the seat.

    Business rules are checked before the first write; the request transaction rolls back on any later failure."""
    from app.schemas.recruitment import VacancyCreate
    from app.services import recruitment_service as rec

    if outcome != "vacant":  # freezing/closing a seat is approval-governed: raise a position_status request afterwards
        raise DomainError(f"A position cannot be marked {outcome} here: record the exit with the position left vacant, "
                          "then raise an approval request of type 'position_status'")
    if replacement and outcome != "vacant":
        raise DomainError("A replacement can only be requested when the position stays vacant")
    a = get_as_at(session, EmployeeAssignment, "employee_pk", emp.id, last_day)
    pid = current_position_id(session, emp, last_day, a.position_id if a else None)
    if outcome != "vacant" and not pid:
        raise DomainError("The employee has no position to freeze or close")
    if replacement and not pid:
        raise DomainError("The employee has no position to replace")
    occ = _occupancy(session, emp, last_day) if pid else None
    out: dict[str, Any] = {"position_outcome": outcome, "replacement_vacancy_ref": None}
    after = last_day + timedelta(days=1)
    if pid and outcome != "vacant":  # same rules as the position status route, checked before anything is written
        pos = pos_svc.get_position(session, pid)
        if pos.status != "approved":
            raise DomainError(f"The position is '{pos.status}': only an approved position can be {outcome}")
        others = pos_svc.occupied_fte(session, pos, after) - (occ.fte if occ else ZERO)
        if outcome == "closed" and others > 0:
            raise DomainError("Cannot close a position that still has other occupants; vacate them first")
    for model in (EmployeeAssignment, EmployeeCapacity, EmployeeCompensation, PositionOccupant):
        if session.scalar(select(model.id).where(model.employee_pk == emp.id, model.effective_from > last_day).limit(1)):
            raise DomainError("Future-dated changes exist after that date; resolve them before recording the exit")
    emp_svc.set_leaver(session, emp, last_day)
    if pid and outcome != "vacant":
        pos_svc.change_status(session, pos_svc.get_position(session, pid), outcome, after)
    if replacement:
        v = rec.open_vacancy(session, VacancyCreate(position_id=pid, fte=occ.fte if occ else get_as_at(session, EmployeeCapacity, "employee_pk", emp.id, last_day).fte), actor,
                             available_on=last_day + timedelta(days=1), replacement_for=emp.id)
        out["replacement_vacancy_ref"] = v.vacancy_ref
    return out
