"""Write-side scope checks. A scoped user may only create or change records whose organisation sits inside their
scope, at both ends of a change (where it is, and where it is going). Out of scope reads as 404, like everywhere else."""
from datetime import date

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal
from app.models import BusinessUnit, Division, LegalEntity


def _id(session: Session, model, code):
    return session.scalar(select(model.id).where(model.code == code)) if code else None


def codes_in_scope(session: Session, p: Principal, *, business_unit, division, legal_entity) -> bool:
    if not p.is_scoped:
        return True
    unit = (_id(session, BusinessUnit, business_unit), _id(session, Division, division),
            _id(session, LegalEntity, legal_entity))
    return unit in p.scope_bu_ids


def require_codes_in_scope(session: Session, p: Principal, *, business_unit, division, legal_entity) -> None:
    if not codes_in_scope(session, p, business_unit=business_unit, division=division, legal_entity=legal_entity):
        raise HTTPException(404, "Not found")  # do not reveal other organisations' existence


def require_employee_in_scope(session: Session, p: Principal, emp, on: date | None = None) -> None:
    from app.services import employee_service as emp_svc
    if p.is_scoped and emp_svc.get_assignment_unit(session, emp, on or date.today()) not in p.scope_bu_ids:
        raise HTTPException(404, "Employee not found")
