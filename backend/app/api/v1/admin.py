import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import Principal, correlation_id, require
from app.core.audit import record_audit, verify_chain
from app.core.database import get_session
from app.core.permissions import (
    NO_ACCESS_ROLES, Perm, ROLE_LABELS, ROLE_PERMISSIONS, ROLE_SCOPE_KIND, Role, SCOPE_REQUIRED,
)
from app.core.security import hash_password
from app.models import AuditEvent, BusinessUnit, Division, LegalEntity, User, UserScopeAssignment

router = APIRouter(prefix="/admin", tags=["admin"])

# Pay data can sit under many key names across modules (costs, external workforce, offers, budgets). Redact by
# explicit name or by any snake_case word that denotes money, so new fields default to hidden.
_PAY_KEYS = {"salary", "base_salary", "salary_min", "salary_max", "proposed_salary", "final_salary",
             "proposed_salary_min", "proposed_salary_max", "approved_cost", "compensation", "total_contract_value",
             "annual_contract_value"}
_PAY_WORDS = {"salary", "amount", "rate", "cost", "tcv", "commitment", "bonus", "compensation", "pay", "fee",
              "pension", "commission", "allowances", "benefits"}
_NOT_PAY = {"cost_centre", "cost_centre_id", "cost_centre_code", "currency_code", "approved_currency"}


# Free text can quote pay ("raised to 88k"), so it is hidden from readers without compensation rights too.
_FREE_TEXT_KEYS = {"reason", "comment", "comments", "note", "notes", "justification", "description", "message", "memo"}


def _is_pay_key(k: str) -> bool:
    if k in _PAY_KEYS or str(k).lower() in _FREE_TEXT_KEYS:
        return True
    return k not in _NOT_PAY and bool(_PAY_WORDS.intersection(str(k).lower().split("_")))


def _redact(v):
    """Strip pay fields (recursively) for readers without compensation rights."""
    if isinstance(v, dict):
        return {k: ("[restricted]" if _is_pay_key(k) else _redact(x)) for k, x in v.items()}
    if isinstance(v, list):
        return [_redact(x) for x in v]
    return v


def _redact_reason(reason):
    """Reasons are free text and may quote pay; readers without compensation rights see that one exists only."""
    return "[restricted]" if reason else reason


MIN_PASSWORD = 12


class _ScopeIn(BaseModel):
    business_unit_codes: list[str] | None = None  # ExCo and managers: the business units they manage
    division_codes: list[str] | None = None  # SLT members: the division(s) they manage, each inside its business unit
    legal_entity_codes: list[str] | None = None  # local HR / local finance: the legal entities they are responsible for


class UserCreate(_ScopeIn):
    email: EmailStr
    password: str = Field(min_length=MIN_PASSWORD, max_length=128)
    role: Role


class UserUpdate(_ScopeIn):
    role: Role | None = None
    is_active: bool | None = None


class PasswordReset(BaseModel):
    password: str = Field(min_length=MIN_PASSWORD, max_length=128)


def _scope_codes(session: Session, user_id) -> dict[str, list[str]]:
    rows = session.execute(select(UserScopeAssignment.business_unit_id, UserScopeAssignment.division_id,
                                  UserScopeAssignment.legal_entity_id)
                           .where(UserScopeAssignment.user_id == user_id)).all()

    def codes(model, ids):
        return sorted(session.scalars(select(model.code).where(model.id.in_(list(ids))))) if ids else []

    return {"business_units": codes(BusinessUnit, {b for b, d, e in rows if d is None and e is None and b}),
            "divisions": codes(Division, {d for _, d, _e in rows if d}),
            "legal_entities": codes(LegalEntity, {e for _, _d, e in rows if e})}


def _user_out(session: Session, u: User) -> dict:
    return {"id": str(u.id), "email": u.email, "role": u.role, "is_active": u.is_active,
            "scope": _scope_codes(session, u.id)}


def _resolve_scope(session: Session, role: Role, body: _ScopeIn) -> dict[str, list]:
    """Check the scope fits the role and turn codes into rows. Raises 422; nothing is written."""
    if role in NO_ACCESS_ROLES:
        raise HTTPException(422, "Managers do not have access to Polaris; this role cannot be given to a login")
    kind = ROLE_SCOPE_KIND.get(role)
    given = {"business_unit": body.business_unit_codes, "division": body.division_codes,
             "legal_entity": body.legal_entity_codes}
    if role == Role.SLT and body.business_unit_codes:
        raise HTTPException(422, "An SLT member manages a division: give division_codes (and no business_unit_codes)")
    if body.division_codes and kind != "division":
        raise HTTPException(422, "Only an SLT member is scoped to a division")
    if body.business_unit_codes and kind != "business_unit":
        raise HTTPException(422, "Only ExCo and managers are scoped to business units")
    if body.legal_entity_codes and kind != "legal_entity":
        raise HTTPException(422, "Only local HR and local finance are scoped to legal entities")
    if role in SCOPE_REQUIRED and not given[kind]:
        what = {"business_unit": "business_unit_codes: an ExCo member manages a business unit (the CEO login is company-wide)",
                "division": "division_codes: an SLT member manages a division",
                "legal_entity": "legal_entity_codes: a local role needs the legal entities it is responsible for"}[kind]
        raise HTTPException(422, f"Give {what}")
    out: dict[str, list] = {"business_unit": [], "division": [], "legal_entity": []}
    for key, model, label in (("business_unit", BusinessUnit, "business unit"), ("division", Division, "division"),
                              ("legal_entity", LegalEntity, "legal entity")):
        for code in dict.fromkeys(given[key] or []):
            row = session.scalars(select(model).where(model.code == code)).first()
            if row is None:
                raise HTTPException(422, f"Unknown {label}: {code}")
            out[key].append(row)
    return out


def _write_scope(session: Session, user_id, rows: dict[str, list]) -> None:
    for old in session.scalars(select(UserScopeAssignment).where(UserScopeAssignment.user_id == user_id)):
        session.delete(old)
    session.flush()
    for bu in rows["business_unit"]:
        session.add(UserScopeAssignment(user_id=user_id, business_unit_id=bu.id))
    for div in rows["division"]:
        session.add(UserScopeAssignment(user_id=user_id, business_unit_id=div.business_unit_id, division_id=div.id))
    for ent in rows["legal_entity"]:
        session.add(UserScopeAssignment(user_id=user_id, business_unit_id=None, legal_entity_id=ent.id))


def _flat(scope: dict[str, list[str]]) -> list[str]:
    return [*scope["business_units"], *scope["divisions"], *scope["legal_entities"]]


@router.get("/roles")
def list_roles(_p: Principal = Depends(require(Perm.USER_ADMIN))):
    """The permission centre's catalogue: every role, what kind of scope it takes, and what it may do."""
    return [{"role": r.value, "label": ROLE_LABELS[r], "scope_kind": ROLE_SCOPE_KIND.get(r),
             "scope_required": r in SCOPE_REQUIRED, "permissions": sorted(x.value for x in ROLE_PERMISSIONS[r])}
            for r in Role if r not in NO_ACCESS_ROLES]


@router.get("/users")
def list_users(session: Session = Depends(get_session), _p: Principal = Depends(require(Perm.USER_ADMIN))):
    return [_user_out(session, u) for u in session.scalars(select(User).order_by(User.email))]


@router.post("/users", status_code=201)
def create_user(body: UserCreate, request: Request, session: Session = Depends(get_session),
                p: Principal = Depends(require(Perm.USER_ADMIN))):
    email = body.email.lower()
    if session.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(409, "User already exists")
    rows = _resolve_scope(session, body.role, body)  # validate everything before writing anything
    user = User(email=email, password_hash=hash_password(body.password), role=body.role.value)
    session.add(user)
    session.flush()
    _write_scope(session, user.id, rows)
    session.flush()
    out = _user_out(session, user)
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action="create",
                 object_type="user", object_id=str(user.id),
                 after={"email": email, "role": body.role.value, "scope": _flat(out["scope"])},
                 correlation_id=correlation_id(request))
    return out


def _admin_count(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(User).where(User.role == Role.ADMIN.value,
                                                                       User.is_active.is_(True))) or 0


@router.patch("/users/{user_id}")
def update_user(user_id: str, body: UserUpdate, request: Request, session: Session = Depends(get_session),
                p: Principal = Depends(require(Perm.USER_ADMIN))):
    try:
        user = session.get(User, uuid.UUID(user_id))
    except ValueError:
        user = None
    if user is None:
        raise HTTPException(404, "User not found")
    role = body.role or Role(user.role)
    changing_scope = any(v is not None for v in (body.business_unit_codes, body.division_codes,
                                                 body.legal_entity_codes))
    if body.role is not None and body.role != Role(user.role) and not changing_scope:
        # a new role keeps the old scope only if it still fits: otherwise the caller must send the new one
        current = _scope_codes(session, user.id)
        body = body.model_copy(update={"business_unit_codes": current["business_units"],
                                       "division_codes": current["divisions"],
                                       "legal_entity_codes": current["legal_entities"]})
        changing_scope = True
    rows = _resolve_scope(session, role, body) if changing_scope else None
    if user.id == p.user.id and (role != Role(user.role) or body.is_active is False):
        raise HTTPException(422, "You cannot change your own role or deactivate yourself")
    leaving_admin = Role(user.role) == Role.ADMIN and user.is_active and (role != Role.ADMIN or body.is_active is False)
    if leaving_admin and _admin_count(session) <= 1:
        raise HTTPException(422, "There must be at least one active administrator")
    before = {"role": user.role, "is_active": user.is_active, "scope": _flat(_scope_codes(session, user.id))}
    user.role = role.value
    if body.is_active is not None:
        user.is_active = body.is_active
    if rows is not None:
        _write_scope(session, user.id, rows)
    session.flush()
    out = _user_out(session, user)
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action="update", object_type="user",
                 object_id=str(user.id), before=before,
                 after={"role": user.role, "is_active": user.is_active, "scope": _flat(out["scope"])},
                 correlation_id=correlation_id(request))
    return out


@router.post("/users/{user_id}/password")
def reset_password(user_id: str, body: PasswordReset, request: Request, session: Session = Depends(get_session),
                   p: Principal = Depends(require(Perm.USER_ADMIN))):
    try:
        user = session.get(User, uuid.UUID(user_id))
    except ValueError:
        user = None
    if user is None:
        raise HTTPException(404, "User not found")
    user.password_hash = hash_password(body.password)
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action="password_reset",
                 object_type="user", object_id=str(user.id), after={"email": user.email},
                 correlation_id=correlation_id(request))
    return {"id": str(user.id), "email": user.email}


@router.get("/audit")
def audit_log(limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
              object_type: str | None = None, session: Session = Depends(get_session),
              p: Principal = Depends(require(Perm.AUDIT_VIEW))):
    show = p.can(Perm.COMPENSATION_VIEW)
    stmt = select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(limit).offset(offset)
    if object_type:
        stmt = stmt.where(AuditEvent.object_type == object_type)
    return [
        {"seq": e.seq, "occurred_at": e.occurred_at, "actor": e.actor_email, "action": e.action,
         "object_type": e.object_type, "object_id": e.object_id, "before": e.before if show else _redact(e.before),
         "after": e.after if show else _redact(e.after), "reason": e.reason if show else _redact_reason(e.reason), "correlation_id": e.correlation_id}
        for e in session.scalars(stmt)
    ]


@router.get("/audit/verify")
def audit_verify(session: Session = Depends(get_session),
                 _p: Principal = Depends(require(Perm.AUDIT_VIEW))):
    return {"chain_intact": verify_chain(session)}


@router.get("/overview")
def overview(as_at: date | None = None, session: Session = Depends(get_session),
             _p: Principal = Depends(require(Perm.ORG_EDIT))):
    """Aggregate, pay-free picture of what is loaded and how healthy it is (admin and HR)."""
    from decimal import Decimal

    from sqlalchemy import func

    from app.models import (
        ApprovalRequest, Country, Employee, EmployeeAssignment, EmployeeCapacity, EmployeeCompensation,
        EmploymentRecord, Position, PositionBaseline, PositionOccupant,
    )
    from app.services.effective_dating_service import as_at_clause
    from app.services import position_service as pos_svc

    when = as_at or date.today()
    a_now = as_at_clause(EmployeeAssignment, when)

    def grouped(col, model=None):
        stmt = (select(col, func.count(func.distinct(EmployeeAssignment.employee_pk)))
                .select_from(EmployeeAssignment).where(a_now).group_by(col))
        return stmt

    def names(model, rows):
        lk = {r.id: r.code for r in session.scalars(select(model))}
        return sorted(({"code": lk.get(k), "headcount": n} for k, n in rows), key=lambda x: str(x["code"]))

    from app.models import BusinessUnit, LegalEntity
    in_force = select(func.count(func.distinct(EmployeeAssignment.employee_pk))).where(a_now)
    headcount = session.scalar(in_force) or 0
    fte = session.scalar(select(func.sum(EmployeeCapacity.fte)).where(
        as_at_clause(EmployeeCapacity, when),
        EmployeeCapacity.employee_pk.in_(select(EmployeeAssignment.employee_pk).where(a_now)))) or Decimal(0)
    lifecycle = dict(session.execute(select(EmploymentRecord.lifecycle_status, func.count()).group_by(
        EmploymentRecord.lifecycle_status)).all())
    no_comp = session.scalar(select(func.count(func.distinct(EmployeeAssignment.employee_pk))).where(
        a_now, ~EmployeeAssignment.employee_pk.in_(select(EmployeeCompensation.employee_pk).where(
            as_at_clause(EmployeeCompensation, when))))) or 0
    pos = pos_svc.reconcile(session, when)
    return {
        "as_at": when.isoformat(),
        "headcount": headcount, "fte": str(round(Decimal(fte), 2)),
        "total_employee_records": session.scalar(select(func.count()).select_from(Employee)) or 0,
        "lifecycle_status_all_time": lifecycle,
        "by_business_unit": names(BusinessUnit, session.execute(grouped(EmployeeAssignment.business_unit_id)).all()),
        "by_country": names(Country, session.execute(grouped(EmployeeAssignment.country_id)).all()),
        "by_legal_entity": names(LegalEntity, session.execute(grouped(EmployeeAssignment.legal_entity_id)).all()),
        "positions": {"approved": pos["approved_positions"], "approved_fte": pos["approved_fte"],
                      "occupied_fte": pos["occupied_fte"], "vacant_fte": pos["vacant_fte"],
                      "vacant_positions": len(pos["vacant_positions"]), "over_occupied": len(pos["over_occupied"])},
        "data_quality": {"employees_without_compensation": no_comp,
                         "position_employee_mismatches": len(pos["mismatches"])},
        "pending_approvals": session.scalar(select(func.count()).select_from(ApprovalRequest).where(
            ApprovalRequest.status == "pending")) or 0,
        "users": session.scalar(select(func.count()).select_from(User)) or 0,
        "audit_events": session.scalar(select(func.count()).select_from(AuditEvent)) or 0,
        "audit_chain_intact": verify_chain(session),
    }
