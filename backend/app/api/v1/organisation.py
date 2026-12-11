"""Table-driven CRUD for reference data. Reference rows are deactivated, never deleted."""
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, correlation_id, require
from app.core.audit import record_audit
from app.core.database import get_session
from app.core.permissions import Perm
from app.models import (
    BusinessUnit, CostCentre, Country, Department, Division, LegalEntity, WorkLocation,
)

router = APIRouter(prefix="/organisation", tags=["organisation"])

# slug -> (model, parent field on model, parent model)
_SPECS: dict[str, tuple[type, str | None, type | None]] = {
    "business-units": (BusinessUnit, None, None),
    "divisions": (Division, "business_unit_id", BusinessUnit),
    "departments": (Department, "division_id", Division),
    "countries": (Country, None, None),
    "legal-entities": (LegalEntity, "country_id", Country),
    "work-locations": (WorkLocation, "country_id", Country),
    "cost-centres": (CostCentre, None, None),
}


class RefInput(BaseModel):
    code: str = Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9_\-]+$")
    name: str = Field(min_length=1, max_length=200)
    parent_code: str | None = None
    currency_code: str | None = Field(default=None, pattern="^[A-Z]{3}$")


def _spec(slug: str):
    if slug not in _SPECS:
        raise HTTPException(404, "Unknown reference type")
    return _SPECS[slug]


def _out(session: Session, row: Any, parent_field, parent_model) -> dict:
    out = {"code": row.code, "name": row.name, "is_active": row.is_active}
    if parent_field:
        out["parent_code"] = session.get(parent_model, getattr(row, parent_field)).code
    if hasattr(row, "currency_code"):
        out["currency_code"] = row.currency_code
    return out


@router.get("/{slug}")
def list_ref(slug: str, session: Session = Depends(get_session),
             _p: Principal = Depends(require(Perm.ORG_VIEW))):
    model, pf, pm = _spec(slug)
    return [_out(session, r, pf, pm) for r in session.scalars(select(model).order_by(model.code))]


@router.post("/{slug}", status_code=201)
def create_ref(slug: str, body: RefInput, request: Request, session: Session = Depends(get_session),
               p: Principal = Depends(require(Perm.ORG_EDIT))):
    model, pf, pm = _spec(slug)
    if session.scalar(select(model.id).where(model.code == body.code)):
        raise HTTPException(409, f"Code already exists: {body.code}")
    kwargs: dict[str, Any] = {"code": body.code, "name": body.name}
    if pf and pm:
        parent = session.scalars(select(pm).where(pm.code == body.parent_code)).first()
        if parent is None:
            raise HTTPException(422, "parent_code is required and must exist")
        kwargs[pf] = parent.id
    if model is Country:
        if not body.currency_code:
            raise HTTPException(422, "currency_code is required for a country")
        kwargs["currency_code"] = body.currency_code
    row = model(**kwargs)
    session.add(row)
    session.flush()
    out = _out(session, row, pf, pm)
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action="create",
                 object_type=slug, object_id=body.code, after=out, correlation_id=correlation_id(request))
    return out


@router.post("/{slug}/{code}/deactivate")
def deactivate_ref(slug: str, code: str, request: Request, session: Session = Depends(get_session),
                   p: Principal = Depends(require(Perm.ORG_EDIT))):
    model, pf, pm = _spec(slug)
    row = session.scalars(select(model).where(model.code == code)).first()
    if row is None:
        raise HTTPException(404, "Not found")
    before = _out(session, row, pf, pm)
    row.is_active = False
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action="deactivate",
                 object_type=slug, object_id=code, before=before,
                 after=_out(session, row, pf, pm), correlation_id=correlation_id(request))
    return _out(session, row, pf, pm)
