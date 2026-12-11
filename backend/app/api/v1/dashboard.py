from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import Principal, require
from app.api.v1.costs import _check_currency
from app.core.database import get_session
from app.core.permissions import Perm
from app.core.result_cache import cached
from app.services import dashboard_service as svc
from app.services import employee_service as emp_svc

MAX_PERIOD_DAYS = 731  # bounds the per-request work for starters/leavers
router = APIRouter(prefix="/dashboard", tags=["dashboard"])


def _code():
    return Query(None, max_length=50)  # one Query object per parameter; sharing one breaks FastAPI binding



@router.get("/executive")
def executive(as_at: date | None = None, period_from: date | None = None,
              business_unit: str | None = _code(), division: str | None = _code(), department: str | None = _code(),
              legal_entity: str | None = _code(), country: str | None = _code(), cost_centre: str | None = _code(),
              slt: str | None = _code(), exco: str | None = _code(), currency: str = "USD",
              session: Session = Depends(get_session), p: Principal = Depends(require(Perm.EMPLOYEE_VIEW))):
    """Period = `period_from` to `as_at` (starters/leavers); default is the start of the as-at year."""
    when = as_at or date.today()
    start = period_from or date(when.year, 1, 1)
    if start > when:
        raise HTTPException(422, "period_from must not be after as_at")
    if (when - start).days > MAX_PERIOD_DAYS:
        raise HTTPException(422, f"The period must not exceed {MAX_PERIOD_DAYS} days")
    ccy = _check_currency(session, currency)
    org = {k: v for k, v in (("business_unit", business_unit), ("division", division), ("department", department),
                             ("legal_entity", legal_entity), ("country", country), ("cost_centre", cost_centre)) if v}
    try:
        key = ("executive", p.role, repr(p.scope_bu_ids), when, start, ccy, tuple(sorted(org.items())), slt, exco)
        return cached(key, lambda: svc.executive(
            session, as_at=when, period_from=start, f=svc.Filters(org=org, slt=slt, exco=exco), currency=ccy,
            scoped=p.is_scoped, scope_bu_ids=p.scope_bu_ids, can_see_money=p.can(Perm.COMPENSATION_VIEW),
            can_see_external=p.can(Perm.EXTERNAL_VIEW), can_see_positions=p.can(Perm.POSITION_VIEW),
            can_see_finance=p.can(Perm.BUDGET_VIEW) and not p.is_scoped))
    except emp_svc.DomainError as exc:
        raise HTTPException(422, str(exc)) from None
