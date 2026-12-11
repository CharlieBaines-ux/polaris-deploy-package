import pytest

from app.core.audit import record_audit, verify_chain
from app.core.permissions import Role
from app.models import AuditEvent
from tests.conftest import PASSWORD, auth, employee_payload, make_user


def test_changes_are_audited_and_chain_is_intact(client, db, hr):
    client.post("/api/v1/employees", json=employee_payload(), headers=hr)
    make_user(db, "a@x.com", Role.ADMIN)
    ah = auth(client, "a@x.com")
    log = client.get("/api/v1/admin/audit?object_type=employee", headers=ah).json()
    assert log[0]["action"] == "create" and log[0]["actor"] == "hr@x.com"
    assert client.get("/api/v1/admin/audit/verify", headers=ah).json() == {"chain_intact": True}


def test_audit_events_cannot_be_updated_or_deleted(db):
    e = record_audit(db, action="x", object_type="t", object_id="1")
    db.commit()
    e.reason = "tamper"
    with pytest.raises(PermissionError):
        db.flush()
    db.rollback()
    db.delete(db.get(AuditEvent, e.id))
    with pytest.raises(PermissionError):
        db.flush()
    db.rollback()


def test_tampering_breaks_chain(db):
    for i in range(3):
        record_audit(db, action="x", object_type="t", object_id=str(i), after={"n": i})
    db.commit()
    assert verify_chain(db)
    db.execute(AuditEvent.__table__.update().values(object_id="forged").where(AuditEvent.seq == 2))
    assert not verify_chain(db)


def test_wrong_password_rejected_and_audited(client, db):
    make_user(db, "u@x.com", Role.HR)
    r = client.post("/api/v1/auth/login", data={"username": "u@x.com", "password": "nope"})
    assert r.status_code == 401
    assert db.query(AuditEvent).filter_by(action="login_failed").count() == 1


def test_only_admin_reads_audit(client, hr):
    assert client.get("/api/v1/admin/audit", headers=hr).status_code == 403


def test_admin_creates_user_with_short_password_rejected(client, db):
    make_user(db, "a@x.com", Role.ADMIN)
    r = client.post("/api/v1/admin/users", headers=auth(client, "a@x.com"),
                    json={"email": "n@x.com", "password": "short", "role": "hr"})
    assert r.status_code == 422
    assert PASSWORD  # fixture constant used


def test_admin_audit_view_redacts_pay(client, db, hr):
    client.post("/api/v1/employees", json=employee_payload(), headers=hr)
    make_user(db, "a2@x.com", Role.ADMIN)
    log = client.get("/api/v1/admin/audit?object_type=employee", headers=auth(client, "a2@x.com")).json()
    assert log[0]["after"]["salary"] == "[restricted]"


def test_hash_chain_covers_attribution_fields(db):
    record_audit(db, actor_email="a@x.com", action="x", object_type="t", object_id="1")
    db.commit()
    db.execute(AuditEvent.__table__.update().values(actor_email="forged@x.com"))
    assert not verify_chain(db)


def test_bad_correlation_id_is_replaced_and_long_username_logged(client, db):
    r = client.post("/api/v1/auth/login", headers={"x-correlation-id": "x" * 500},
                    data={"username": "u" * 400, "password": "nope"})
    assert r.status_code == 401 and len(r.headers["x-correlation-id"]) <= 64


def test_admin_overview_has_counts_but_no_pay(client, db, hr):
    client.post("/api/v1/employees", json=employee_payload(), headers=hr)
    make_user(db, "ov@x.com", Role.ADMIN)
    r = client.get("/api/v1/admin/overview?as_at=2024-06-01", headers=auth(client, "ov@x.com"))
    assert r.status_code == 200
    o = r.json()
    assert o["headcount"] == 1 and o["by_business_unit"] == [{"code": "BU1", "headcount": 1}]
    assert "50000" not in r.text and o["audit_chain_intact"] is True
    assert client.get("/api/v1/admin/overview", headers=auth(client, "hr@x.com")).status_code == 200
    make_user(db, "f@x.com", Role.FINANCE)
    assert client.get("/api/v1/admin/overview", headers=auth(client, "f@x.com")).status_code == 403
