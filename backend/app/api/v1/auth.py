from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.pages import pages_for
from app.core.permissions import NO_ACCESS_ROLES, Role
from app.api.deps import Principal, correlation_id, get_current_principal
from app.core.audit import record_audit
from app.core.database import get_session
from app.core.security import create_access_token, hash_password, verify_password
from app.models.user import User

router = APIRouter(prefix="/auth", tags=["auth"])

# Throwaway hash so unknown users cost the same time as wrong passwords.
_DUMMY = hash_password("not-a-real-password")


@router.post("/login")
def login(request: Request, form: OAuth2PasswordRequestForm = Depends(),
          session: Session = Depends(get_session)):
    user = session.scalars(select(User).where(User.email == form.username.lower())).first()
    ok = verify_password(form.password, user.password_hash if user else _DUMMY)
    if not (user and ok and user.is_active and Role(user.role) not in NO_ACCESS_ROLES):
        record_audit(session, action="login_failed", object_type="user", object_id=form.username.lower()[:100],
                     correlation_id=correlation_id(request))
        session.commit()  # keep the failed-login record even though we raise
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect email or password")
    record_audit(session, actor_id=user.id, actor_email=user.email, action="login",
                 object_type="user", object_id=str(user.id), correlation_id=correlation_id(request))
    return {"access_token": create_access_token(str(user.id)), "token_type": "bearer"}


@router.get("/me")
def me(p: Principal = Depends(get_current_principal)):
    from app.core.permissions import ROLE_LABELS, ROLE_PERMISSIONS

    return {
        "email": p.user.email, "role": p.role.value, "role_label": ROLE_LABELS[p.role],
        "permissions": sorted(x.value for x in ROLE_PERMISSIONS[p.role]),
        "pages": pages_for(p.role, bool(p.scope_bu_ids.entity_ids)),
        "scope_business_unit_ids": [str(i) for i in p.scope_bu_ids.bu_ids],
        "scope_division_ids": [str(i) for i in p.scope_bu_ids.division_ids],
    }
