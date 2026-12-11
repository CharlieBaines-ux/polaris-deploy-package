from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, correlation_id, require
from app.core.audit import record_audit
from app.core.database import get_session
from app.core.permissions import Perm
from app.models import OfferRequest, Position
from app.schemas.offer import OfferCreate, OfferUpdate
from app.schemas.recruitment import Acceptance, Reason
from app.services import recruitment_service as rec
from app.services import approval_workflow_service as wf
from app.services import offer_service as svc
from app.services.effective_dating_service import EffectiveDatingError
from app.services.employee_service import DomainError, NotFound
from app.services.fx_conversion_service import FxError

router = APIRouter(prefix="/offers", tags=["offers"])


def _guard(fn):
    try:
        return fn()
    except NotFound:
        raise HTTPException(404, "Not found") from None
    except (DomainError, FxError, EffectiveDatingError, wf.ApprovalForbidden) as exc:
        raise HTTPException(422, str(exc)) from None


def _audit(session, p, request, action, ref, after=None, reason=None):
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action=action, object_type="offer",
                 object_id=ref, after=after, reason=reason, correlation_id=correlation_id(request))


def _money_ok(session: Session, p: Principal, offer: OfferRequest) -> bool:
    """Package details: compensation roles, or an approver who can act on (or already acted on) its request."""
    if p.can(Perm.COMPENSATION_VIEW):
        return True
    from app.models import ApprovalDecision, ApprovalRequest

    for req in session.scalars(select(ApprovalRequest).where(
            ApprovalRequest.request_type == "offer", ApprovalRequest.subject_id == offer.offer_ref)):
        step = wf.pending_step(session, req)
        if step and req.requester_id != p.user.id and wf.acting_capacity(session, p, step, req.context)[0]:
            return True
        if session.scalar(select(ApprovalDecision.id).where(
                ApprovalDecision.request_id == req.id,
                (ApprovalDecision.actor_id == p.user.id) | (ApprovalDecision.on_behalf_of_id == p.user.id))
        ) and wf._still_in_scope(p.role.value, p.scope_bu_ids, req.context):  # a past decision lapses with scope
            return True
    return False


def _get(session: Session, p: Principal, ref: str, lock: bool = False) -> OfferRequest:
    offer = _guard(lambda: svc.get_offer(session, ref, lock))
    if p.is_scoped:
        pos = session.get(Position, offer.position_pk)
        v = svc.current_version(session, offer)
        if _guard(lambda: _unit_for_start(session, pos, v.start_date)) not in p.scope_bu_ids:
            raise HTTPException(404, "Not found")
    return offer


def _unit_for_start(session: Session, pos: Position, on):
    b = svc._baseline_for(session, pos, on)
    return (b.business_unit_id, b.division_id, b.legal_entity_id)


def _require_scope_for_terms(session: Session, p: Principal, position_id: str, start_date, employee_ids=()) -> None:
    """Scoped users (SLT, manager, scoped ExCo) may only act on offers whose position, at the start date, and whose
    named people sit in their business units. Anything else is a 404, so nothing out of scope is revealed."""
    if not p.is_scoped:
        return
    pos = session.scalars(select(Position).where(Position.position_id == position_id)).first()
    if pos is None or _guard(lambda: _unit_for_start(session, pos, start_date)) not in p.scope_bu_ids:
        raise HTTPException(404, "Not found")
    from datetime import date as _date

    from app.models import Employee, EmployeeAssignment
    from app.services.effective_dating_service import get_as_at

    for eid in filter(None, employee_ids):
        pk = session.scalar(select(Employee.id).where(Employee.employee_id == eid))
        a = get_as_at(session, EmployeeAssignment, "employee_pk", pk, _date.today()) if pk else None
        if a is None or (a.business_unit_id, a.division_id, a.legal_entity_id) not in p.scope_bu_ids:
            raise HTTPException(404, "Not found")


@router.get("")
def list_offers(session: Session = Depends(get_session), p: Principal = Depends(require(Perm.OFFER_VIEW))):
    out = []
    for o in session.scalars(select(OfferRequest).order_by(OfferRequest.offer_ref)):
        try:
            _get(session, p, o.offer_ref)
        except HTTPException:
            continue
        out.append(svc.offer_view(session, o, _money_ok(session, p, o)))
    return out


@router.post("", status_code=201)
def create_offer(body: OfferCreate, request: Request, session: Session = Depends(get_session),
                 p: Principal = Depends(require(Perm.OFFER_EDIT))):
    _require_scope_for_terms(session, p, body.position_id, body.start_date,
                             [body.hiring_manager_employee_id, body.slt_owner_employee_id])
    offer = _guard(lambda: svc.create_offer(session, body, p.user.id))
    out = svc.offer_view(session, offer, include_money=p.can(Perm.COMPENSATION_VIEW))
    # Package terms go under a redacted key so the audit log (readable by admin) never exposes pay.
    _audit(session, p, request, "create", offer.offer_ref,
           after={"offer_ref": offer.offer_ref, "position_id": body.position_id,
                  "compensation": svc.version_out(svc.current_version(session, offer))})
    return out


@router.get("/{offer_ref}")
def get_offer(offer_ref: str, session: Session = Depends(get_session), p: Principal = Depends(require(Perm.OFFER_VIEW))):
    offer = _get(session, p, offer_ref)
    return svc.offer_view(session, offer, _money_ok(session, p, offer))


@router.get("/{offer_ref}/versions")
def versions(offer_ref: str, session: Session = Depends(get_session), p: Principal = Depends(require(Perm.OFFER_VIEW))):
    offer = _get(session, p, offer_ref)
    return svc.versions_out(session, offer, _money_ok(session, p, offer))


@router.put("/{offer_ref}")
def revise(offer_ref: str, body: OfferUpdate, request: Request, session: Session = Depends(get_session),
           p: Principal = Depends(require(Perm.OFFER_EDIT))):
    offer = _get(session, p, offer_ref, lock=True)
    _require_scope_for_terms(session, p, session.get(Position, offer.position_pk).position_id, body.start_date)
    _guard(lambda: svc.revise(session, offer, body, body.reason, p.user.id))
    out = svc.offer_view(session, offer, include_money=p.can(Perm.COMPENSATION_VIEW))
    _audit(session, p, request, "new_version", offer_ref, after={"version": offer.current_version}, reason=body.reason)
    return out


@router.post("/{offer_ref}/submit", status_code=201)
def submit(offer_ref: str, request: Request, session: Session = Depends(get_session),
           p: Principal = Depends(require(Perm.OFFER_EDIT))):
    offer = _get(session, p, offer_ref, lock=True)
    try:
        req = wf.create_request(session, p, "offer", offer.offer_ref, None, None, correlation_id(request))
    except wf.ApprovalForbidden as exc:
        raise HTTPException(403, str(exc)) from None
    except (DomainError, NotFound) as exc:
        raise HTTPException(422, str(exc)) from None
    return {"offer_ref": offer_ref, "status": offer.status, "approval_request_id": str(req.id)}


@router.post("/{offer_ref}/issue")
def issue(offer_ref: str, request: Request, session: Session = Depends(get_session),
          p: Principal = Depends(require(Perm.OFFER_ISSUE))):
    offer = _get(session, p, offer_ref, lock=True)
    _guard(lambda: svc.issue(session, offer, p.user.id))
    _audit(session, p, request, "issue", offer_ref, after={"version": offer.current_version})
    return {"offer_ref": offer_ref, "status": offer.status, "version": offer.current_version}


@router.post("/{offer_ref}/withdraw")
def withdraw(offer_ref: str, request: Request, session: Session = Depends(get_session),
             p: Principal = Depends(require(Perm.OFFER_EDIT))):
    offer = _get(session, p, offer_ref, lock=True)
    if offer.status in ("accepted", "declined", "withdrawn"):
        raise HTTPException(422, f"Offer is already {offer.status}")
    if offer.status == "pending_approval":
        svc._void_pending_request(session, offer, p.user.id, "offer withdrawn")
    offer.status, offer.approved_version = "withdrawn", None
    rec.on_offer_withdrawn(session, offer)
    _audit(session, p, request, "withdraw", offer_ref)
    return {"offer_ref": offer_ref, "status": offer.status}


@router.post("/{offer_ref}/accept")
def accept(offer_ref: str, body: Acceptance, request: Request, session: Session = Depends(get_session),
           p: Principal = Depends(require(Perm.OFFER_ISSUE))):
    """Acceptance creates a PENDING starter; the employee record only exists once they commence."""
    offer = _get(session, p, offer_ref, lock=True)
    st = _guard(lambda: rec.accept_offer(session, offer, body.accepted_on, body.acceptance_ref, p.user.id))
    _audit(session, p, request, "accept", offer_ref, after={"starter_ref": st.starter_ref})
    return rec.starter_view(session, st)


@router.post("/{offer_ref}/decline")
def decline(offer_ref: str, body: Reason, request: Request, session: Session = Depends(get_session),
            p: Principal = Depends(require(Perm.OFFER_ISSUE))):
    offer = _get(session, p, offer_ref, lock=True)
    _guard(lambda: rec.decline_offer(session, offer, p.user.id, body.reason))
    _audit(session, p, request, "decline", offer_ref, reason=body.reason)
    return {"offer_ref": offer_ref, "status": offer.status}
