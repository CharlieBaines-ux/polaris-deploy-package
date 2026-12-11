from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, company_wide_for_writes, correlation_id, require
from app.api.v1.costs import _check_currency
from app.core.audit import record_audit
from app.core.database import get_session
from app.core.permissions import Perm
from app.models import ActualCost, Budget, FinancialYear
from app.schemas.finance import ActualsIn, BudgetCreate, ForecastCreate, LineSet, YearCreate
from app.services import approval_workflow_service as wf
from app.services import finance_service as svc
from app.services import forecast_service as fsvc
from app.services.effective_dating_service import EffectiveDatingError
from app.services.employee_service import DomainError, NotFound
from app.services.fx_conversion_service import FxError

router = APIRouter(prefix="/finance", tags=["finance"], dependencies=[Depends(company_wide_for_writes)])


def _guard(fn):
    try:
        return fn()
    except NotFound:
        raise HTTPException(404, "Not found") from None
    except (DomainError, FxError, EffectiveDatingError) as exc:
        raise HTTPException(422, str(exc)) from None


def _audit(session, p, request, otype, action, oid, after=None):
    # Counts and references only: amounts stay out of the audit log (admin can read it).
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action=action, object_type=otype,
                 object_id=oid, after=after, correlation_id=correlation_id(request))


def _scope(p: Principal):
    """Business units a scoped user may see; None means the whole company."""
    return p.scope_bu_ids if p.is_scoped else None


# ---- years ----
@router.get("/years")
def list_years(session: Session = Depends(get_session), _p: Principal = Depends(require(Perm.BUDGET_VIEW))):
    return [svc.year_view(y) for y in session.scalars(select(FinancialYear).order_by(FinancialYear.start_date))]


@router.post("/years", status_code=201)
def create_year(body: YearCreate, request: Request, session: Session = Depends(get_session),
                p: Principal = Depends(require(Perm.BUDGET_EDIT))):
    y = _guard(lambda: svc.create_year(session, body.label, body.start_date, p.user.id))
    _audit(session, p, request, "financial_year", "create", y.label, {"start_date": y.start_date.isoformat()})
    return svc.year_view(y)


# ---- budgets ----
@router.get("/budgets")
def list_budgets(year: str | None = None, session: Session = Depends(get_session),
                 p: Principal = Depends(require(Perm.BUDGET_VIEW))):
    q = select(Budget).order_by(Budget.budget_ref)
    if year:
        q = q.where(Budget.year_pk == _guard(lambda: svc.get_year(session, year)).id)
    return [svc.budget_view(session, b, scope=_scope(p)) for b in session.scalars(q)]


@router.post("/budgets", status_code=201)
def create_budget(body: BudgetCreate, request: Request, session: Session = Depends(get_session),
                  p: Principal = Depends(require(Perm.BUDGET_EDIT))):
    y = _guard(lambda: svc.get_year(session, body.year_label))
    b = _guard(lambda: svc.create_budget(session, y, p.user.id))
    _audit(session, p, request, "budget", "create", b.budget_ref)
    return svc.budget_view(session, b)


@router.get("/budgets/{ref}")
def get_budget(ref: str, session: Session = Depends(get_session), p: Principal = Depends(require(Perm.BUDGET_VIEW))):
    return svc.budget_view(session, _guard(lambda: svc.get_budget(session, ref)), with_lines=True, scope=_scope(p))


@router.put("/budgets/{ref}/lines")
def put_lines(ref: str, body: LineSet, request: Request, session: Session = Depends(get_session),
              p: Principal = Depends(require(Perm.BUDGET_EDIT))):
    b = _guard(lambda: svc.get_budget(session, ref))
    n = _guard(lambda: svc.set_lines(session, b, body.lines, p.user.id))
    _audit(session, p, request, "budget", "set_lines", ref, {"lines": n})
    return svc.budget_view(session, b)


@router.post("/budgets/{ref}/submit", status_code=201)
def submit_budget(ref: str, request: Request, session: Session = Depends(get_session),
                  p: Principal = Depends(require(Perm.BUDGET_EDIT))):
    b = _guard(lambda: svc.get_budget(session, ref))
    try:
        req = wf.create_request(session, p, "budget", b.budget_ref, None, None, correlation_id(request))
    except wf.ApprovalForbidden as exc:
        raise HTTPException(403, str(exc)) from None
    except (DomainError, NotFound) as exc:
        raise HTTPException(422, str(exc)) from None
    return {"budget_ref": ref, "status": b.status, "approval_request_id": str(req.id)}


@router.post("/budgets/{ref}/cancel")
def cancel_budget(ref: str, request: Request, session: Session = Depends(get_session),
                  p: Principal = Depends(require(Perm.BUDGET_EDIT))):
    b = _guard(lambda: svc.get_budget(session, ref))
    if b.status != "draft":
        raise HTTPException(422, f"Budget is {b.status}")
    b.status = "cancelled"
    _audit(session, p, request, "budget", "cancel", ref)
    return svc.budget_view(session, b)


# ---- actuals ----
@router.post("/actuals", status_code=201)
def post_actuals(body: ActualsIn, request: Request, session: Session = Depends(get_session),
                 p: Principal = Depends(require(Perm.BUDGET_EDIT))):
    n = _guard(lambda: svc.add_actuals(session, body.rows, body.source, p.user.id))
    _audit(session, p, request, "actuals", "add", "batch",
           {"rows": n, "source": body.source, "periods": sorted({r.period for r in body.rows}),
            "categories": sorted({r.category for r in body.rows})})
    return {"rows": n}


@router.get("/actuals")
def list_actuals(period: str | None = Query(None, pattern=r"^\d{4}-\d{2}$"), limit: int = Query(500, ge=1, le=2000),
                 session: Session = Depends(get_session), p: Principal = Depends(require(Perm.BUDGET_VIEW))):
    q = select(ActualCost).where(svc._in(ActualCost, _scope(p))).order_by(
        ActualCost.period, ActualCost.category).limit(limit)
    if period:
        q = q.where(ActualCost.period == period)
    lk = svc._Lookup(session)
    return [svc._line_out(session, r, lk) for r in session.scalars(q)]


# ---- variance ----
@router.get("/variance")
def variance(year: str, group_by: str = Query("business_unit", pattern="^(" + "|".join(svc.GROUP_BYS) + ")$"),
             currency: str = "USD", as_at: date | None = None,
             business_unit: list[str] = Query([], max_length=50), division: list[str] = Query([], max_length=50),
             department: list[str] = Query([], max_length=50), legal_entity: list[str] = Query([], max_length=50),
             country: list[str] = Query([], max_length=50), cost_centre: list[str] = Query([], max_length=50),
             category: list[str] = Query([], max_length=10), session: Session = Depends(get_session),
             p: Principal = Depends(require(Perm.BUDGET_VIEW))):
    """Budget vs actual (and forecast where it carries the dimension). Each filter takes several codes (repeat the
    parameter); values within a filter are OR-ed, different filters are AND-ed."""
    y = _guard(lambda: svc.get_year(session, year))
    ccy = _check_currency(session, currency)
    filters = {"business_unit": business_unit, "division": division, "department": department,
               "legal_entity": legal_entity, "country": country, "cost_centre": cost_centre, "category": category}
    return _guard(lambda: svc.variance(session, y, group_by, ccy, as_at or date.today(), scope=_scope(p), filters=filters))


# ---- forecasts ----
@router.get("/forecasts")
def list_forecasts(session: Session = Depends(get_session), p: Principal = Depends(require(Perm.BUDGET_VIEW))):
    from app.models import ForecastVersion

    return [fsvc.view(session, f, detail=False, scope=_scope(p)) for f in session.scalars(
        select(ForecastVersion).order_by(ForecastVersion.forecast_ref.desc()))]


@router.post("/forecasts", status_code=201)
def create_forecast(body: ForecastCreate, request: Request, session: Session = Depends(get_session),
                    p: Principal = Depends(require(Perm.BUDGET_EDIT))):
    ccy = _check_currency(session, body.currency)
    fc = _guard(lambda: fsvc.generate(session, body.start, body.horizon_months, ccy, body.assumptions, p.user.id))
    _audit(session, p, request, "forecast", "generate", fc.forecast_ref,
           {"start": body.start, "horizon": body.horizon_months, "assumptions": body.assumptions})
    return fsvc.view(session, fc)


@router.get("/forecasts/{ref}")
def get_forecast(ref: str, session: Session = Depends(get_session), p: Principal = Depends(require(Perm.BUDGET_VIEW))):
    return fsvc.view(session, _guard(lambda: fsvc.get_forecast(session, ref)), scope=_scope(p))
