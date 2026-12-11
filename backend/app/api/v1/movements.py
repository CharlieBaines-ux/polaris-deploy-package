from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.scope_guards import require_codes_in_scope
from app.api.deps import Principal, correlation_id, require
from app.core.audit import record_audit
from app.core.database import get_session
from app.core.permissions import Perm
from app.models import Employee
from app.models.movement import EmployeeMovement
from app.schemas.movement import MovementCreate
from app.services import approval_workflow_service as wf
from app.services import employee_service as emp_svc
from app.services import movement_service as svc
from app.services.effective_dating_service import EffectiveDatingError
from app.services.employee_service import DomainError, NotFound
from app.services.fx_conversion_service import FxError

router = APIRouter(prefix="/movements", tags=["movements"])


def _guard(fn):
    try:
        return fn()
    except NotFound:
        raise HTTPException(404, "Not found") from None
    except (DomainError, FxError, EffectiveDatingError) as exc:
        raise HTTPException(422, str(exc)) from None


def _audit(session, p, request, action, ref, after=None, reason=None):
    # Pay figures live under a redacted key so the admin-readable audit log never shows them.
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action=action, object_type="movement",
                 object_id=ref, after=after, reason=reason, correlation_id=correlation_id(request))


def _in_scope(session: Session, p: Principal, emp: Employee, mv: EmployeeMovement) -> bool:
    if not p.is_scoped:
        return True
    return emp_svc.get_assignment_unit(session, emp, mv.effective_from) in p.scope_bu_ids


def _get(session: Session, p: Principal, ref: str) -> EmployeeMovement:
    mv = _guard(lambda: svc.get_movement(session, ref))
    if not _in_scope(session, p, session.get(Employee, mv.employee_pk), mv):
        raise HTTPException(404, "Not found")
    return mv


@router.get("")
def list_movements(status: str | None = None, session: Session = Depends(get_session),
                   p: Principal = Depends(require(Perm.EMPLOYEE_VIEW))):
    q = select(EmployeeMovement).order_by(EmployeeMovement.movement_ref)
    if status:
        q = q.where(EmployeeMovement.status == status)
    money = p.can(Perm.COMPENSATION_VIEW)
    return [svc.view(session, m, money) for m in session.scalars(q)
            if _in_scope(session, p, session.get(Employee, m.employee_pk), m)]


@router.post("", status_code=201)
def create_movement(body: MovementCreate, request: Request, session: Session = Depends(get_session),
                    p: Principal = Depends(require(Perm.EMPLOYEE_EDIT))):
    if body.kind == "compensation" and not p.can(Perm.COMPENSATION_EDIT):
        raise HTTPException(403, "Permission denied: compensation")
    emp = _guard(lambda: emp_svc.get_employee(session, body.employee_id))
    if p.is_scoped:
        if emp_svc.get_assignment_unit(session, emp, body.effective_from) not in p.scope_bu_ids:
            raise HTTPException(404, "Not found")
        if body.kind == "assignment":  # and where the person is going must be theirs too
            merged = _guard(lambda: svc._merged_assignment(session, emp, body.effective_from, body.change))
            require_codes_in_scope(session, p, business_unit=merged.get("business_unit"),
                                   division=merged.get("division"), legal_entity=merged.get("legal_entity"))
    mv = _guard(lambda: svc.create_movement(session, emp, body.kind, body.effective_from, body.reason, body.change,
                                            p.user.id))
    _audit(session, p, request, "create", mv.movement_ref,
           {"employee_id": body.employee_id, "kind": body.kind, "effective_from": body.effective_from.isoformat(),
            **({"compensation": mv.change} if body.kind == "compensation" else {"change": mv.change})},
           body.reason)
    return svc.view(session, mv, p.can(Perm.COMPENSATION_VIEW))


@router.get("/{ref}")
def get_movement(ref: str, session: Session = Depends(get_session),
                 p: Principal = Depends(require(Perm.EMPLOYEE_VIEW))):
    return svc.view(session, _get(session, p, ref), p.can(Perm.COMPENSATION_VIEW))


@router.post("/{ref}/submit", status_code=201)
def submit(ref: str, request: Request, session: Session = Depends(get_session),
           p: Principal = Depends(require(Perm.EMPLOYEE_EDIT))):
    mv = _get(session, p, ref)
    try:
        req = wf.create_request(session, p, "movement", mv.movement_ref, None, None, correlation_id(request))
    except wf.ApprovalForbidden as exc:
        raise HTTPException(403, str(exc)) from None
    except (DomainError, NotFound, EffectiveDatingError) as exc:
        raise HTTPException(422, str(exc)) from None
    return {"movement_ref": ref, "status": mv.status, "approval_request_id": str(req.id)}


@router.post("/{ref}/cancel")
def cancel(ref: str, request: Request, session: Session = Depends(get_session),
           p: Principal = Depends(require(Perm.EMPLOYEE_EDIT))):
    mv = _get(session, p, ref)
    _guard(lambda: svc.cancel_draft(session, mv))
    _audit(session, p, request, "cancel", ref)
    return svc.view(session, mv, p.can(Perm.COMPENSATION_VIEW))
