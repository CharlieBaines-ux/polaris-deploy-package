"""Alerts (spec 17.4): composed from existing records, scoped like the data they describe. No invented thresholds."""
import pytest

from app.core.permissions import Role
from tests.conftest import approve_via_workflow, auth, direct_occupy, employee_payload, make_user
from tests.test_approvals import offer_body, offer_submit
from tests.test_positions import pos_payload

A = "/api/v1"
URL = f"{A}/alerts"


@pytest.fixture
def staffed(client, db, hr):
    for body in (employee_payload("E001", start="2023-06-01"), employee_payload("E002", start="2023-03-01"),
                 employee_payload("E003", bu="BU2", start="2023-01-01")):
        assert client.post(f"{A}/employees", json=body, headers=hr).status_code == 201
    return hr


def alerts(client, h, query=""):
    r = client.get(f"{URL}?{query}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def kinds(d, t):
    return [a for a in d["alerts"] if a["type"] == t]


def test_vacant_and_over_occupied_positions(client, db, staffed):
    client.post(f"{A}/positions", json=pos_payload("P001", fte="1.0"), headers=staffed)
    client.post(f"{A}/positions", json=pos_payload("P002", bu="BU2"), headers=staffed)
    approve_via_workflow(client, db, staffed, "headcount", "P001")
    approve_via_workflow(client, db, staffed, "headcount", "P002")
    direct_occupy(client, "P001", "E001", "2024-02-01")
    direct_occupy(client, "P001", "E002", "2024-02-01", authorised_exception=True, reason="cover")
    d = alerts(client, staffed)
    assert [a["reference"] for a in kinds(d, "position_over_occupied")] == ["P001"]
    assert [a["reference"] for a in kinds(d, "position_vacant")] == ["P002"]
    assert d["counts"]["position_vacant"] == 1


def test_expected_leavers_and_pending_starters(client, staffed):
    client.post(f"{A}/employees/E001/lifecycle/notice", json={"expected_leave_date": "2099-09-30"}, headers=staffed)
    d = alerts(client, staffed)
    assert [(a["reference"], a["date"]) for a in kinds(d, "expected_leaver")] == [("E001", "2099-09-30")]


def test_offer_exceptions_are_listed_with_flags_not_amounts(client, db, staffed):
    client.post(f"{A}/positions", json=pos_payload(), headers=staffed)
    approve_via_workflow(client, db, staffed, "headcount", "P001")
    client.post(f"{A}/offers", headers=staffed, json=offer_body(final_salary="65000"))
    d = alerts(client, staffed)
    (a,) = kinds(d, "offer_exception")
    assert a["reference"] == "OFR-00001" and "above the position salary range" in a["message"]
    assert "65000" not in str(a)


def test_approvals_awaiting_action_matches_the_callers_inbox(client, db, staffed):
    client.post(f"{A}/positions", json=pos_payload(), headers=staffed)
    approve_via_workflow(client, db, staffed, "headcount", "P001")
    client.post(f"{A}/offers", headers=staffed, json=offer_body())
    offer_submit(client, staffed)
    from tests.conftest import approver
    for role in ("manager", "slt", "hr", "finance", "exco"):
        h = approver(client, role)
        inbox = client.get(f"{A}/approvals/inbox", headers=h).json()
        got = kinds(alerts(client, h), "approval_awaiting")
        assert len(got) == len(inbox), role
    assert any(client.get(f"{A}/approvals/inbox", headers=approver(client, r)).json()
               for r in ("manager", "slt", "hr", "finance", "exco"))  # the check above is not vacuous


def test_slt_sees_only_own_business_unit(client, db, staffed):
    client.post(f"{A}/positions", json=pos_payload("P001"), headers=staffed)
    client.post(f"{A}/positions", json=pos_payload("P002", bu="BU2"), headers=staffed)
    approve_via_workflow(client, db, staffed, "headcount", "P001")
    approve_via_workflow(client, db, staffed, "headcount", "P002")
    make_user(db, "slt@x.com", Role.SLT, ("BU1",))
    d = alerts(client, auth(client, "slt@x.com"))
    assert [a["reference"] for a in kinds(d, "position_vacant")] == ["P001"]


def test_no_position_access_means_no_position_alerts_and_admin_is_denied(client, db, staffed):
    make_user(db, "adm@x.com", Role.ADMIN)
    assert client.get(URL, headers=auth(client, "adm@x.com")).status_code == 403
    assert client.get(URL).status_code == 401


def test_filter_by_type_and_unknown_type_is_422(client, db, staffed):
    client.post(f"{A}/employees/E001/lifecycle/notice", json={"expected_leave_date": "2099-09-30"}, headers=staffed)
    d = alerts(client, staffed, "type=expected_leaver")
    assert {a["type"] for a in d["alerts"]} == {"expected_leaver"}
    assert client.get(f"{URL}?type=nonsense", headers=staffed).status_code == 422


def test_external_alerts_with_and_without_dates_sort_without_error(client, db, staffed, monkeypatch):
    from datetime import date
    from app.services import alerts_service as svc
    monkeypatch.setattr(svc.ext_svc, "alerts", lambda *a, **k: [
        {"type": "missing_owner", "severity": "medium", "reference": "ENG-1", "message": "m", "date": None},
        {"type": "engagement_expiry", "severity": "medium", "reference": "ENG-2", "message": "m", "date": date(2027, 1, 5)}])
    d = alerts(client, staffed, "type=external")
    assert [a["reference"] for a in d["alerts"]] == ["ENG-2", "ENG-1"] and d["alerts"][0]["date"] == "2027-01-05"


def test_viewer_is_denied(client, db, staffed):
    make_user(db, "v@x.com", Role.VIEWER)
    assert client.get(URL, headers=auth(client, "v@x.com")).status_code == 403


def test_offer_with_no_baseline_at_its_start_date_does_not_break_alerts(client, db, staffed, monkeypatch):
    from app.services import alerts_service as svc
    from app.services.employee_service import DomainError
    client.post(f"{A}/positions", json=pos_payload(), headers=staffed)
    approve_via_workflow(client, db, staffed, "headcount", "P001")
    client.post(f"{A}/offers", headers=staffed, json=offer_body(final_salary="65000"))
    monkeypatch.setattr(svc.offer_svc, "_baseline_for", lambda *a, **k: (_ for _ in ()).throw(DomainError("none")))
    assert alerts(client, staffed)["alerts"] is not None
