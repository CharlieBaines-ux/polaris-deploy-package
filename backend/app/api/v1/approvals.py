import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, correlation_id, get_current_principal, require
from app.core.audit import record_audit
from app.core.database import get_session
from app.core.permissions import Perm, approval_role
from app.models import (
    ApprovalDecision, ApprovalDelegation, ApprovalPolicy, ApprovalRequest, ApprovalStep, BusinessUnit, User,
)
from app.schemas.approval import Comment, Decide, DelegationInput, PolicyInput, RequestCreate
from app.services import approval_workflow_service as wf
from app.services.effective_dating_service import EffectiveDatingError
from app.services.employee_service import DomainError, NotFound
from app.services.fx_conversion_service import FxError

router = APIRouter(prefix="/approvals", tags=["approvals"])


def _guard(fn):
    try:
        return fn()
    except NotFound:
        raise HTTPException(404, "Not found") from None
    except wf.ApprovalForbidden as exc:
        raise HTTPException(403, str(exc)) from None
    except (DomainError, FxError, EffectiveDatingError) as exc:
        raise HTTPException(422, str(exc)) from None


# ---------- policies ----------
def _policy_out(session: Session, pol: ApprovalPolicy) -> dict:
    return {"request_type": pol.request_type, "version": pol.version, "is_active": pol.is_active,
            "distinct_approvers": pol.distinct_approvers, "sla_hours": pol.sla_hours,
            "steps": [{"seq": s.seq, "step_key": s.step_key, "name": s.name, "approver_role": s.approver_role,
                       "condition": s.condition} for s in wf.policy_steps(session, pol.id)]}


@router.get("/policies")
def list_policies(session: Session = Depends(get_session), _p: Principal = Depends(require(Perm.ORG_VIEW))):
    return [_policy_out(session, p) for p in session.scalars(
        select(ApprovalPolicy).where(ApprovalPolicy.is_active.is_(True)).order_by(ApprovalPolicy.request_type))]


@router.post("/policies/install-defaults")
def install_defaults(request: Request, session: Session = Depends(get_session),
                     p: Principal = Depends(require(Perm.APPROVAL_CONFIG))):
    done = wf.install_defaults(session, p.user.id)
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action="install_defaults",
                 object_type="approval_policy", object_id="defaults", after={"installed": done},
                 correlation_id=correlation_id(request))
    return {"installed": done}


@router.put("/policies/{request_type}")
def put_policy(request_type: str, body: PolicyInput, request: Request, session: Session = Depends(get_session),
               p: Principal = Depends(require(Perm.APPROVAL_CONFIG))):
    pol = _guard(lambda: wf.save_policy(session, request_type, [s.model_dump() for s in body.steps],
                                        body.distinct_approvers, body.sla_hours, p.user.id))
    out = _policy_out(session, pol)
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action="new_policy_version",
                 object_type="approval_policy", object_id=request_type, after=out, correlation_id=correlation_id(request))
    return out


# ---------- visibility ----------
def _participant(session: Session, p: Principal, req: ApprovalRequest) -> bool:
    if req.requester_id == p.user.id or (p.can(Perm.COMPENSATION_VIEW) and not p.is_scoped):
        return True
    steps = list(session.scalars(select(ApprovalStep).where(ApprovalStep.request_id == req.id)))
    if any((s.approver_role == approval_role(p.role.value) or wf.covers(p.role.value, s.approver_role))
           and wf._still_in_scope(p.role.value, p.scope_bu_ids, req.context) for s in steps):
        return True
    if any(wf.acting_capacity(session, p, s, req.context)[0] for s in steps):  # delegated authority
        return True
    decided = session.scalar(select(ApprovalDecision.id).where(
        ApprovalDecision.request_id == req.id,
        (ApprovalDecision.actor_id == p.user.id) | (ApprovalDecision.on_behalf_of_id == p.user.id)))
    # Having decided earlier is not a standing right: it lapses once the request is outside the user's scope.
    return decided is not None and wf._still_in_scope(p.role.value, p.scope_bu_ids, req.context)


def _sees_money(session: Session, p: Principal, req: ApprovalRequest) -> bool:
    """Pay/cost routing data: compensation roles, or someone who can act on the pending step right now,
    or who already decided it. Role-matching alone (any manager in scope) is not enough."""
    if p.can(Perm.COMPENSATION_VIEW):
        return True
    step = wf.pending_step(session, req)
    if step and req.requester_id != p.user.id and wf.acting_capacity(session, p, step, req.context)[0]:
        return True
    decided = session.scalar(select(ApprovalDecision.id).where(
        ApprovalDecision.request_id == req.id,
        (ApprovalDecision.actor_id == p.user.id) | (ApprovalDecision.on_behalf_of_id == p.user.id)))
    return decided is not None and wf._still_in_scope(p.role.value, p.scope_bu_ids, req.context)  # lapses with scope


def _may_read_comment(p: Principal, d: ApprovalDecision) -> bool:
    """Free text can contain pay ("raised to 88k"): only compensation viewers and the comment's author read it,
    matching how the audit log redacts free text."""
    return p.can(Perm.COMPENSATION_VIEW) or d.actor_id == p.user.id


def _out(session: Session, p: Principal, req: ApprovalRequest, detail: bool) -> dict:
    users: dict = {}

    def email(uid):
        if uid not in users:
            u = session.get(User, uid)
            users[uid] = u.email if u else None
        return users[uid]

    cur = wf.pending_step(session, req)
    bu_id = (req.context or {}).get("business_unit_id")  # every request type but budgets routes by business unit
    bu = session.get(BusinessUnit, uuid.UUID(bu_id)) if bu_id else None
    out = {"business_unit": bu.code if bu else None, "id": str(req.id), "request_type": req.request_type, "subject_id": req.subject_id, "title": req.title,
           "status": req.status, "requester": email(req.requester_id), "round": req.round,
           "created_at": req.created_at, "completed_at": req.completed_at,
           "current_step": {"name": cur.name, "role": cur.approver_role, "due_at": cur.due_at} if cur else None}
    if detail:
        steps = session.scalars(select(ApprovalStep).where(ApprovalStep.request_id == req.id)
                                .order_by(ApprovalStep.round, ApprovalStep.seq))
        decs = session.scalars(select(ApprovalDecision).where(ApprovalDecision.request_id == req.id)
                               .order_by(ApprovalDecision.created_at))
        out["steps"] = [{"round": s.round, "seq": s.seq, "name": s.name, "role": s.approver_role,
                         "status": s.status, "note": s.note, "due_at": s.due_at} for s in steps]
        out["decisions"] = [{"round": d.round, "decision": d.decision, "actor": email(d.actor_id),
                             "on_behalf_of": email(d.on_behalf_of_id) if d.on_behalf_of_id else None,
                             "comment": d.comment if _may_read_comment(p, d) else None,
                             "comment_hidden": bool(d.comment) and not _may_read_comment(p, d),
                             "at": d.created_at} for d in decs]
        if _sees_money(session, p, req):  # the routing snapshot can hold salary/cost
            out["context"], out["payload"] = req.context, req.payload
    return out


def _load(session: Session, p: Principal, request_id: str, lock: bool = False) -> ApprovalRequest:
    try:
        stmt = select(ApprovalRequest).where(ApprovalRequest.id == uuid.UUID(request_id))
        req = session.scalars(stmt.with_for_update() if lock else stmt).first()  # row lock serialises decisions
    except ValueError:
        req = None
    if req is None or not (_participant(session, p, req) or p.can(Perm.APPROVAL_CONFIG)):
        raise HTTPException(404, "Not found")
    return req


# ---------- requests ----------
@router.post("/requests", status_code=201)
def create_request(body: RequestCreate, request: Request, session: Session = Depends(get_session),
                   p: Principal = Depends(get_current_principal)):
    req = _guard(lambda: wf.create_request(session, p, body.request_type, body.subject_id, body.comment,
                                           body.payload, correlation_id(request)))
    return _out(session, p, req, True)


@router.get("/requests")
def list_requests(status: str | None = None, request_type: str | None = None,
                  limit: int = Query(100, ge=1, le=500), session: Session = Depends(get_session),
                  p: Principal = Depends(get_current_principal)):
    stmt = select(ApprovalRequest).order_by(ApprovalRequest.created_at.desc())
    if status:
        stmt = stmt.where(ApprovalRequest.status == status)
    if request_type:
        stmt = stmt.where(ApprovalRequest.request_type == request_type)
    out = []
    for r in session.scalars(stmt):  # filter first, then cap, so a scoped caller's list is not cut short by hidden rows
        if _participant(session, p, r):
            out.append(_out(session, p, r, False))
            if len(out) >= limit:
                break
    return out


@router.get("/inbox")
def inbox(session: Session = Depends(get_session), p: Principal = Depends(get_current_principal)):
    return [_out(session, p, r, False) | {"step": s.name} for r, s in wf.inbox(session, p)]


@router.get("/overdue")
def overdue(session: Session = Depends(get_session), _p: Principal = Depends(require(Perm.APPROVAL_CONFIG))):
    return [{"request_id": str(r.id), "title": r.title, "step": s.name, "role": s.approver_role, "due_at": s.due_at}
            for r, s in wf.overdue(session)]


@router.post("/reminders/run")
def run_reminders(request: Request, session: Session = Depends(get_session),
                  p: Principal = Depends(require(Perm.APPROVAL_CONFIG))):
    return {"reminded": wf.run_reminders(session, p, correlation_id(request))}


@router.get("/requests/{request_id}")
def get_request(request_id: str, session: Session = Depends(get_session), p: Principal = Depends(get_current_principal)):
    return _out(session, p, _load(session, p, request_id), True)


@router.post("/requests/{request_id}/decide")
def decide(request_id: str, body: Decide, request: Request, session: Session = Depends(get_session),
           p: Principal = Depends(get_current_principal)):  # authority (own or delegated) is checked by the engine
    req = _load(session, p, request_id, lock=True)
    _guard(lambda: wf.decide(session, p, req, body.decision, body.comment, correlation_id(request)))
    return _out(session, p, req, True)


@router.post("/requests/{request_id}/cancel")
def cancel(request_id: str, body: Comment, request: Request, session: Session = Depends(get_session),
           p: Principal = Depends(get_current_principal)):
    req = _load(session, p, request_id, lock=True)
    _guard(lambda: wf.cancel(session, p, req, body.comment, correlation_id(request)))
    return _out(session, p, req, True)


@router.post("/requests/{request_id}/resubmit")
def resubmit(request_id: str, body: Comment, request: Request, session: Session = Depends(get_session),
             p: Principal = Depends(get_current_principal)):
    req = _load(session, p, request_id, lock=True)
    _guard(lambda: wf.resubmit(session, p, req, body.comment, body.payload, correlation_id(request)))
    return _out(session, p, req, True)


# ---------- delegation ----------
@router.post("/delegations", status_code=201)
def add_delegation(body: DelegationInput, request: Request, session: Session = Depends(get_session),
                   p: Principal = Depends(require(Perm.APPROVAL_ACT))):
    d = _guard(lambda: wf.add_delegation(session, p.user, body.delegate_email, body.valid_from, body.valid_to, body.reason))
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action="delegate", object_type="approval_delegation",
                 object_id=str(d.id), after=body.model_dump(mode="json"), correlation_id=correlation_id(request))
    return {"id": str(d.id), "delegate": body.delegate_email, "valid_from": d.valid_from, "valid_to": d.valid_to}


@router.get("/delegations")
def my_delegations(session: Session = Depends(get_session), p: Principal = Depends(get_current_principal)):
    rows = session.scalars(select(ApprovalDelegation).where(
        (ApprovalDelegation.delegator_id == p.user.id) | (ApprovalDelegation.delegate_id == p.user.id),
        ApprovalDelegation.is_active.is_(True)))
    return [{"id": str(d.id), "delegator": session.get(User, d.delegator_id).email,
             "delegate": session.get(User, d.delegate_id).email, "valid_from": d.valid_from, "valid_to": d.valid_to}
            for d in rows]


@router.delete("/delegations/{delegation_id}")
def revoke_delegation(delegation_id: str, request: Request, session: Session = Depends(get_session),
                      p: Principal = Depends(get_current_principal)):
    try:
        d = session.get(ApprovalDelegation, uuid.UUID(delegation_id))
    except ValueError:
        d = None
    if d is None or d.delegator_id != p.user.id:
        raise HTTPException(404, "Not found")
    d.is_active = False
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action="revoke_delegation",
                 object_type="approval_delegation", object_id=delegation_id, correlation_id=correlation_id(request))
    return {"revoked": True}
