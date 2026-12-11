from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import Principal, correlation_id, require
from app.core.audit import record_audit
from app.core.database import get_session
from app.core.permissions import Perm
from app.models.cost import FxPolicy, FxRate
from app.schemas.cost import FxPolicyInput, FxRateInput

router = APIRouter(prefix="/fx", tags=["fx"])


def _out(r: FxRate) -> dict:
    return {"base_currency": r.base_currency, "quote_currency": r.quote_currency,
            "rate_date": r.rate_date, "rate_type": r.rate_type, "rate": str(r.rate), "source": r.source}


@router.get("/rates")
def list_rates(base: str | None = Query(None, max_length=3), quote: str | None = Query(None, max_length=3),
               rate_type: str | None = None, limit: int = Query(200, ge=1, le=1000),
               session: Session = Depends(get_session), _p: Principal = Depends(require(Perm.ORG_VIEW))):
    stmt = select(FxRate).order_by(FxRate.rate_date.desc()).limit(limit)
    for col, v in ((FxRate.base_currency, base), (FxRate.quote_currency, quote), (FxRate.rate_type, rate_type)):
        if v:
            stmt = stmt.where(col == v)
    return [_out(r) for r in session.scalars(stmt)]


@router.post("/rates", status_code=201)
def add_rate(body: FxRateInput, request: Request, session: Session = Depends(get_session),
             p: Principal = Depends(require(Perm.FX_EDIT))):
    row = FxRate(**body.model_dump(), uploaded_by=p.user.id)
    session.add(row)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "A rate for that pair, date and type already exists; rates are immutable") from None
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action="create", object_type="fx_rate",
                 object_id=f"{body.base_currency}/{body.quote_currency}@{body.rate_date}:{body.rate_type}",
                 after=_out(row), correlation_id=correlation_id(request))
    return _out(row)


@router.get("/policies")
def list_policies(session: Session = Depends(get_session), _p: Principal = Depends(require(Perm.ORG_VIEW))):
    return [{"report_type": x.report_type, "rate_type": x.rate_type, "max_age_days": x.max_age_days}
            for x in session.scalars(select(FxPolicy).order_by(FxPolicy.report_type))]


@router.put("/policies/{report_type}")
def set_policy(report_type: str, body: FxPolicyInput, request: Request, session: Session = Depends(get_session),
               p: Principal = Depends(require(Perm.FX_EDIT))):
    if not report_type.replace("_", "").isalnum() or len(report_type) > 40:
        raise HTTPException(422, "Invalid report type")
    pol = session.scalars(select(FxPolicy).where(FxPolicy.report_type == report_type)).first()
    before = {"rate_type": pol.rate_type, "max_age_days": pol.max_age_days} if pol else None
    if pol is None:
        pol = FxPolicy(report_type=report_type, rate_type=body.rate_type, max_age_days=body.max_age_days)
        session.add(pol)
    else:
        pol.rate_type, pol.max_age_days = body.rate_type, body.max_age_days
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action="set_policy", object_type="fx_policy",
                 object_id=report_type, before=before, after=body.model_dump(), correlation_id=correlation_id(request))
    return {"report_type": report_type, **body.model_dump()}
