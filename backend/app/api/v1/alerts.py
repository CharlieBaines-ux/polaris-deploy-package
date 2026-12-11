from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import Principal, require
from app.core.database import get_session
from app.core.permissions import Perm
from app.services import alerts_service as svc
from app.services import approval_workflow_service as wf

router = APIRouter(prefix="/alerts", tags=["alerts"])


@router.get("")
def alerts(as_at: date | None = None, type: str | None = Query(None, max_length=40),
           session: Session = Depends(get_session), p: Principal = Depends(require(Perm.EMPLOYEE_VIEW))):
    """Alerts for what the caller may see, from the same records and scope as the rest of the app."""
    if type is not None and type not in svc.TYPES:
        raise HTTPException(422, f"Unknown alert type; use one of: {', '.join(svc.TYPES)}")
    return svc.build(
        session, as_at=as_at or date.today(), scoped=p.is_scoped, scope_bu_ids=p.scope_bu_ids,
        inbox=wf.inbox(session, p) if p.can(Perm.APPROVAL_ACT) else None,
        can_positions=p.can(Perm.POSITION_VIEW), can_offers=p.can(Perm.OFFER_VIEW) and p.can(Perm.COMPENSATION_VIEW),  # flags describe pay
        can_recruitment=p.can(Perm.RECRUITMENT_VIEW), can_external=p.can(Perm.EXTERNAL_VIEW),
        can_employees=p.can(Perm.EMPLOYEE_VIEW), only=type)
