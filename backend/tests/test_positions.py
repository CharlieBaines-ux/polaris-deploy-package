import pytest

from app.core.permissions import Role
from tests.conftest import approve_all, direct_occupy, direct_status, direct_vacate, approve_via_workflow, auth, employee_payload, make_user, raise_request


def pos_payload(pid="P001", bu="BU1", fte="1.0", **over):
    body = {
        "position_id": pid, "effective_from": "2024-01-01",
        "baseline": {
            "assignment": {
                "business_unit": bu, "division": f"{bu}-D", "department": f"{bu}-DEP",
                "legal_entity": "E-UK", "country": "GB", "work_location": "LON", "cost_centre": "CC1",
                "job_title": "Analyst", "grade": "G5"},
            "approved_fte": fte, "salary_min": "40000", "salary_max": "60000", "currency_code": "GBP",
            "approved_cost": "80000"},
    }
    body.update(over)
    return body


@pytest.fixture
def approved(client, db, hr):
    client.post("/api/v1/positions", json=pos_payload(), headers=hr)
    assert approve_via_workflow(client, db, hr, "headcount", "P001")["status"] == "approved"
    client.post("/api/v1/employees", json=employee_payload("E001"), headers=hr)
    return hr


def occupy(client, h, emp="E001", fte="1.0", **kw):
    return direct_occupy(client, "P001", emp, "2024-02-01", fte, **kw)


def test_new_position_is_proposed_and_cannot_be_occupied(client, hr):
    client.post("/api/v1/positions", json=pos_payload(), headers=hr)
    client.post("/api/v1/employees", json=employee_payload("E001"), headers=hr)
    assert client.get("/api/v1/positions/P001?as_at=2024-02-01", headers=hr).json()["status"] == "proposed"
    assert occupy(client, hr).status_code == 422


def test_duplicate_position_id_rejected(client, hr):
    client.post("/api/v1/positions", json=pos_payload(), headers=hr)
    assert client.post("/api/v1/positions", json=pos_payload(), headers=hr).status_code == 422


def test_occupy_then_vacant_after_vacate(client, approved):
    d = occupy(client, approved).json()
    assert d["effective_status"] == "occupied" and d["occupants"] == ["E001"]
    r = direct_vacate(client, "P001", "E001", "2024-06-01").json()
    assert r["effective_status"] == "vacant"
    assert client.get("/api/v1/positions/P001?as_at=2024-03-01", headers=approved).json()["occupied_fte"] == "1.000"


def test_over_occupancy_blocked_unless_authorised_exception(client, approved):
    client.post("/api/v1/employees", json=employee_payload("E002"), headers=approved)
    assert occupy(client, approved).status_code == 201
    assert occupy(client, approved, emp="E002").status_code == 422
    assert occupy(client, approved, emp="E002", authorised_exception=True).status_code == 422  # needs reason
    r = occupy(client, approved, emp="E002", authorised_exception=True, reason="Handover overlap")
    assert r.status_code == 201 and r.json()["over_occupied"] is True
    assert client.get("/api/v1/positions/reconciliation?as_at=2024-03-01", headers=approved).json()["over_occupied"] == ["P001"]


def test_employee_cannot_hold_two_seats(client, db, approved):
    client.post("/api/v1/positions", json=pos_payload("P002"), headers=approved)
    approve_via_workflow(client, db, approved, "headcount", "P002")
    occupy(client, approved)
    r = direct_occupy(client, "P002", "E001", "2024-03-01")
    assert r.status_code == 422


def test_leaver_vacates_position_but_position_survives(client, approved):
    occupy(client, approved)
    client.post("/api/v1/employees/E001/lifecycle/leave", json={"actual_last_working_date": "2024-04-30"}, headers=approved)
    after = client.get("/api/v1/positions/P001?as_at=2024-05-01", headers=approved).json()
    assert after["effective_status"] == "vacant" and after["occupants"] == []
    assert client.get("/api/v1/positions/P001?as_at=2024-04-30", headers=approved).json()["occupants"] == ["E001"]


def test_baseline_change_is_versioned_and_needs_reason(client, db, approved):
    body = {"effective_from": "2024-07-01", "reason": "Scope uplift", "baseline": pos_payload(fte="0.5")["baseline"]}
    # approved baselines are protected: direct amendment is refused, a change request is required
    assert client.post("/api/v1/positions/P001/baseline", json=body, headers=approved).status_code == 422
    assert approve_via_workflow(client, db, approved, "headcount", "P001", body)["status"] == "approved"
    old = client.get("/api/v1/positions/P001?as_at=2024-03-01", headers=approved).json()
    new = client.get("/api/v1/positions/P001?as_at=2024-08-01", headers=approved).json()
    assert old["approved_fte"] == "1.000" and new["approved_fte"] == "0.500"
    assert len(client.get("/api/v1/positions/P001/history", headers=approved).json()) == 2
    body["reason"] = ""
    r = client.post("/api/v1/approvals/requests", headers=approved,
                    json={"request_type": "headcount", "subject_id": "P001", "payload": body})
    assert r.status_code == 422


def test_cannot_close_occupied_position(client, approved):
    occupy(client, approved)
    assert direct_status(client, "P001", "closed").status_code == 422


def test_reconciliation_flags_employee_record_mismatch(client, approved):
    # Employee record claims P001 but nobody occupies it.
    body = employee_payload("E003")
    body["assignment"]["position_id"] = "P001"
    client.post("/api/v1/employees", json=body, headers=approved)
    rec = client.get("/api/v1/positions/reconciliation?as_at=2024-03-01", headers=approved).json()
    assert {"employee_id": "E003", "issue": "employee_record_position_not_occupied",
            "claimed": "P001", "occupied": []} in rec["mismatches"]
    assert rec["vacant_positions"] == ["P001"]


def test_permissions(client, db, approved):
    make_user(db, "f@x.com", Role.FINANCE)
    fh = auth(client, "f@x.com")
    assert client.get("/api/v1/positions", headers=fh).status_code == 200
    assert client.post("/api/v1/positions", json=pos_payload("P9"), headers=fh).status_code == 403
    assert client.post("/api/v1/positions/P001/approve", headers=fh).status_code in (404, 405)  # no direct approve
    make_user(db, "v@x.com", Role.VIEWER)
    assert client.get("/api/v1/positions", headers=auth(client, "v@x.com")).status_code == 403


def test_manager_scope_limits_positions(client, db, hr):
    client.post("/api/v1/positions", json=pos_payload("P1", "BU1"), headers=hr)
    client.post("/api/v1/positions", json=pos_payload("P2", "BU2"), headers=hr)
    make_user(db, "m@x.com", Role.SLT, ["BU1"])
    mh = auth(client, "m@x.com")
    ids = [p["position_id"] for p in client.get("/api/v1/positions?as_at=2024-02-01", headers=mh).json()]
    assert ids == ["P1"]
    assert client.get("/api/v1/positions/P2?as_at=2024-02-01", headers=mh).status_code == 404


@pytest.mark.usefixtures("slt_without_pay")
def test_manager_sees_no_pay_band_or_out_of_scope_occupants(client, db, approved):
    occupy(client, approved)
    make_user(db, "m2@x.com", Role.SLT, ["BU2"])
    # P001 is BU1 so out of scope entirely; give manager BU1 and check pay stripped
    make_user(db, "m3@x.com", Role.SLT, ["BU1"])
    d = client.get("/api/v1/positions/P001?as_at=2024-03-01", headers=auth(client, "m3@x.com")).json()
    assert "salary_max" not in d and "approved_cost" not in d
    assert "approved_cost" not in client.get("/api/v1/positions/P001/history", headers=auth(client, "m3@x.com")).json()[0]
    assert client.get("/api/v1/positions/P001?as_at=2024-03-01", headers=auth(client, "m2@x.com")).status_code == 404


def test_position_status_route_is_closed_and_changes_go_through_approval(client, db, approved):
    r = client.post("/api/v1/positions/P001/status", json={"status": "frozen", "reason": "hiring freeze"}, headers=approved)
    assert r.status_code == 409 and "approval" in r.text
    payload = {"status": "frozen", "reason": "hiring freeze"}
    rid = raise_request(client, db, approved, "position_status", "P001", payload)
    assert client.get("/api/v1/positions/P001", headers=approved).json()["status"] == "approved"  # nothing yet
    assert approve_all(client, db, rid)["status"] == "approved"
    assert client.get("/api/v1/positions/P001", headers=approved).json()["status"] == "frozen"
    reopen = {"status": "approved", "reason": "freeze lifted"}
    assert approve_all(client, db, raise_request(client, db, approved, "position_status", "P001", reopen))["status"] == "approved"
    assert client.get("/api/v1/positions/P001", headers=approved).json()["status"] == "approved"


def test_position_status_request_is_refused_up_front_when_invalid(client, db, approved):
    occupy(client, approved)
    _ensure = raise_request  # noqa: F841
    from tests.conftest import _ensure_users
    _ensure_users(client, db)
    r = client.post("/api/v1/approvals/requests", headers=approved, json={
        "request_type": "position_status", "subject_id": "P001", "payload": {"status": "closed", "reason": "x"}})
    assert r.status_code == 422  # cannot close an occupied position
    r = client.post("/api/v1/approvals/requests", headers=approved, json={
        "request_type": "position_status", "subject_id": "P001", "payload": {"status": "frozen"}})
    assert r.status_code == 422  # reason required