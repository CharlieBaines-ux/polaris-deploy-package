"""Configurable approval engine: versioned policies, conditional sequential steps, delegation,
reject / return-for-edit / cancel / resubmit, SLA reminders, full decision history.

Domain effects (what an approval *means*) live in ``approval_adapters``; the engine only routes.
"""
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import record_audit
from app.core.permissions import Perm, Role, approval_role, has_permission, is_scoped
from app.models import (
    ApprovalDecision, ApprovalDelegation, ApprovalPolicy, ApprovalPolicyStep, ApprovalRequest, ApprovalStep, User,
)
from app.models.approval import REQUEST_TYPES
from app.services.employee_service import DomainError, NotFound

# Raising a request needs edit rights over the thing being approved, not just a generic request right.
SUBJECT_PERM = {"headcount": Perm.POSITION_EDIT, "external_engagement": Perm.EXTERNAL_EDIT, "offer": Perm.OFFER_EDIT,
                "movement": Perm.EMPLOYEE_EDIT, "budget": Perm.BUDGET_EDIT,
                "position_status": Perm.POSITION_EDIT}
APPROVER_ROLES = ("manager", "slt", "hr", "finance", "exco")


class ApprovalForbidden(PermissionError):
    pass


# ---------------- condition language (data, never code) ----------------
_OPS = {"==", "!=", ">", ">=", "<", "<=", "in", "truthy"}


def validate_condition(cond: Any) -> None:
    if cond is None:
        return
    if not isinstance(cond, dict):
        raise DomainError("Condition must be an object")
    if "all" in cond or "any" in cond:
        key = "all" if "all" in cond else "any"
        if len(cond) != 1 or not isinstance(cond[key], list) or not cond[key]:
            raise DomainError("all/any need a non-empty list of conditions")
        for c in cond[key]:
            validate_condition(c)
        return
    if set(cond) - {"field", "op", "value"} or "field" not in cond or cond.get("op") not in _OPS:
        raise DomainError(f"Condition needs 'field' and an op in {sorted(_OPS)}")
    if cond["op"] == "in" and not isinstance(cond.get("value"), list):
        raise DomainError("'in' needs a list value")


def _num(v: Any) -> Decimal | None:
    if isinstance(v, bool) or v is None:
        return None
    try:
        return Decimal(str(v))
    except InvalidOperation:
        return None


def evaluate(cond: dict | None, ctx: dict[str, Any]) -> bool:
    if cond is None:
        return True
    if "all" in cond:
        return all(evaluate(c, ctx) for c in cond["all"])
    if "any" in cond:
        return any(evaluate(c, ctx) for c in cond["any"])
    left, op, right = ctx.get(cond["field"]), cond["op"], cond.get("value")
    if op == "truthy":
        return bool(left)
    if op == "in":
        return left in right
    ln, rn = _num(left), _num(right)
    a, b = (ln, rn) if ln is not None and rn is not None else (left, right)
    if a is None or b is None:
        return False
    try:
        return {"==": a == b, "!=": a != b, ">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b}[op]
    except TypeError:
        return False


# ---------------- policies ----------------
DEFAULT_POLICIES: dict[str, dict[str, Any]] = {
    # Thresholds and senior-role lists are business decisions (spec §24): the optional steps below are
    # wired to EMPTY lists, so they never fire until the business configures them.
    "headcount": {"steps": [
        ("slt", "SLT approval", "slt", None),
        ("hr", "HR review", "hr", None),
        ("finance", "Finance budget and cost review", "finance", None),
        ("final", "Final authorisation", "exco", {"field": "grade", "op": "in", "value": []}),
    ]},
    "external_engagement": {"steps": [
        ("slt", "SLT approval", "slt", None),
        ("hr", "HR / Procurement review", "hr", None),
        ("finance", "Finance review", "finance", None),
        ("final", "Final authorisation (value / risk)", "exco", {"field": "provider_risk", "op": "in", "value": []}),
    ]},
    # Changes to an existing employee's pay, grade, BU, seat or FTE, and freezing/closing/reopening a position, are
    # never direct edits. No thresholds: the only condition is the kind of change (Finance sees salary changes).
    "movement": {"steps": [
        ("slt", "SLT approval", "slt", None),
        ("hr", "HR review", "hr", None),
        ("finance", "Finance review of salary changes", "finance", {"field": "kind", "op": "==", "value": "compensation"}),
    ]},
    "position_status": {"steps": [
        ("slt", "SLT approval", "slt", None),
        ("hr", "HR review", "hr", None),
    ]},
    "offer": {"steps": [
        ("hiring_manager", "Hiring manager confirms candidate and package", "manager", None),
        ("hr", "HR validates grade, salary positioning and terms", "hr", None),
        ("finance", "Finance validates fully loaded cost and budget", "finance", None),
        ("finance_exception", "Additional Finance approval (above range / above approved cost)", "finance",
         {"any": [{"field": "salary_above_range", "op": "truthy"}, {"field": "over_total_cost", "op": "truthy"}]}),
        ("slt_exception", "Additional SLT approval (above approved salary)", "slt",
         {"field": "salary_above_range", "op": "truthy"}),
        ("finance_nonstandard", "Financial approval for bonus / sign-on / commission / equity", "finance",
         {"field": "non_standard_pay", "op": "truthy"}),
        ("slt", "SLT final business approval", "slt", None),
        ("exco", "ExCo approval (senior roles or exceptions)", "exco", {"field": "grade", "op": "in", "value": []}),
    ]},
}


def active_policy(session: Session, request_type: str) -> ApprovalPolicy:
    pol = session.scalars(select(ApprovalPolicy).where(
        ApprovalPolicy.request_type == request_type, ApprovalPolicy.is_active.is_(True))).first()
    if pol is None:
        raise DomainError(f"No active approval policy for '{request_type}'. An administrator must configure one.")
    return pol


def has_active_policy(session: Session, request_type: str) -> bool:
    return session.scalar(select(ApprovalPolicy.id).where(
        ApprovalPolicy.request_type == request_type, ApprovalPolicy.is_active.is_(True))) is not None


def policy_steps(session: Session, policy_id) -> list[ApprovalPolicyStep]:
    return list(session.scalars(select(ApprovalPolicyStep).where(ApprovalPolicyStep.policy_id == policy_id)
                                .order_by(ApprovalPolicyStep.seq)))


def save_policy(session: Session, request_type: str, steps: list[dict], distinct_approvers: bool, sla_hours: int,
                actor_id) -> ApprovalPolicy:
    if request_type not in REQUEST_TYPES:
        raise DomainError(f"Unknown request type: {request_type}")
    if not steps:
        raise DomainError("A policy needs at least one step")
    keys = [s["step_key"] for s in steps]
    if len(set(keys)) != len(keys):
        raise DomainError("Step keys must be unique")
    for s in steps:
        if s["approver_role"] not in APPROVER_ROLES:
            raise DomainError(f"approver_role must be one of {APPROVER_ROLES}")
        validate_condition(s.get("condition"))
    if all(s.get("condition") for s in steps):
        raise DomainError("A policy needs at least one unconditional step, or some requests would route to nobody")
    prev = session.scalars(select(ApprovalPolicy).where(ApprovalPolicy.request_type == request_type)
                           .order_by(ApprovalPolicy.version.desc())).first()
    if prev:
        prev.is_active = False
    pol = ApprovalPolicy(request_type=request_type, version=(prev.version + 1) if prev else 1, is_active=True,
                         distinct_approvers=distinct_approvers, sla_hours=sla_hours, created_by=actor_id)
    session.add(pol)
    session.flush()
    for i, s in enumerate(steps, start=1):
        session.add(ApprovalPolicyStep(policy_id=pol.id, seq=i, step_key=s["step_key"], name=s["name"],
                                       approver_role=s["approver_role"], condition=s.get("condition")))
    session.flush()
    return pol


def install_defaults(session: Session, actor_id) -> list[str]:
    done = []
    for rtype, d in DEFAULT_POLICIES.items():
        if session.scalar(select(ApprovalPolicy.id).where(ApprovalPolicy.request_type == rtype)):
            continue
        save_policy(session, rtype, [{"step_key": k, "name": n, "approver_role": r, "condition": c}
                                     for k, n, r, c in d["steps"]], True, 48, actor_id)
        done.append(rtype)
    return done


# ---------------- eligibility / delegation ----------------
def _scope_ok(role: str, scope, ctx: dict) -> bool:
    """Is the item inside the approver's scope? A division-scoped (SLT) approver needs the item's division; a request
    raised before division was recorded in its context cannot be matched, so it is refused rather than widened."""
    if not is_scoped(Role(role), scope):
        return True
    whole_bus = {str(i) for i in getattr(scope, "bu_ids", scope)}
    divisions = {str(i) for i in getattr(scope, "division_ids", ())}
    entities = {str(i) for i in getattr(scope, "entity_ids", ())}

    def inside(bu, div, entity) -> bool:
        return ((bu is not None and bu in whole_bus) or (div is not None and div in divisions)
                or (entity is not None and entity in entities))

    # A transfer must be inside the approver's scope at both ends (where the person is, and where they are going).
    if ctx.get("new_business_unit_id") is not None and not inside(
            ctx["new_business_unit_id"], ctx.get("new_division_id"), ctx.get("new_legal_entity_id")):
        return False
    return inside(ctx.get("business_unit_id"), ctx.get("division_id"), ctx.get("legal_entity_id"))


def _still_in_scope(role: str, scope_bu_ids, ctx: dict) -> bool:
    """For past approvers: lapse only when the request carries a business unit and it is now outside their scope.
    (A request with no organisation, such as a budget, stays visible to those who already acted on it.)"""
    return ctx.get("business_unit_id") is None or _scope_ok(role, scope_bu_ids, ctx)


def _user_scope(session: Session, user_id, role: str):
    from app.api.deps import load_scope  # local: deps imports models that import this module's neighbours
    return load_scope(session, user_id, Role(role))


# Senior roles that may stand in for a more junior step's role (ExCo is not scope-limited, so no scope check).
# Who may stand in for a step's role: ExCo and the HR Director cover SLT steps; managers do not use Polaris, so the
# hiring-manager step is covered by the division's SLT member or HR.
COVERS: dict[str, frozenset[str]] = {"slt": frozenset({"exco", "hr"}), "manager": frozenset({"slt", "hr"})}


def covers(role: str, step_role: str) -> bool:
    return approval_role(role) in COVERS.get(step_role, frozenset())


def acting_capacity(session: Session, principal, step: ApprovalStep, ctx: dict) -> tuple[bool, uuid.UUID | None]:
    """(allowed, delegator_id). Direct authority first, then active delegations."""
    if (approval_role(principal.role.value) == step.approver_role and has_permission(principal.role, Perm.APPROVAL_ACT)
            and _scope_ok(principal.role.value, principal.scope_bu_ids, ctx)):
        return True, None
    if (covers(principal.role.value, step.approver_role) and has_permission(principal.role, Perm.APPROVAL_ACT)
            and _scope_ok(principal.role.value, principal.scope_bu_ids, ctx)):
        return True, None
    today = date.today()
    for d in session.scalars(select(ApprovalDelegation).where(
            ApprovalDelegation.delegate_id == principal.user.id, ApprovalDelegation.is_active.is_(True),
            ApprovalDelegation.valid_from <= today, ApprovalDelegation.valid_to >= today)):
        if not has_permission(principal.role, Perm.APPROVAL_ACT):
            break  # a delegate must hold approval standing of their own; delegation extends role/scope only
        delegator = session.get(User, d.delegator_id)
        if not _scope_ok(principal.role.value, principal.scope_bu_ids, ctx):
            continue  # a delegate needs the item's business unit in their own scope
        if (delegator and delegator.is_active and approval_role(delegator.role) == step.approver_role
                and has_permission(Role(delegator.role), Perm.APPROVAL_ACT)
                and _scope_ok(delegator.role, _user_scope(session, delegator.id, delegator.role), ctx)):
            return True, delegator.id
    return False, None


def add_delegation(session: Session, delegator, delegate_email: str, valid_from: date, valid_to: date,
                   reason: str | None) -> ApprovalDelegation:
    delegate = session.scalars(select(User).where(User.email == delegate_email.lower(), User.is_active.is_(True))).first()
    if delegate is None:
        raise DomainError("Delegate not found")
    if delegate.id == delegator.id:
        raise DomainError("Cannot delegate to yourself")
    if valid_to < valid_from or (valid_to - valid_from).days > 90:
        raise DomainError("Delegation must be a valid range of at most 90 days")
    if not has_permission(Role(delegator.role), Perm.APPROVAL_ACT):
        raise DomainError("You hold no approval authority to delegate")
    if not has_permission(Role(delegate.role), Perm.APPROVAL_ACT):
        raise DomainError("The delegate must already hold approval standing (role with approval:act)")
    d = ApprovalDelegation(delegator_id=delegator.id, delegate_id=delegate.id, valid_from=valid_from,
                           valid_to=valid_to, reason=reason)
    session.add(d)
    session.flush()
    return d


# ---------------- lifecycle ----------------
def _now() -> datetime:
    return datetime.now(UTC)


def _current_step(session: Session, req: ApprovalRequest) -> ApprovalStep | None:
    return session.scalars(select(ApprovalStep).where(
        ApprovalStep.request_id == req.id, ApprovalStep.round == req.round, ApprovalStep.status == "pending")).first()


def _build_steps(session: Session, req: ApprovalRequest, policy: ApprovalPolicy) -> None:
    included = 0
    for ps in policy_steps(session, policy.id):
        on = evaluate(ps.condition, req.context)
        included += on
        session.add(ApprovalStep(request_id=req.id, round=req.round, seq=ps.seq, step_key=ps.step_key, name=ps.name,
                                 approver_role=ps.approver_role, status="waiting" if on else "skipped",
                                 note=None if on else "condition not met"))
    if not included:
        raise DomainError("The approval policy yields no approval steps for this request")
    session.flush()
    _activate_next(session, req, policy)


def _activate_next(session: Session, req: ApprovalRequest, policy: ApprovalPolicy) -> bool:
    nxt = session.scalars(select(ApprovalStep).where(
        ApprovalStep.request_id == req.id, ApprovalStep.round == req.round, ApprovalStep.status == "waiting")
        .order_by(ApprovalStep.seq)).first()
    if nxt is None:
        return False
    nxt.status, nxt.activated_at = "pending", _now()
    nxt.due_at = nxt.activated_at + timedelta(hours=policy.sla_hours)
    return True


def _log(session, req, step, actor, decision, comment, on_behalf, cid):
    session.add(ApprovalDecision(request_id=req.id, step_id=step.id if step else None, round=req.round,
                                 actor_id=actor.user.id, on_behalf_of_id=on_behalf, decision=decision, comment=comment))
    record_audit(session, actor_id=actor.user.id, actor_email=actor.user.email, action=f"approval_{decision}",
                 object_type="approval_request", object_id=str(req.id),
                 after={"type": req.request_type, "subject": req.subject_id, "status": req.status,
                        "step": step.step_key if step else None, "round": req.round,
                        "on_behalf_of": str(on_behalf) if on_behalf else None},
                 reason=comment, correlation_id=cid)


def create_request(session: Session, principal, request_type: str, subject_id: str, comment: str | None,
                   payload: dict | None, cid: str | None) -> ApprovalRequest:
    from app.services.approval_adapters import ADAPTERS

    if request_type not in ADAPTERS:
        raise DomainError(f"Unknown request type: {request_type}")
    if not has_permission(principal.role, Perm.APPROVAL_REQUEST) or not has_permission(
            principal.role, SUBJECT_PERM[request_type]):
        raise ApprovalForbidden("You may not raise this kind of approval request")
    ad = ADAPTERS[request_type]
    subject = ad.load(session, subject_id)
    ad.check_submittable(session, subject, payload)
    ctx = ad.context(session, subject, payload)
    if principal.is_scoped and not _scope_ok(principal.role.value, principal.scope_bu_ids, ctx):
        raise ApprovalForbidden("The item is outside your organisational scope")
    open_req = session.scalar(select(ApprovalRequest.id).where(
        ApprovalRequest.request_type == request_type, ApprovalRequest.subject_id == subject_id,
        ApprovalRequest.status == "pending"))
    if open_req:
        raise DomainError("An approval request for this item is already pending")
    policy = active_policy(session, request_type)
    req = ApprovalRequest(request_type=request_type, subject_id=subject_id, title=ad.title(subject),
                          status="pending", requester_id=principal.user.id, policy_id=policy.id, round=1,
                          context=ctx, payload=payload)
    session.add(req)
    session.flush()
    _build_steps(session, req, policy)
    ad.on_submitted(session, subject, req)
    _log(session, req, None, principal, "submit", comment, None, cid)
    return req


def decide(session: Session, principal, req: ApprovalRequest, decision: str, comment: str | None,
           cid: str | None) -> ApprovalRequest:
    from app.services.approval_adapters import ADAPTERS

    if req.status != "pending":
        raise DomainError(f"Request is '{req.status}', not pending")
    step = _current_step(session, req)
    if step is None:
        raise DomainError("Request has no pending step")
    ok, delegator = acting_capacity(session, principal, step, req.context)
    if not ok:
        raise ApprovalForbidden("You are not an eligible approver for the current step")
    actors = {i for i in (principal.user.id, delegator) if i}
    if req.requester_id in actors:
        raise DomainError("Segregation of duties: a requester cannot decide their own request")
    authors = getattr(ADAPTERS[req.request_type], "creator_ids", lambda *_: set())(
        session, ADAPTERS[req.request_type].load(session, req.subject_id))
    if authors & actors:
        raise DomainError("Segregation of duties: the person who drafted this cannot approve it")
    policy = session.get(ApprovalPolicy, req.policy_id)
    if decision in ("reject", "return") and not (comment and comment.strip()):
        raise DomainError(f"A comment is required to {decision}")
    if covers(principal.role.value, step.approver_role):  # make the standing-in visible in the history
        who = {"hr": "HR", "exco": "ExCo", "slt": "SLT"}.get(approval_role(principal.role.value), principal.role.value)
        comment = f"[{who} covering {'SLT' if step.approver_role == 'slt' else step.approver_role} step] {comment or ''}".strip()
    if decision == "approve" and policy.distinct_approvers:
        prior = session.scalars(select(ApprovalDecision).where(
            ApprovalDecision.request_id == req.id, ApprovalDecision.round == req.round,
            ApprovalDecision.decision == "approve"))
        used = {i for d in prior for i in (d.actor_id, d.on_behalf_of_id) if i}
        if used & actors:
            raise DomainError("The same person cannot approve more than one step of a request")
    ad = ADAPTERS[req.request_type]
    subject = ad.load(session, req.subject_id)
    if decision == "approve":
        step.status = "approved"
        if _activate_next(session, req, policy):
            _log(session, req, step, principal, "approve", comment, delegator, cid)
            return req
        req.status, req.completed_at = "approved", _now()
        _log(session, req, step, principal, "approve", comment, delegator, cid)
        ad.on_approved(session, subject, req, principal.user.id)
    elif decision == "reject":
        step.status, req.status, req.completed_at = "rejected", "rejected", _now()
        _supersede(session, req)
        _log(session, req, step, principal, "reject", comment, delegator, cid)
        ad.on_rejected(session, subject, req)
    elif decision == "return":
        step.status, req.status = "returned", "returned"
        _supersede(session, req)
        _log(session, req, step, principal, "return", comment, delegator, cid)
        ad.on_returned(session, subject, req)
    else:
        raise DomainError("decision must be approve, reject or return")
    return req


def void_pending(session: Session, request_type: str, subject_id: str, actor_id, reason: str) -> bool:
    """Cancel a pending request because the subject's content changed under it (approval can't cover new terms)."""
    from app.services.approval_adapters import ADAPTERS

    req = session.scalars(select(ApprovalRequest).where(
        ApprovalRequest.request_type == request_type, ApprovalRequest.subject_id == subject_id,
        ApprovalRequest.status == "pending")).first()
    if req is None:
        return False
    for s in session.scalars(select(ApprovalStep).where(ApprovalStep.request_id == req.id,
                                                        ApprovalStep.status.in_(("pending", "waiting")))):
        s.status = "superseded"
    req.status, req.completed_at = "cancelled", _now()
    session.add(ApprovalDecision(request_id=req.id, round=req.round, actor_id=actor_id, decision="cancel",
                                 comment=f"Voided: {reason}"))
    ad = ADAPTERS[request_type]
    ad.on_cancelled(session, ad.load(session, subject_id), req)
    return True


def _supersede(session: Session, req: ApprovalRequest) -> None:
    for s in session.scalars(select(ApprovalStep).where(ApprovalStep.request_id == req.id,
                                                        ApprovalStep.round == req.round, ApprovalStep.status == "waiting")):
        s.status, s.note = "superseded", "request ended before this step"


def cancel(session: Session, principal, req: ApprovalRequest, comment: str | None, cid: str | None) -> ApprovalRequest:
    from app.services.approval_adapters import ADAPTERS

    if req.status not in ("pending", "returned"):
        raise DomainError(f"Cannot cancel a request that is '{req.status}'")
    if req.requester_id != principal.user.id and not has_permission(principal.role, Perm.APPROVAL_CONFIG):
        raise ApprovalForbidden("Only the requester or an administrator can cancel")
    step = _current_step(session, req)
    if step:
        step.status = "superseded"
    _supersede(session, req)
    req.status, req.completed_at = "cancelled", _now()
    _log(session, req, step, principal, "cancel", comment, None, cid)
    ADAPTERS[req.request_type].on_cancelled(session, ADAPTERS[req.request_type].load(session, req.subject_id), req)
    return req


def resubmit(session: Session, principal, req: ApprovalRequest, comment: str | None, payload: dict | None,
             cid: str | None) -> ApprovalRequest:
    from app.services.approval_adapters import ADAPTERS

    if req.status != "returned":
        raise DomainError("Only a returned request can be resubmitted")
    if req.requester_id != principal.user.id:
        raise ApprovalForbidden("Only the requester can resubmit")
    ad = ADAPTERS[req.request_type]
    subject = ad.load(session, req.subject_id)
    new_payload = payload if payload is not None else req.payload
    ad.check_submittable(session, subject, new_payload, resubmission=True)
    policy = active_policy(session, req.request_type)  # a returned request picks up the current policy
    req.round += 1
    req.policy_id, req.payload, req.status = policy.id, new_payload, "pending"
    req.context = ad.context(session, subject, new_payload)  # re-routed on the edited content
    _build_steps(session, req, policy)
    ad.on_submitted(session, subject, req)
    _log(session, req, None, principal, "resubmit", comment, None, cid)
    return req


# ---------------- queries ----------------
def pending_step(session: Session, req: ApprovalRequest) -> ApprovalStep | None:
    return _current_step(session, req)


def inbox(session: Session, principal) -> list[tuple[ApprovalRequest, ApprovalStep]]:
    out = []
    for req in session.scalars(select(ApprovalRequest).where(ApprovalRequest.status == "pending")
                               .order_by(ApprovalRequest.created_at)):
        step = _current_step(session, req)
        if step and req.requester_id != principal.user.id and acting_capacity(session, principal, step, req.context)[0]:
            out.append((req, step))
    return out


def overdue(session: Session, now: datetime | None = None) -> list[tuple[ApprovalRequest, ApprovalStep]]:
    now = now or _now()
    rows = session.execute(select(ApprovalRequest, ApprovalStep).join(ApprovalStep, ApprovalStep.request_id == ApprovalRequest.id)
                           .where(ApprovalRequest.status == "pending", ApprovalStep.status == "pending")).all()
    return [(r, s) for r, s in rows if s.due_at and _aware(s.due_at) < now]


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def run_reminders(session: Session, actor, cid: str | None, now: datetime | None = None) -> list[dict]:
    """Mark overdue steps as reminded once per 24h; delivery (email/chat) plugs in here later."""
    now = now or _now()
    sent = []
    for req, step in overdue(session, now):
        if step.reminded_at and now - _aware(step.reminded_at) < timedelta(hours=24):
            continue
        step.reminded_at = now
        sent.append({"request_id": str(req.id), "title": req.title, "step": step.name, "role": step.approver_role})
        record_audit(session, actor_id=actor.user.id, actor_email=actor.user.email, action="approval_reminder",
                     object_type="approval_request", object_id=str(req.id), after={"step": step.step_key},
                     correlation_id=cid)
    return sent
