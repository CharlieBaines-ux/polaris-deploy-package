import os

os.environ.setdefault("SWP_JWT_SECRET", "test-secret-test-secret-test-secret-123")
os.environ.setdefault("SWP_DATABASE_URL", "sqlite://")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_session
from app.core.permissions import Role
from argon2 import PasswordHasher

from app.core import security
from app.core.security import hash_password
from app.main import create_app
from app.models import (
    BusinessUnit, CostCentre, Country, Department, Division, LegalEntity, User,
    UserScopeAssignment, WorkLocation,
)

PASSWORD = "correct-horse-battery"
security._hasher = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)  # fast hashing in tests only


@pytest.fixture
def db():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    session = maker()
    # reference data: two BUs so scope can be tested
    uk = Country(code="GB", name="United Kingdom", currency_code="GBP")
    us = Country(code="US", name="United States", currency_code="USD")
    session.add_all([uk, us])
    session.flush()
    session.add_all([
        LegalEntity(code="E-UK", name="UK Ltd", country_id=uk.id),
        WorkLocation(code="LON", name="London", country_id=uk.id),
        CostCentre(code="CC1", name="Cost centre 1"),
    ])
    for bu_code in ("BU1", "BU2"):
        bu = BusinessUnit(code=bu_code, name=bu_code)
        session.add(bu)
        session.flush()
        div = Division(code=f"{bu_code}-D", name="Div", business_unit_id=bu.id)
        session.add(div)
        session.flush()
        session.add(Department(code=f"{bu_code}-DEP", name="Dep", division_id=div.id))
    session.commit()
    yield session
    session.close()


@pytest.fixture
def client(db):
    app = create_app()

    def _override():
        yield db
        db.commit()

    app.dependency_overrides[get_session] = _override
    return TestClient(app)


def make_user(db, email, role, bu_codes=(), division_codes=(), entity_codes=()):
    """ExCo/managers are scoped to whole business units; an SLT member manages a division. For SLT, ``bu_codes`` is
    shorthand for every division of those business units (the default fixture has one division per BU)."""
    from sqlalchemy import select

    from app.models import Division

    u = User(email=email, password_hash=hash_password(PASSWORD), role=role.value)
    db.add(u)
    db.flush()
    if role == Role.SLT:
        for code in bu_codes:
            bu = db.scalars(select(BusinessUnit).where(BusinessUnit.code == code)).one()
            division_codes = (*division_codes, *db.scalars(select(Division.code).where(Division.business_unit_id == bu.id)))
        bu_codes = ()
    for code in bu_codes:
        bu = db.scalars(select(BusinessUnit).where(BusinessUnit.code == code)).one()
        db.add(UserScopeAssignment(user_id=u.id, business_unit_id=bu.id))
    for code in division_codes:
        div = db.scalars(select(Division).where(Division.code == code)).one()
        db.add(UserScopeAssignment(user_id=u.id, business_unit_id=div.business_unit_id, division_id=div.id))
    for code in entity_codes:  # local HR / local finance: the legal entities they are responsible for
        from app.models import LegalEntity
        ent = db.scalars(select(LegalEntity).where(LegalEntity.code == code)).one()
        db.add(UserScopeAssignment(user_id=u.id, business_unit_id=None, legal_entity_id=ent.id))
    db.commit()
    return u


def auth(client, email):
    r = client.post("/api/v1/auth/login", data={"username": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def employee_payload(emp_id="E001", bu="BU1", start="2024-01-01", **over):
    body = {
        "employee_id": emp_id, "start_date": start, "contract_type": "permanent",
        "working_pattern": "full_time", "fte": "1.0",
        "assignment": {
            "business_unit": bu, "division": f"{bu}-D", "department": f"{bu}-DEP",
            "legal_entity": "E-UK", "country": "GB", "work_location": "LON", "cost_centre": "CC1",
            "job_title": "Analyst", "grade": "G5",
        },
        "compensation": {"base_salary": "50000", "currency_code": "GBP"},
    }
    body.update(over)
    return body


@pytest.fixture
def hr(client, db):
    make_user(db, "hr@x.com", Role.HR)
    return auth(client, "hr@x.com")


# ---------- approval workflow helpers ----------
def _ensure_users(client, db):
    from sqlalchemy import select

    from app.models import User

    if db.scalars(select(User).where(User.email == "wf-admin@x.com")).first():
        return
    make_user(db, "wf-admin@x.com", Role.ADMIN)
    r = client.post("/api/v1/approvals/policies/install-defaults", headers=auth(client, "wf-admin@x.com"))
    assert r.status_code == 200, r.text
    for role in (Role.MANAGER, Role.SLT, Role.HR, Role.FINANCE, Role.EXCO):
        for n in ((1, 2, 3, 4) if role == Role.SLT else (1, 2)):
            scope = ("BU1", "BU2") if role in (Role.MANAGER, Role.SLT) else ()
            make_user(db, f"wf-{role.value}{n}@x.com", role, scope)


def approver(client, role: str, n: int = 1):
    """A fresh approver for a step role. Managers do not use Polaris: the division's SLT covers the hiring-manager
    step, so a "manager" step is decided by SLT users kept apart from those used on SLT steps (wf-slt3/4)."""
    if role == "manager":
        role, n = "slt", n + 2
    return auth(client, f"wf-{role}{n}@x.com")


def approve_all(client, db, request_id: str, max_steps: int = 12):
    """Drive a request to completion with a fresh, distinct approver per step."""
    _ensure_users(client, db)
    used: dict[str, int] = {}
    for _ in range(max_steps):
        req = client.get(f"/api/v1/approvals/requests/{request_id}", headers=auth(client, "wf-admin@x.com")).json()
        if req["status"] != "pending":
            return req
        role = req["current_step"]["role"]
        used[role] = used.get(role, 0) + 1
        r = client.post(f"/api/v1/approvals/requests/{request_id}/decide", headers=approver(client, role, used[role]),
                        json={"decision": "approve", "comment": "ok"})
        assert r.status_code == 200, (role, r.text)
    raise AssertionError("request did not complete")


def raise_request(client, db, headers, rtype, subject, payload=None):
    _ensure_users(client, db)
    r = client.post("/api/v1/approvals/requests", headers=headers,
                    json={"request_type": rtype, "subject_id": subject, "payload": payload})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def approve_via_workflow(client, db, headers, rtype, subject, payload=None):
    return approve_all(client, db, raise_request(client, db, headers, rtype, subject, payload))


def second_hr(client, db):
    """A different authorised HR user: the person who raised an offer may not issue or record its outcome."""
    from sqlalchemy import select

    if not db.scalars(select(User).where(User.email == "hr2@x.com")).first():
        make_user(db, "hr2@x.com", Role.HR)
    return auth(client, "hr2@x.com")


# ---------- direct seat/status helpers (the HTTP routes are closed: these changes are approval-governed) ----------
class _Resp:
    def __init__(self, status_code, body=None):
        self.status_code, self._body = status_code, body

    def json(self):
        return self._body

    @property
    def text(self):
        return str(self._body)


def _session_of(client):
    from app.core.database import get_session

    return next(client.app.dependency_overrides[get_session]())


def direct_occupy(client, position_id, employee_id, effective_from, fte="1.0", authorised_exception=False, reason=None):
    """Seat someone through the service (test set-up and rule checks); mirrors the closed occupants route."""
    from datetime import date
    from decimal import Decimal

    from app.services import position_service as svc
    from app.services.employee_service import DomainError, NotFound

    db = _session_of(client)
    try:
        pos = svc.get_position(db, position_id)
        svc.occupy(db, pos, employee_id, date.fromisoformat(effective_from), Decimal(str(fte)), authorised_exception, reason)
        db.commit()
        return _Resp(201, svc.position_detail(db, pos, date.fromisoformat(effective_from)))
    except (DomainError, NotFound) as exc:
        db.rollback()
        return _Resp(422, str(exc))


def direct_vacate(client, position_id, employee_id, effective_to):
    from datetime import date

    from app.services import position_service as svc

    db = _session_of(client)
    pos = svc.get_position(db, position_id)
    svc.vacate(db, pos, employee_id, date.fromisoformat(effective_to))
    db.commit()
    return _Resp(200, svc.position_detail(db, pos, date.fromisoformat(effective_to)))


def direct_status(client, position_id, status):
    from datetime import date

    from app.services import position_service as svc
    from app.services.employee_service import DomainError

    db = _session_of(client)
    try:
        svc.change_status(db, svc.get_position(db, position_id), status, date.today())
        db.commit()
        return _Resp(200, {"status": status})
    except DomainError as exc:
        db.rollback()
        return _Resp(422, str(exc))


@pytest.fixture
def slt_without_pay(monkeypatch):
    """Every role that sees people now also sees pay (SLT was given pay on 26 Nov 2026). The pay-gating code paths
    stay as defence in depth; this strips pay from SLT so tests can still prove they hide it."""
    from app.core import permissions as perms
    from app.core.permissions import Perm
    monkeypatch.setitem(perms.ROLE_PERMISSIONS, Role.SLT, perms.ROLE_PERMISSIONS[Role.SLT] - {Perm.COMPENSATION_VIEW})
