import pytest
from app.core.permissions import Role
from tests.conftest import auth, employee_payload, make_user


def test_create_and_fetch_employee(client, hr):
    r = client.post("/api/v1/employees", json=employee_payload(), headers=hr)
    assert r.status_code == 201, r.text
    got = client.get("/api/v1/employees/E001", headers=hr).json()
    assert got["business_unit"] == "BU1" and got["fte"] == "1.000"
    assert got["salary"]["currency_code"] == "GBP"  # original payroll currency preserved


def test_employee_id_unique(client, hr):
    client.post("/api/v1/employees", json=employee_payload(), headers=hr)
    r = client.post("/api/v1/employees", json=employee_payload(), headers=hr)
    assert r.status_code == 422


def test_hierarchy_mismatch_rejected(client, hr):
    body = employee_payload()
    body["assignment"]["division"] = "BU2-D"
    assert client.post("/api/v1/employees", json=body, headers=hr).status_code == 422


def test_as_at_history_survives_changes(client, hr):
    client.post("/api/v1/employees", json=employee_payload(), headers=hr)
    from datetime import date
    from decimal import Decimal

    from app.services import employee_service as svc
    from tests.conftest import _session_of
    db = _session_of(client)  # the HTTP route is closed (approval-governed); history rules are tested on the service
    svc.change_capacity(db, svc.get_employee(db, "E001"), date(2024, 7, 1), Decimal("0.5"), "test")
    db.commit()
    old = client.get("/api/v1/employees/E001?as_at=2024-03-01", headers=hr).json()
    new = client.get("/api/v1/employees/E001?as_at=2024-08-01", headers=hr).json()
    assert old["fte"] == "1.000" and new["fte"] == "0.500"


def test_unknown_employee_before_start_is_404(client, hr):
    client.post("/api/v1/employees", json=employee_payload(), headers=hr)
    assert client.get("/api/v1/employees/E001?as_at=2023-01-01", headers=hr).status_code == 404


def test_leaver_flow(client, hr):
    client.post("/api/v1/employees", json=employee_payload(), headers=hr)
    r = client.post("/api/v1/employees/E001/lifecycle/notice",
                    json={"expected_leave_date": "2024-09-30"}, headers=hr)
    assert r.json()["lifecycle_status"] == "notice"
    client.post("/api/v1/employees/E001/lifecycle/leave",
                json={"actual_last_working_date": "2024-09-30"}, headers=hr)
    assert client.get("/api/v1/employees/E001?as_at=2024-09-30", headers=hr).status_code == 200
    assert client.get("/api/v1/employees/E001?as_at=2024-10-01", headers=hr).status_code == 404  # kept, not deleted
    hist = client.get("/api/v1/employees/E001/history", headers=hr).json()
    assert hist["assignments"][0]["effective_to"] == "2024-10-01"


def test_leaver_before_start_rejected(client, hr):
    client.post("/api/v1/employees", json=employee_payload(), headers=hr)
    r = client.post("/api/v1/employees/E001/lifecycle/leave",
                    json={"actual_last_working_date": "2023-01-01"}, headers=hr)
    assert r.status_code == 422


def test_viewer_cannot_list_employees(client, db):
    make_user(db, "v@x.com", Role.VIEWER)
    assert client.get("/api/v1/employees", headers=auth(client, "v@x.com")).status_code == 403


@pytest.mark.usefixtures("slt_without_pay")
def test_manager_sees_only_scope_and_no_salary(client, db, hr):
    client.post("/api/v1/employees", json=employee_payload("E001", "BU1"), headers=hr)
    client.post("/api/v1/employees", json=employee_payload("E002", "BU2"), headers=hr)
    make_user(db, "m@x.com", Role.SLT, ["BU1"])
    mh = auth(client, "m@x.com")
    items = client.get("/api/v1/employees", headers=mh).json()["items"]
    assert [i["employee_id"] for i in items] == ["E001"]
    assert "salary" not in items[0]
    assert client.get("/api/v1/employees/E002", headers=mh).status_code == 404


def test_finance_can_view_but_not_edit(client, db, hr):
    client.post("/api/v1/employees", json=employee_payload(), headers=hr)
    make_user(db, "f@x.com", Role.FINANCE)
    fh = auth(client, "f@x.com")
    assert client.get("/api/v1/employees/E001", headers=fh).json()["salary"]
    assert client.post("/api/v1/employees", json=employee_payload("E9"), headers=fh).status_code == 403


def test_unauthenticated_rejected(client):
    assert client.get("/api/v1/employees").status_code == 401


def _staff_with_reports(client, hr):
    def emp(eid, **assign):
        p = employee_payload(eid)
        p["assignment"].update(assign)
        assert client.post("/api/v1/employees", json=p, headers=hr).status_code == 201
    emp("L1")
    emp("M1", manager_employee_id="L1")
    emp("W1", manager_employee_id="M1")      # indirect report of L1
    emp("S1", slt_member_employee_id="L1")   # reports via SLT line
    emp("X1", business_unit="BU2", division="BU2-D", department="BU2-DEP")                     # unrelated: another business unit


def test_team_of_lists_direct_and_indirect_reports(client, hr):
    _staff_with_reports(client, hr)
    r = client.get("/api/v1/employees?team_of=L1", headers=hr).json()
    assert {e["employee_id"] for e in r["items"]} == {"M1", "W1", "S1"} and r["total"] == 3
    assert {e["employee_id"] for e in client.get("/api/v1/employees?team_of=M1", headers=hr).json()["items"]} == {"W1"}
    assert client.get("/api/v1/employees?team_of=NOPE", headers=hr).status_code == 404


def test_everyone_reports_upwards_through_slt_and_exco_by_default(client, hr):
    """A new joiner who is given no reporting line gets their department's SLT member and their unit's ExCo member."""
    def add(eid, **assign):
        p = employee_payload(eid)
        p["assignment"].update(assign)
        assert client.post("/api/v1/employees", json=p, headers=hr).status_code == 201
    add("CEO1", business_unit="BU2", division="BU2-D", department="BU2-DEP")
    add("EX1", manager_employee_id="CEO1")
    add("S1", exco_employee_id="EX1", manager_employee_id="EX1", slt_member_employee_id=None)
    add("S2", exco_employee_id="EX1", slt_member_employee_id="S1", manager_employee_id="S1")
    add("NEW1")
    row = client.get("/api/v1/employees?q=NEW1", headers=hr).json()["items"][0]
    assert row["manager_id"] == "S1" and row["slt_member_id"] == "S1" and row["exco_id"] == "EX1"


def test_chief_roles_are_left_out_of_the_register_when_hidden(client, hr, monkeypatch):
    from app.core.config import get_settings
    p = employee_payload("CH1")
    p["assignment"]["job_title"] = "Chief Financial Officer"
    client.post("/api/v1/employees", json=p, headers=hr)
    client.post("/api/v1/employees", json=employee_payload("E7"), headers=hr)
    ids = lambda: {i["employee_id"] for i in client.get("/api/v1/employees", headers=hr).json()["items"]}  # noqa: E731
    assert ids() == {"E7"}
    monkeypatch.setattr(get_settings(), "hide_chief_roles", False)
    assert ids() == {"CH1", "E7"}


def test_dashboard_is_cached_until_data_changes(client, hr):
    from app.core import result_cache
    result_cache.clear()
    client.post("/api/v1/employees", json=employee_payload("E1"), headers=hr)
    n = lambda: client.get("/api/v1/dashboard/executive", headers=hr).json()["workforce"]["headcount"]  # noqa: E731
    assert n() == 1 and n() == 1  # second call served from the cache
    client.post("/api/v1/employees", json=employee_payload("E2"), headers=hr)
    assert n() == 2  # a change invalidates it
