from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.api.scope_guards import require_codes_in_scope
from app.api.deps import not_entity_scoped, Principal, correlation_id, require
from app.core.audit import record_audit
from app.core.database import get_session
from app.core.permissions import Perm
from app.schemas.position import BaselineChange, OccupyInput, PositionCreate, StatusChange, VacateInput
from app.services import approval_workflow_service as wf
from app.services import position_service as svc
from app.services.effective_dating_service import EffectiveDatingError
from app.services.employee_service import DomainError, NotFound

router = APIRouter(prefix="/positions", tags=["positions"])


def _guard(fn):
    try:
        return fn()
    except NotFound:
        raise HTTPException(404, "Not found") from None
    except (DomainError, EffectiveDatingError) as exc:
        raise HTTPException(422, str(exc)) from None


def _audit(session, p, request, action, pid, after=None, before=None, reason=None):
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action=action,
                 object_type="position", object_id=pid, before=before, after=after, reason=reason,
                 correlation_id=correlation_id(request))


def _in_scope(session, p: Principal, pos, as_at: date) -> dict:
    d = svc.position_detail(session, pos, as_at, p.can(Perm.COMPENSATION_VIEW),
                            p.scope_bu_ids if p.is_scoped else None)
    if d is None:
        raise HTTPException(404, "Not found")
    if p.is_scoped:
        from app.models import BusinessUnit, Division, LegalEntity
        from sqlalchemy import select
        bu = session.scalar(select(BusinessUnit.id).where(BusinessUnit.code == d["business_unit"]))
        div = session.scalar(select(Division.id).where(Division.code == d["division"]))
        ent = session.scalar(select(LegalEntity.id).where(LegalEntity.code == d["legal_entity"]))
        if (bu, div, ent) not in p.scope_bu_ids:
            raise HTTPException(404, "Not found")
    return d


@router.get("")
def list_positions(as_at: date | None = None, status: str | None = None,
                   q: str | None = Query(None, max_length=100), session: Session = Depends(get_session),
                   p: Principal = Depends(require(Perm.POSITION_VIEW))):
    return svc.list_positions(session, as_at or date.today(), scoped=p.is_scoped,
                              scope_bu_ids=p.scope_bu_ids, status=status, q=q,
                              include_comp=p.can(Perm.COMPENSATION_VIEW))


@router.get("/reconciliation", dependencies=[Depends(not_entity_scoped)])
def reconciliation(as_at: date | None = None, session: Session = Depends(get_session),
                   p: Principal = Depends(require(Perm.POSITION_EDIT))):
    # Unscoped by design: reconciliation is an HR control, so it needs edit rights, not just view.
    return svc.reconcile(session, as_at or date.today())


@router.post("", status_code=201)
def create_position(body: PositionCreate, request: Request, session: Session = Depends(get_session),
                    p: Principal = Depends(require(Perm.POSITION_EDIT))):
    a = body.baseline.assignment
    require_codes_in_scope(session, p, business_unit=a.business_unit, division=a.division, legal_entity=a.legal_entity)
    pos = _guard(lambda: svc.create_position(session, body))
    out = svc.position_detail(session, pos, body.effective_from or date.today())
    _audit(session, p, request, "create", pos.position_id, after=out)
    return out


@router.get("/{position_id}")
def get_position(position_id: str, as_at: date | None = None, session: Session = Depends(get_session),
                 p: Principal = Depends(require(Perm.POSITION_VIEW))):
    pos = _guard(lambda: svc.get_position(session, position_id))
    return _in_scope(session, p, pos, as_at or date.today())


@router.get("/{position_id}/history")
def baseline_history(position_id: str, session: Session = Depends(get_session),
                     p: Principal = Depends(require(Perm.POSITION_VIEW))):
    pos = _guard(lambda: svc.get_position(session, position_id))
    if p.is_scoped:
        _in_scope(session, p, pos, date.today())
    return svc.baseline_history(session, pos, p.can(Perm.COMPENSATION_VIEW))


@router.post("/{position_id}/status")
def set_status(position_id: str, body: StatusChange, request: Request,
               session: Session = Depends(get_session), p: Principal = Depends(require(Perm.POSITION_EDIT))):
    raise HTTPException(409, "Position status changes need approval: raise an approval request of type "
                             "'position_status' with payload {status, reason}")


@router.post("/{position_id}/baseline", status_code=201)
def amend_baseline(position_id: str, body: BaselineChange, request: Request,
                   session: Session = Depends(get_session), p: Principal = Depends(require(Perm.POSITION_EDIT))):
    pos = _guard(lambda: svc.get_position(session, position_id))
    if p.is_scoped:
        _in_scope(session, p, pos, date.today())  # the seat is theirs now ...
        a = body.baseline.assignment  # ... and must stay theirs after the change
        require_codes_in_scope(session, p, business_unit=a.business_unit, division=a.division,
                               legal_entity=a.legal_entity)
    before = svc.position_detail(session, pos, body.effective_from)
    _guard(lambda: svc.amend_baseline(session, pos, body.effective_from, body.baseline, body.reason))
    after = svc.position_detail(session, pos, body.effective_from)
    _audit(session, p, request, "baseline_change", position_id, after, before, body.reason)
    return after


def _not_governed(session: Session) -> None:
    """Seat changes are always movements (approval-governed; see employees.py)."""
    raise HTTPException(409, "Seat changes are governed by an approval policy: raise a movement instead")


@router.post("/{position_id}/occupants", status_code=201)
def occupy(position_id: str, body: OccupyInput, request: Request, session: Session = Depends(get_session),
           p: Principal = Depends(require(Perm.POSITION_EDIT))):
    _not_governed(session)
    pos = _guard(lambda: svc.get_position(session, position_id))
    _guard(lambda: svc.occupy(session, pos, body.employee_id, body.effective_from, body.fte,
                              body.authorised_exception, body.reason))
    _audit(session, p, request, "occupy", position_id,
           {"employee_id": body.employee_id, "fte": str(body.fte),
            "authorised_exception": body.authorised_exception}, reason=body.reason)
    return svc.position_detail(session, pos, body.effective_from)


@router.post("/{position_id}/vacate")
def vacate(position_id: str, body: VacateInput, request: Request, session: Session = Depends(get_session),
           p: Principal = Depends(require(Perm.POSITION_EDIT))):
    _not_governed(session)
    pos = _guard(lambda: svc.get_position(session, position_id))
    _guard(lambda: svc.vacate(session, pos, body.employee_id, body.effective_to))
    _audit(session, p, request, "vacate", position_id,
           {"employee_id": body.employee_id, "effective_to": body.effective_to})
    return svc.position_detail(session, pos, body.effective_to)
