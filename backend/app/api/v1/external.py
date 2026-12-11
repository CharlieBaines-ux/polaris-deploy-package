from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, correlation_id, require
from app.core.audit import record_audit
from app.core.database import get_session
from app.core.permissions import Perm
from app.models import Contractor, ExternalProvider
from app.schemas.external import (
    AllocationSet, ContractorInput, EndInput, EngagementCreate, InvoiceInput, ProviderInput, TermsChange,
)
from app.services import external_service as svc
from app.services.effective_dating_service import EffectiveDatingError
from app.services.employee_service import DomainError, NotFound
from app.services.fx_conversion_service import FxError

router = APIRouter(prefix="/external", tags=["external workforce"])
GROUPS = "^(engagement_type|provider|business_unit|division|department|country|legal_entity|cost_centre)$"


def _guard(fn):
    try:
        return fn()
    except NotFound:
        raise HTTPException(404, "Not found") from None
    except (DomainError, FxError, EffectiveDatingError) as exc:
        raise HTTPException(422, str(exc)) from None


def _audit(session, p, request, action, otype, oid, after=None, before=None, reason=None):
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action=action, object_type=otype,
                 object_id=oid, before=before, after=after, reason=reason, correlation_id=correlation_id(request))


def _eng(session, p: Principal, engagement_id: str, as_at: date):
    eng = _guard(lambda: svc.get_engagement(session, engagement_id))
    if p.is_scoped and not svc.in_scope(session, eng, p.scope_bu_ids, as_at):
        raise HTTPException(404, "Not found")  # do not reveal out-of-scope engagements
    return eng


# ---------- providers ----------
@router.get("/providers")
def list_providers(session: Session = Depends(get_session), p: Principal = Depends(require(Perm.EXTERNAL_VIEW))):
    if p.is_scoped:  # providers are commercial master data; scoped users reach them via engagements only
        raise HTTPException(403, "Permission denied")
    return [svc.provider_view(session, x, p.can(Perm.COMPENSATION_VIEW))
            for x in session.scalars(select(ExternalProvider).order_by(ExternalProvider.provider_id))]


@router.post("/providers", status_code=201)
def create_provider(body: ProviderInput, request: Request, session: Session = Depends(get_session),
                    p: Principal = Depends(require(Perm.EXTERNAL_EDIT))):
    prov = _guard(lambda: svc.create_provider(session, body))
    out = svc.provider_view(session, prov, True)
    _audit(session, p, request, "create", "external_provider", prov.provider_id, after=out)
    return out


@router.put("/providers/{provider_id}")
def update_provider(provider_id: str, body: ProviderInput, request: Request,
                    session: Session = Depends(get_session), p: Principal = Depends(require(Perm.EXTERNAL_EDIT))):
    if body.provider_id != provider_id:
        raise HTTPException(422, "provider_id cannot be changed")
    prov = _guard(lambda: svc._get(session, ExternalProvider, ExternalProvider.provider_id, provider_id, provider_id))
    before = svc.provider_view(session, prov, True)

    def apply():
        for k, v in svc._provider_values(session, body).items():
            setattr(prov, k, v)
    _guard(apply)
    after = svc.provider_view(session, prov, True)
    _audit(session, p, request, "update", "external_provider", provider_id, after=after, before=before)
    return after


# ---------- contractors ----------
@router.get("/contractors")
def list_contractors(session: Session = Depends(get_session), p: Principal = Depends(require(Perm.EXTERNAL_VIEW))):
    if p.is_scoped:
        raise HTTPException(403, "Permission denied")
    return [{"contractor_id": c.contractor_id, "name": c.name, "worker_type": c.worker_type, "is_active": c.is_active}
            for c in session.scalars(select(Contractor).order_by(Contractor.contractor_id))]


@router.post("/contractors", status_code=201)
def create_contractor(body: ContractorInput, request: Request, session: Session = Depends(get_session),
                      p: Principal = Depends(require(Perm.EXTERNAL_EDIT))):
    c = _guard(lambda: svc.create_contractor(session, body))
    _audit(session, p, request, "create", "contractor", c.contractor_id,
           after={"contractor_id": c.contractor_id, "worker_type": c.worker_type})
    return {"contractor_id": c.contractor_id, "name": c.name, "worker_type": c.worker_type}


# ---------- engagements ----------
@router.get("/engagements")
def list_engagements(as_at: date | None = None, status: str | None = None, session: Session = Depends(get_session),
                     p: Principal = Depends(require(Perm.EXTERNAL_VIEW))):
    return svc.list_engagements(session, as_at or date.today(), status=status, scoped=p.is_scoped,
                                scope_bu_ids=p.scope_bu_ids, include_money=p.can(Perm.COMPENSATION_VIEW))


@router.post("/engagements", status_code=201)
def create_engagement(body: EngagementCreate, request: Request, session: Session = Depends(get_session),
                      p: Principal = Depends(require(Perm.EXTERNAL_EDIT))):
    eng = _guard(lambda: svc.create_engagement(session, body, p.user.id))
    out = svc.engagement_view(session, eng, body.start_date, True)
    _audit(session, p, request, "create", "external_engagement", eng.engagement_id, after=out)
    return out


@router.get("/engagements/{engagement_id}")
def get_engagement(engagement_id: str, as_at: date | None = None, session: Session = Depends(get_session),
                   p: Principal = Depends(require(Perm.EXTERNAL_VIEW))):
    when = as_at or date.today()
    return svc.engagement_view(session, _eng(session, p, engagement_id, when), when, p.can(Perm.COMPENSATION_VIEW),
                               p.scope_bu_ids if p.is_scoped else None)


@router.put("/engagements/{engagement_id}/allocations")
def set_allocations(engagement_id: str, body: AllocationSet, request: Request,
                    session: Session = Depends(get_session), p: Principal = Depends(require(Perm.EXTERNAL_EDIT))):
    eng = _eng(session, p, engagement_id, date.today())
    _guard(lambda: svc.set_allocations(session, eng, body))
    out = svc.engagement_view(session, eng, max(body.effective_from, eng.start_date), True)
    _audit(session, p, request, "allocate", "external_engagement", engagement_id, after=body.model_dump(mode="json"))
    return out


@router.post("/engagements/{engagement_id}/terms", status_code=201)
def change_terms(engagement_id: str, body: TermsChange, request: Request, session: Session = Depends(get_session),
                 p: Principal = Depends(require(Perm.EXTERNAL_EDIT))):
    eng = _eng(session, p, engagement_id, date.today())
    before = svc.engagement_view(session, eng, body.effective_from, True)
    _guard(lambda: svc.change_terms(session, eng, body.effective_from, body.terms, body.reason, p.user.id))
    after = svc.engagement_view(session, eng, body.effective_from, True)
    _audit(session, p, request, "terms_change", "external_engagement", engagement_id, after=after, before=before,
           reason=body.reason)
    return after


def _request_approval(engagement_id: str, request: Request, session: Session, p: Principal):
    from app.services import approval_workflow_service as wf

    try:
        req = wf.create_request(session, p, "external_engagement", engagement_id, None, None, correlation_id(request))
    except wf.ApprovalForbidden as exc:
        raise HTTPException(403, str(exc)) from None
    except (DomainError, NotFound) as exc:
        raise HTTPException(422, str(exc)) from None
    return {"engagement_id": engagement_id, "approval_request_id": str(req.id), "status": svc.get_engagement(session, engagement_id).status}


# Approval is the workflow engine's job (policy-routed, segregated, audited): there is no direct approve route.
@router.post("/engagements/{engagement_id}/submit", status_code=201)
def submit_for_approval(engagement_id: str, request: Request, session: Session = Depends(get_session),
                        p: Principal = Depends(require(Perm.EXTERNAL_EDIT))):
    return _request_approval(engagement_id, request, session, p)


@router.post("/engagements/{engagement_id}/reapprove", status_code=201)
def request_reapproval(engagement_id: str, request: Request, session: Session = Depends(get_session),
                       p: Principal = Depends(require(Perm.EXTERNAL_EDIT))):
    return _request_approval(engagement_id, request, session, p)


@router.post("/engagements/{engagement_id}/activate")
def activate(engagement_id: str, request: Request, session: Session = Depends(get_session),
             p: Principal = Depends(require(Perm.EXTERNAL_EDIT))):
    eng = _eng(session, p, engagement_id, date.today())
    _guard(lambda: svc.activate(session, eng, date.today()))
    _audit(session, p, request, "activate", "external_engagement", engagement_id, after={"status": eng.status})
    return {"engagement_id": engagement_id, "status": eng.status}


@router.post("/engagements/{engagement_id}/end")
def end_engagement(engagement_id: str, body: EndInput, request: Request, session: Session = Depends(get_session),
                   p: Principal = Depends(require(Perm.EXTERNAL_EDIT))):
    eng = _eng(session, p, engagement_id, date.today())
    _guard(lambda: svc.end(session, eng, body.outcome))
    _audit(session, p, request, body.outcome, "external_engagement", engagement_id,
           after={"status": eng.status}, reason=body.reason)
    return {"engagement_id": engagement_id, "status": eng.status}


@router.post("/engagements/{engagement_id}/invoices", status_code=201)
def add_invoice(engagement_id: str, body: InvoiceInput, request: Request, session: Session = Depends(get_session),
                p: Principal = Depends(require(Perm.EXTERNAL_EDIT))):
    eng = _eng(session, p, engagement_id, date.today())
    inv = _guard(lambda: svc.add_invoice(session, eng, body))
    _audit(session, p, request, "invoice", "external_engagement", engagement_id, after=body.model_dump(mode="json"))
    return {"engagement_id": engagement_id, "invoice_ref": inv.invoice_ref, "period": inv.period}


# ---------- reporting ----------
@router.get("/summary")
def summary(as_at: date | None = None, group_by: str = Query("engagement_type", pattern=GROUPS),
            currency: str = Query("USD", pattern="^[A-Z]{3}$"), report_type: str = "external_cost",
            session: Session = Depends(get_session), p: Principal = Depends(require(Perm.COMPENSATION_VIEW))):
    if p.is_scoped:  # the summary is not filtered by business unit, like /costs/summary for scoped users
        raise HTTPException(403, "This view covers the whole company and is not available with a business-unit scope")
    return _guard(lambda: svc.summary(session, as_at or date.today(), group_by, currency, report_type))


@router.get("/alerts")
def alerts(as_at: date | None = None, session: Session = Depends(get_session),
           p: Principal = Depends(require(Perm.EXTERNAL_VIEW))):
    return svc.alerts(session, as_at or date.today(), p.is_scoped, p.scope_bu_ids)
