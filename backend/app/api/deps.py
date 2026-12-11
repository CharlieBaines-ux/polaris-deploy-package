import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_session
from app.core.permissions import NO_ACCESS_ROLES, Perm, Role, has_permission, is_scoped
from app.core.scope import NOBODY, Scope
from app.core.security import decode_access_token
from app.models.user import User, UserScopeAssignment

oauth2 = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")


@dataclass
class Principal:
    user: User
    role: Role
    # Named for the business-unit era: it is a Scope (whole business units for ExCo/managers, divisions for SLT).
    scope_bu_ids: Scope = field(default_factory=Scope)

    @property
    def is_scoped(self) -> bool:
        return is_scoped(self.role, self.scope_bu_ids)

    def can(self, perm: Perm) -> bool:
        return has_permission(self.role, perm)


def load_scope(session: Session, user_id, role: Role) -> Scope:
    """SLT members get their divisions only (a whole-business-unit row on an SLT user is ignored, never widened);
    every other role gets its whole business units (a division row on them is ignored)."""
    rows = session.execute(select(UserScopeAssignment.business_unit_id, UserScopeAssignment.division_id,
                                  UserScopeAssignment.legal_entity_id)
                           .where(UserScopeAssignment.user_id == user_id)).all()
    if role == Role.SLT:
        return Scope(division_ids=frozenset(d for _, d, _e in rows if d is not None))
    if role in (Role.LOCAL_HR, Role.LOCAL_FINANCE):  # entities only; with none they are scoped to nothing
        return Scope(entity_ids=frozenset(e for _, _d, e in rows if e is not None) or frozenset({NOBODY}))
    whole = frozenset(b for b, d, e in rows if d is None and e is None and b is not None)
    if rows and not whole:  # only division/entity rows on a non-SLT user: scoped to nothing, never unscoped
        return Scope(bu_ids=frozenset({NOBODY}))
    return Scope(bu_ids=whole)


def get_current_principal(
    token: str = Depends(oauth2), session: Session = Depends(get_session)
) -> Principal:
    unauthorised = HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired credentials",
                                 headers={"WWW-Authenticate": "Bearer"})
    sub = decode_access_token(token)
    if sub is None:
        raise unauthorised
    try:
        user = session.get(User, uuid.UUID(sub))
    except ValueError:
        raise unauthorised from None
    if user is None or not user.is_active or Role(user.role) in NO_ACCESS_ROLES:
        raise unauthorised
    return Principal(user=user, role=Role(user.role), scope_bu_ids=load_scope(session, user.id, Role(user.role)))


def company_wide_only(principal: Principal = Depends(get_current_principal)) -> Principal:
    """For views that aggregate across the whole company (budgets, cost summaries, scenarios): a user limited to
    some business units cannot use them, because those views are not filtered by business unit."""
    if principal.is_scoped:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This view covers the whole company and is not available "
                                                       "with a business-unit scope")
    return principal


def not_entity_scoped(principal: Principal = Depends(get_current_principal)) -> Principal:
    """Local HR / local finance are limited to their legal entities; views that are structured by business unit and
    division across the company (org design, scorecards) are not theirs."""
    if principal.scope_bu_ids.entity_ids:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not available with a legal-entity scope")
    return principal


def company_wide_for_writes(request: Request, principal: Principal = Depends(get_current_principal)) -> Principal:
    """A business-unit-scoped user may read their own slice but never change company-wide finance data."""
    if request.method not in ("GET", "HEAD") and principal.is_scoped:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not available with a business-unit scope")
    return principal


def require(perm: Perm) -> Callable[[Principal], Principal]:
    def dependency(principal: Principal = Depends(get_current_principal)) -> Principal:
        if not principal.can(perm):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Permission denied")
        return principal

    return dependency


def correlation_id(request: Request) -> str | None:
    return getattr(request.state, "correlation_id", None)
