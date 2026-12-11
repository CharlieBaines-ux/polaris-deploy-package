"""Organisation design API (spec 16.3).

Live structure: any role that can see employees, limited to its business units like the other reports; cost only
with COMPENSATION_VIEW. Proposals cover the whole company, so business-unit-scoped users cannot use them; they hold
structural changes only and are compared with live in memory, never written to live records."""
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import Principal, company_wide_only, not_entity_scoped, correlation_id, require
from app.api.v1.costs import _check_currency
from app.core.audit import record_audit
from app.core.database import get_session
from app.core.permissions import Perm
from app.models import OrgDesign, OrgDesignChange
from app.schemas.org_design import ChangeIn, ProposalCreate
from app.services import org_design_changes as changes_svc
from app.services import org_design_service as svc

router = APIRouter(prefix="/org-design", tags=["organisation design"], dependencies=[Depends(not_entity_scoped)])
MAX_CHANGES = 200


def _snapshot(session: Session, p: Principal, as_at: date, currency: str | None, *,
              company_wide: bool) -> svc.Snapshot:
    """``currency`` None: structure only, no cost pass (validating a change needs no pay)."""
    ccy = _check_currency(session, currency) if currency and p.can(Perm.COMPENSATION_VIEW) else None
    scoped = False if company_wide else p.is_scoped
    return svc.load(session, as_at, scoped=scoped, scope_bu_ids=p.scope_bu_ids,
                    see_positions=p.can(Perm.POSITION_VIEW), see_recruitment=p.can(Perm.RECRUITMENT_VIEW),
                    cost_currency=ccy)


@router.get("/structure")
def live_structure(as_at: date | None = None, currency: str = "USD", session: Session = Depends(get_session),
                   p: Principal = Depends(require(Perm.EMPLOYEE_VIEW))):
    when = as_at or date.today()
    out = svc.structure(_snapshot(session, p, when, currency, company_wide=False), when)
    # Proposals are company-wide: tell the page whether this caller may open them (scoped users may not).
    return {**out, "proposals_available": p.can(Perm.ORG_DESIGN_VIEW) and not p.is_scoped}


@router.get("/structure/{level}/{code}/reporting-lines")
def reporting_lines(level: str, code: str, as_at: date | None = None, session: Session = Depends(get_session),
                    p: Principal = Depends(require(Perm.EMPLOYEE_VIEW))):
    if level not in svc.LEVELS:
        raise HTTPException(422, f"level must be one of {', '.join(svc.LEVELS)}")
    when = as_at or date.today()
    snap = svc.load(session, when, scoped=p.is_scoped, scope_bu_ids=p.scope_bu_ids, see_positions=False,
                    see_recruitment=False, cost_currency=None)
    if (level, code) not in snap.units:
        raise HTTPException(404, "Not found")  # unknown and out-of-scope look the same
    return svc.reporting_lines(snap, level, code)


# ---------------- proposals ----------------
proposals = APIRouter(prefix="/org-design/proposals", tags=["organisation design"],
                      dependencies=[Depends(company_wide_only)])


def _audit(session: Session, p: Principal, request: Request, action: str, d: OrgDesign, after: dict) -> None:
    # Restructuring plans can be sensitive and admin reads the audit log: record what happened, not the plan.
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action=action, object_type="org_design",
                 object_id=d.ref, after=after, correlation_id=correlation_id(request), source="api")


def _get(session: Session, ref: str) -> OrgDesign:
    d = session.scalar(select(OrgDesign).where(OrgDesign.ref == ref))
    if d is None:
        raise HTTPException(404, "Proposal not found")
    return d


def _draft(session: Session, ref: str) -> OrgDesign:
    d = _get(session, ref)
    d = session.scalar(select(OrgDesign).where(OrgDesign.id == d.id).with_for_update()) or d
    if d.status != "draft":
        raise HTTPException(409, "This proposal is final and can no longer change")
    return d


def _changes(session: Session, d: OrgDesign) -> list[OrgDesignChange]:
    return list(session.scalars(select(OrgDesignChange).where(OrgDesignChange.design_pk == d.id)
                                .order_by(OrgDesignChange.seq)))


def _summary(d: OrgDesign) -> dict:
    return {"ref": d.ref, "name": d.name, "description": d.description, "status": d.status,
            "created_at": d.created_at.isoformat(),
            "finalised_at": d.finalised_at.isoformat() if d.finalised_at else None}


def _flush(session: Session) -> None:
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "Someone else changed this at the same moment; please try again") from None


def _applied(session: Session, p: Principal, d: OrgDesign, as_at: date, currency: str | None):
    live = _snapshot(session, p, as_at, currency, company_wide=True)
    plan = [(c.seq, c.change_type, c.params) for c in _changes(session, d)]
    proposed, skipped = changes_svc.apply_all(live, plan)
    return live, proposed, skipped


@proposals.get("")
def list_proposals(session: Session = Depends(get_session), _p: Principal = Depends(require(Perm.ORG_DESIGN_VIEW))):
    return [_summary(d) for d in session.scalars(select(OrgDesign).order_by(OrgDesign.created_at.desc()).limit(500))]


@proposals.post("", status_code=201)
def create(body: ProposalCreate, request: Request, session: Session = Depends(get_session),
           p: Principal = Depends(require(Perm.ORG_DESIGN_EDIT))):
    n = (session.scalar(select(func.count()).select_from(OrgDesign)) or 0) + 1
    d = OrgDesign(ref=f"ORG-{n:05d}", name=body.name, description=body.description, status="draft",
                  created_by=p.user.id)
    session.add(d)
    _flush(session)
    _audit(session, p, request, "create", d, {"status": "draft"})
    return _summary(d)


@proposals.get("/{ref}")
def detail(ref: str, session: Session = Depends(get_session), p: Principal = Depends(require(Perm.ORG_DESIGN_VIEW))):
    d = _get(session, ref)
    return {**_summary(d), "can_edit": p.can(Perm.ORG_DESIGN_EDIT) and d.status == "draft",
            "changes": [{"seq": c.seq, "change_type": c.change_type, "params": c.params} for c in _changes(session, d)]}


@proposals.post("/{ref}/changes", status_code=201)
def add_change(ref: str, body: ChangeIn, request: Request, as_at: date | None = None,
               session: Session = Depends(get_session), p: Principal = Depends(require(Perm.ORG_DESIGN_EDIT))):
    d = _draft(session, ref)
    existing = _changes(session, d)
    if len(existing) >= MAX_CHANGES:
        raise HTTPException(422, f"A proposal holds at most {MAX_CHANGES} changes")
    params = body.model_dump(exclude={"change_type"}, exclude_none=True)
    live = _snapshot(session, p, as_at or date.today(), None, company_wide=True)
    proposed, _ = changes_svc.apply_all(live, [(c.seq, c.change_type, c.params) for c in existing])
    try:
        changes_svc.apply(proposed, body.change_type, params)  # must fit on top of the plan so far
    except changes_svc.ChangeError as exc:
        raise HTTPException(422, str(exc)) from None
    seq = max((c.seq for c in existing), default=0) + 1
    session.add(OrgDesignChange(design_pk=d.id, seq=seq, change_type=body.change_type, params=params,
                                created_by=p.user.id))
    _flush(session)
    _audit(session, p, request, "add_change", d, {"seq": seq, "change_type": body.change_type})
    return {"seq": seq, "change_type": body.change_type, "params": params}


@proposals.delete("/{ref}/changes/{seq}", status_code=204)
def delete_change(ref: str, seq: int, request: Request, session: Session = Depends(get_session),
                  p: Principal = Depends(require(Perm.ORG_DESIGN_EDIT))):
    d = _draft(session, ref)
    c = session.scalar(select(OrgDesignChange).where(OrgDesignChange.design_pk == d.id, OrgDesignChange.seq == seq))
    if c is None:
        raise HTTPException(404, "Change not found")
    session.delete(c)
    _flush(session)
    _audit(session, p, request, "delete_change", d, {"seq": seq})
    return Response(status_code=204)


@proposals.post("/{ref}/finalise")
def finalise(ref: str, request: Request, session: Session = Depends(get_session),
             p: Principal = Depends(require(Perm.ORG_DESIGN_EDIT))):
    d = _draft(session, ref)
    _, _, skipped = _applied(session, p, d, date.today(), None)
    if skipped:  # a final plan must describe a structure that can exist today
        raise HTTPException(409, f"Change {skipped[0]['seq']} no longer fits the live structure "
                                 f"({skipped[0]['reason']}); fix or delete it before finalising")
    d.status, d.finalised_at = "final", datetime.now(UTC)
    _flush(session)
    _audit(session, p, request, "finalise", d, {"status": "final"})
    return _summary(d)


@proposals.get("/{ref}/structure")
def proposed_structure(ref: str, as_at: date | None = None, currency: str = "USD",
                       session: Session = Depends(get_session), p: Principal = Depends(require(Perm.ORG_DESIGN_VIEW))):
    when = as_at or date.today()
    _, proposed, skipped = _applied(session, p, _get(session, ref), when, currency)
    return {**svc.structure(proposed, when), "ref": ref, "skipped_changes": skipped}


@proposals.get("/{ref}/compare")
def compare(ref: str, as_at: date | None = None, currency: str = "USD", session: Session = Depends(get_session),
            p: Principal = Depends(require(Perm.ORG_DESIGN_VIEW))):
    when = as_at or date.today()
    live, proposed, skipped = _applied(session, p, _get(session, ref), when, currency)
    out = changes_svc.compare(svc.tree(live), svc.tree(proposed), svc.flatten)
    return {"ref": ref, "as_at": when.isoformat(), **out, "skipped_changes": skipped,
            "cost_available": bool(live.cost["available"]), "cost_unavailable_reason": live.cost.get("reason"),
            "currency": live.cost.get("currency"), "notes": list(live.notes)}
