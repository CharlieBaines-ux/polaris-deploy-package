from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, not_entity_scoped, require
from app.api.v1.costs import _check_currency
from app.api.v1.dashboard import MAX_PERIOD_DAYS
from app.core.database import get_session
from app.core.permissions import Perm
from app.core.result_cache import cached
from app.core.scope import Scope
from app.models import BusinessUnit, Division
from app.services import employee_service as emp_svc
from app.services import scorecard_service as svc

router = APIRouter(prefix="/scorecards", tags=["scorecards"], dependencies=[Depends(not_entity_scoped)])


@router.get("/slt/units")
def slt_units(session: Session = Depends(get_session), p: Principal = Depends(require(Perm.EMPLOYEE_VIEW))):
    """Business units the caller may open a scorecard for (scoped roles: their own)."""
    return {"units": svc.units(session, p.is_scoped, p.scope_bu_ids)}


@router.get("/slt")
def slt_scorecard(business_unit: str = Query(..., max_length=50), division: str | None = Query(None, max_length=50),
                  as_at: date | None = None, period_from: date | None = None, currency: str = "USD",
                  session: Session = Depends(get_session), p: Principal = Depends(require(Perm.EMPLOYEE_VIEW))):
    """One business unit's scorecard, or one of its divisions (an SLT member manages a division, so for them the
    division is required). Period = `period_from` to `as_at` (starters/leavers)."""
    when = as_at or date.today()
    start = period_from or date(when.year, 1, 1)
    if start > when:
        raise HTTPException(422, "period_from must not be after as_at")
    if (when - start).days > MAX_PERIOD_DAYS:
        raise HTTPException(422, f"The period must not exceed {MAX_PERIOD_DAYS} days")
    bu = session.scalars(select(BusinessUnit).where(BusinessUnit.code == business_unit)).first()
    div = None
    if bu is not None and division is not None:
        div = session.scalars(select(Division).where(Division.code == division,
                                                     Division.business_unit_id == bu.id)).first()
        if div is None:
            bu = None
    whole = bu is not None and (not p.is_scoped or bu.id in p.scope_bu_ids.bu_ids)
    in_division = bu is not None and div is not None and div.id in p.scope_bu_ids.division_ids
    if bu is None or not (whole or in_division):
        raise HTTPException(404, "Not found")  # unknown and out-of-scope look the same
    scope = Scope(bu_ids=frozenset({bu.id})) if whole else Scope(division_ids=frozenset({div.id}))
    ccy = _check_currency(session, currency)
    try:
        key = ("scorecard", p.role, repr(scope), bu.id, div.id if div else None, when, start, ccy)
        return cached(key, lambda: svc.slt_scorecard(
            session, bu=bu, division=div, scope=scope, as_at=when, period_from=start, currency=ccy,
            can_see_money=p.can(Perm.COMPENSATION_VIEW), can_see_budget=p.can(Perm.BUDGET_VIEW),
            can_see_positions=p.can(Perm.POSITION_VIEW), can_see_external=p.can(Perm.EXTERNAL_VIEW),
            can_see_recruitment=p.can(Perm.RECRUITMENT_VIEW)))
    except emp_svc.DomainError as exc:
        raise HTTPException(422, str(exc)) from None
