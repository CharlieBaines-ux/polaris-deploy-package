from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.api.scope_guards import require_codes_in_scope, require_employee_in_scope
from app.api.deps import Principal, correlation_id, require
from app.core.audit import record_audit
from app.core.database import get_session
from app.core.permissions import Perm
from app.schemas.employee import (
    AssignmentChange, CapacityChange, CompensationChange, EmployeeCreate, LeaverInput, NoticeInput,
)
from app.services import approval_workflow_service as wf
from app.services import employee_service as svc
from app.services import movement_service as moves
from app.services.effective_dating_service import EffectiveDatingError

router = APIRouter(prefix="/employees", tags=["employees"])


def _audit(session, p, request, action, emp_id, after=None, before=None, reason=None):
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action=action,
                 object_type="employee", object_id=emp_id, before=before, after=after,
                 reason=reason, correlation_id=correlation_id(request))


def _guard(fn):
    try:
        return fn()
    except svc.NotFound:
        raise HTTPException(404, "Employee not found") from None
    except (svc.DomainError, EffectiveDatingError) as exc:
        raise HTTPException(422, str(exc)) from None


def _visible_view(session, p: Principal, emp, as_at: date):
    v = svc.view(session, emp, as_at, include_comp=p.can(Perm.COMPENSATION_VIEW))
    if v is None:
        raise HTTPException(404, "Employee not found")
    if p.is_scoped:
        if svc.get_assignment_unit(session, emp, as_at) not in p.scope_bu_ids:
            raise HTTPException(404, "Employee not found")  # do not reveal out-of-scope existence
    return v


def _not_governed(session: Session) -> None:
    """Changes to an existing employee's assignment, FTE and pay are always movements (approval-governed)."""
    raise HTTPException(409, "Changes to assignment, FTE and pay are governed by an approval policy: "
                             "raise a movement instead")


@router.get("")
def list_employees(as_at: date | None = None, q: str | None = Query(None, max_length=100),
                   limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                   team_of: str | None = Query(None, max_length=50, description="only people under this leader"),
                   session: Session = Depends(get_session),
                   p: Principal = Depends(require(Perm.EMPLOYEE_VIEW))):
    total, items = _guard(lambda: svc.list_views(
        session, as_at or date.today(), include_comp=p.can(Perm.COMPENSATION_VIEW),
        scope_bu_ids=p.scope_bu_ids, scoped=p.is_scoped, q=q, limit=limit, offset=offset, team_of=team_of))
    return {"total": total, "items": items, "limit": limit, "offset": offset}


@router.post("", status_code=201)
def create_employee(body: EmployeeCreate, request: Request, session: Session = Depends(get_session),
                    p: Principal = Depends(require(Perm.EMPLOYEE_EDIT))):
    if body.compensation and not p.can(Perm.COMPENSATION_EDIT):
        raise HTTPException(403, "Permission denied: compensation")
    if p.is_scoped:  # new people come in through recruitment, offer approval and starters, not a direct create
        raise HTTPException(403, "New employees come in through recruitment and starters; direct creation is "
                                 "for company-wide HR only")
    a = body.assignment
    require_codes_in_scope(session, p, business_unit=a.business_unit, division=a.division, legal_entity=a.legal_entity)
    emp = _guard(lambda: svc.create_employee(session, body))
    out = svc.view(session, emp, body.start_date, include_comp=p.can(Perm.COMPENSATION_VIEW))
    _audit(session, p, request, "create", emp.employee_id, after=out)
    return out


@router.get("/{employee_id}")
def get_employee(employee_id: str, as_at: date | None = None, session: Session = Depends(get_session),
                 p: Principal = Depends(require(Perm.EMPLOYEE_VIEW))):
    emp = _guard(lambda: svc.get_employee(session, employee_id))
    return _visible_view(session, p, emp, as_at or date.today())


@router.get("/{employee_id}/history")
def get_history(employee_id: str, session: Session = Depends(get_session),
                p: Principal = Depends(require(Perm.EMPLOYEE_VIEW))):
    emp = _guard(lambda: svc.get_employee(session, employee_id))
    if p.is_scoped:
        _visible_view(session, p, emp, date.today())
    return svc.history_rows(session, emp, include_comp=p.can(Perm.COMPENSATION_VIEW))


@router.post("/{employee_id}/assignments", status_code=201)
def change_assignment(employee_id: str, body: AssignmentChange, request: Request,
                      session: Session = Depends(get_session),
                      p: Principal = Depends(require(Perm.EMPLOYEE_EDIT))):
    _not_governed(session)
    emp = _guard(lambda: svc.get_employee(session, employee_id))
    before = svc.view(session, emp, body.effective_from, include_comp=False)
    _guard(lambda: svc.change_assignment(session, emp, body.effective_from, body.assignment, body.reason))
    after = svc.view(session, emp, body.effective_from, include_comp=False)
    _audit(session, p, request, "assignment_change", employee_id, after, before, body.reason)
    return after


@router.post("/{employee_id}/capacity", status_code=201)
def change_capacity(employee_id: str, body: CapacityChange, request: Request,
                    session: Session = Depends(get_session),
                    p: Principal = Depends(require(Perm.EMPLOYEE_EDIT))):
    _not_governed(session)
    emp = _guard(lambda: svc.get_employee(session, employee_id))
    _guard(lambda: svc.change_capacity(session, emp, body.effective_from, body.fte, body.reason))
    _audit(session, p, request, "fte_change", employee_id, {"fte": str(body.fte)}, reason=body.reason)
    return {"employee_id": employee_id, "fte": str(body.fte), "effective_from": body.effective_from}


@router.post("/{employee_id}/compensation", status_code=201)
def change_compensation(employee_id: str, body: CompensationChange, request: Request,
                        session: Session = Depends(get_session),
                        p: Principal = Depends(require(Perm.COMPENSATION_EDIT))):
    _not_governed(session)
    emp = _guard(lambda: svc.get_employee(session, employee_id))
    c = body.compensation
    _guard(lambda: svc.change_compensation(session, emp, body.effective_from, c.base_salary,
                                           c.currency_code, body.reason))
    _audit(session, p, request, "compensation_change", employee_id,
           {"base_salary": str(c.base_salary), "currency_code": c.currency_code}, reason=body.reason)
    return {"employee_id": employee_id, "effective_from": body.effective_from}


@router.post("/{employee_id}/lifecycle/notice")
def notice(employee_id: str, body: NoticeInput, request: Request,
           session: Session = Depends(get_session), p: Principal = Depends(require(Perm.EMPLOYEE_EDIT))):
    emp = _guard(lambda: svc.get_employee(session, employee_id))
    require_employee_in_scope(session, p, emp)
    rec = _guard(lambda: svc.set_notice(session, emp, body.expected_leave_date))
    _audit(session, p, request, "notice", employee_id,
           {"expected_leave_date": rec.expected_leave_date})
    return {"employee_id": employee_id, "lifecycle_status": rec.lifecycle_status,
            "expected_leave_date": rec.expected_leave_date}


@router.post("/{employee_id}/lifecycle/leave")
def leave(employee_id: str, body: LeaverInput, request: Request,
          session: Session = Depends(get_session), p: Principal = Depends(require(Perm.EMPLOYEE_EDIT))):
    emp = _guard(lambda: svc.get_employee(session, employee_id))
    require_employee_in_scope(session, p, emp)
    if body.position_outcome != "vacant" and not p.can(Perm.POSITION_APPROVE):
        raise HTTPException(403, "Freezing or closing a position needs position:approve authority")
    if body.replacement_request and not p.can(Perm.RECRUITMENT_EDIT):
        raise HTTPException(403, "Requesting a replacement needs recruitment:edit")
    outcome = _guard(lambda: moves.leave_with_outcome(
        session, emp, body.actual_last_working_date, body.position_outcome, body.outcome_reason,
        body.replacement_request, p.user.id))
    rec = svc._employment(session, emp)
    _audit(session, p, request, "leaver", employee_id,
           {"actual_last_working_date": rec.actual_last_working_date, **outcome}, reason=body.outcome_reason)
    return {"employee_id": employee_id, "lifecycle_status": rec.lifecycle_status,
            "actual_last_working_date": rec.actual_last_working_date, **outcome}
