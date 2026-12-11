import pytest

from app.core.permissions import Role
from tests.conftest import direct_occupy, approve_all, approve_via_workflow, auth, employee_payload, make_user
from tests.test_positions import pos_payload

A = "/api/v1"
M = f"{A}/movements"
POLICY = {"steps": [{"step_key": "hr", "name": "HR review", "approver_role": "hr", "condition": None}]}


@pytest.fixture
def staffed(client, db, hr):
    """E001 occupies P001 (1.0 FTE) from 2024-02-01; P002 is approved and vacant."""
    for pid in ("P001", "P002"):
        client.post(f"{A}/positions", json=pos_payload(pid), headers=hr)
        approve_via_workflow(client, db, hr, "headcount", pid)
    client.post(f"{A}/employees", json=employee_payload("E001"), headers=hr)
    direct_occupy(client, "P001", "E001", "2024-02-01")
    return hr


def govern(client, db, policy=POLICY):
    make_user(db, "cfg@x.com", Role.ADMIN)
    r = client.put(f"{A}/approvals/policies/movement", json=policy, headers=auth(client, "cfg@x.com"))
    assert r.status_code == 200, r.text


def raise_move(client, h, kind, change, eff="2024-07-01", emp="E001"):
    r = client.post(M, headers=h, json={"employee_id": emp, "kind": kind, "effective_from": eff,
                                        "reason": "annual review", "change": change})
    assert r.status_code == 201, r.text
    return r.json()["movement_ref"]


def submit_and_approve(client, db, h, ref):
    r = client.post(f"{M}/{ref}/submit", headers=h)
    assert r.status_code == 201, r.text
    return approve_all(client, db, r.json()["approval_request_id"])


def emp(client, h, as_at):
    return client.get(f"{A}/employees/E001?as_at={as_at}", headers=h).json()


def test_direct_routes_are_closed_even_without_a_policy_and_movements_cannot_be_submitted(client, db, staffed):
    from app.models import ApprovalPolicy
    db.query(ApprovalPolicy).filter(ApprovalPolicy.request_type == "movement").update({"is_active": False})
    db.commit()
    ref = raise_move(client, staffed, "assignment", {"grade": "G6"})
    r = client.post(f"{M}/{ref}/submit", headers=staffed)
    assert r.status_code == 422 and "policy" in r.text
    direct = client.post(f"{A}/employees/E001/capacity", headers=staffed,
                         json={"effective_from": "2024-07-01", "fte": "0.8", "reason": "x"})
    assert direct.status_code == 409


def test_a_configured_policy_closes_the_direct_routes(client, db, staffed):
    govern(client, db)
    for path, body in (("capacity", {"effective_from": "2024-07-01", "fte": "0.8"}),
                       ("compensation", {"effective_from": "2024-07-01",
                                         "compensation": {"base_salary": "60000", "currency_code": "GBP"}})):
        r = client.post(f"{A}/employees/E001/{path}", headers=staffed, json=body)
        assert r.status_code == 409 and "movement" in r.text


def test_assignment_movement_applies_only_on_approval_and_keeps_history(client, db, staffed):
    govern(client, db)
    ref = raise_move(client, staffed, "assignment", {"grade": "G6", "job_title": "Senior Analyst"})
    assert emp(client, staffed, "2024-07-02")["grade"] == "G5"  # nothing changes before approval
    assert submit_and_approve(client, db, staffed, ref)["status"] == "approved"
    after = emp(client, staffed, "2024-07-02")
    assert (after["grade"], after["job_title"]) == ("G6", "Senior Analyst")
    assert emp(client, staffed, "2024-06-30")["grade"] == "G5"  # effective-dated
    assert client.get(f"{M}/{ref}", headers=staffed).json()["status"] == "applied"


def test_rejected_movement_changes_nothing(client, db, staffed):
    govern(client, db)
    ref = raise_move(client, staffed, "assignment", {"grade": "G7"})
    rid = client.post(f"{M}/{ref}/submit", headers=staffed).json()["approval_request_id"]
    make_user(db, "hr-approver@x.com", Role.HR)
    r = client.post(f"{A}/approvals/requests/{rid}/decide", headers=auth(client, "hr-approver@x.com"),
                    json={"decision": "reject", "comment": "no"})
    assert r.status_code == 200, r.text
    assert emp(client, staffed, "2024-07-02")["grade"] == "G5"
    assert client.get(f"{M}/{ref}", headers=staffed).json()["status"] == "rejected"


def test_salary_movement_needs_compensation_rights_and_routes_by_condition(client, db, staffed):
    govern(client, db, {"steps": [
        POLICY["steps"][0],
        {"step_key": "finance", "name": "Finance (large rise)", "approver_role": "finance",
         "condition": {"field": "salary_change_pct", "op": ">", "value": "10"}}]})
    small = raise_move(client, staffed, "compensation", {"base_salary": "52000", "currency_code": "GBP"})  # +4%
    big = raise_move(client, staffed, "compensation", {"base_salary": "60000", "currency_code": "GBP"}, eff="2024-09-01")
    for ref, expect in ((small, ["hr"]), (big, ["hr", "finance"])):
        rid = client.post(f"{M}/{ref}/submit", headers=staffed).json()["approval_request_id"]
        steps = client.get(f"{A}/approvals/requests/{rid}", headers=staffed).json()["steps"]
        assert [s["role"] for s in steps if s["status"] != "skipped"] == expect
    make_user(db, "slt@x.com", Role.SLT, ("BU1",))
    h = auth(client, "slt@x.com")
    assert client.post(M, headers=h, json={"employee_id": "E001", "kind": "compensation", "effective_from": "2024-07-01",
                                           "reason": "x", "change": {"base_salary": "1", "currency_code": "GBP"}}).status_code == 403


def test_fte_movement_resizes_position_occupancy(client, db, staffed):
    govern(client, db)
    ref = raise_move(client, staffed, "capacity", {"fte": "0.5"})
    submit_and_approve(client, db, staffed, ref)
    assert emp(client, staffed, "2024-07-02")["fte"] == "0.500"
    p = client.get(f"{A}/positions/P001?as_at=2024-07-02", headers=staffed).json()
    assert p["occupied_fte"] == "0.500" and p["vacant_fte"] == "0.500"
    assert client.get(f"{A}/positions/P001?as_at=2024-06-30", headers=staffed).json()["occupied_fte"] == "1.000"


def test_position_movement_moves_the_seat(client, db, staffed):
    govern(client, db)
    ref = raise_move(client, staffed, "assignment", {"position_id": "P002"})
    submit_and_approve(client, db, staffed, ref)
    assert emp(client, staffed, "2024-07-02")["position_id"] == "P002"
    assert client.get(f"{A}/positions/P001?as_at=2024-07-02", headers=staffed).json()["effective_status"] == "vacant"
    assert client.get(f"{A}/positions/P002?as_at=2024-07-02", headers=staffed).json()["occupants"] == ["E001"]


def test_invalid_movements_are_refused_up_front(client, staffed):
    bad_date = client.post(M, headers=staffed, json={"employee_id": "E001", "kind": "capacity", "effective_from": "2023-01-01",
                                                     "reason": "x", "change": {"fte": "0.5"}})
    assert bad_date.status_code == 422  # before they started
    assert client.post(M, headers=staffed, json={"employee_id": "NOPE", "kind": "capacity", "effective_from": "2024-07-01",
                                                 "reason": "x", "change": {"fte": "0.5"}}).status_code == 404
    assert client.post(M, headers=staffed, json={"employee_id": "E001", "kind": "assignment", "effective_from": "2024-07-01",
                                                 "reason": "x", "change": {"department": "NOPE"}}).status_code == 422
    assert client.post(M, headers=staffed, json={"employee_id": "E001", "kind": "assignment", "effective_from": "2024-07-01",
                                                 "reason": "x", "change": {"salary": "1"}}).status_code == 422  # unknown field


# ---- leavers: position outcome and replacement ----
def leave(client, h, **over):
    return client.post(f"{A}/employees/E001/lifecycle/leave", headers=h,
                       json={"actual_last_working_date": "2024-08-31", **over})


def test_default_leaver_outcome_leaves_the_position_vacant(client, staffed):
    assert leave(client, staffed).status_code == 200
    p = client.get(f"{A}/positions/P001?as_at=2024-09-02", headers=staffed).json()
    assert p["status"] == "approved" and p["effective_status"] == "vacant"


@pytest.mark.parametrize("outcome", ["frozen", "closed"])
def test_leaver_cannot_freeze_or_close_the_position_directly(client, staffed, outcome):
    r = leave(client, staffed, position_outcome=outcome, outcome_reason="restructure")
    assert r.status_code == 422 and "position_status" in r.text
    assert client.get(f"{A}/employees/E001?as_at=2024-08-01", headers=staffed).status_code == 200
    p = client.get(f"{A}/positions/P001?as_at=2024-02-02", headers=staffed).json()
    assert p["status"] == "approved" and p["effective_status"] == "occupied"  # nothing was recorded


def test_replacement_request_opens_a_vacancy_for_the_leavers_seat(client, staffed):
    r = leave(client, staffed, replacement_request=True)
    ref = r.json()["replacement_vacancy_ref"]  # earlier refs went to vacancies opened when the roles were approved
    assert r.status_code == 200 and ref
    v = client.get(f"{A}/recruitment/vacancies/{ref}", headers=staffed).json()
    assert v["position_id"] == "P001" and v["replacement_for"] == "E001" and v["fte"] == "1.000"


def test_movement_to_an_unapproved_position_is_refused_up_front(client, staffed):
    client.post(f"{A}/positions", json=pos_payload("P003"), headers=staffed)  # proposed only
    r = client.post(M, headers=staffed, json={"employee_id": "E001", "kind": "assignment", "effective_from": "2024-07-01",
                                              "reason": "x", "change": {"position_id": "P003"}})
    assert r.status_code == 422
    assert client.post(M, headers=staffed, json={"employee_id": "E001", "kind": "assignment", "effective_from": "2024-07-01",
                                                 "reason": "x", "change": {"position_id": "NOPE"}}).status_code == 404


def test_applied_movement_is_audited_without_pay_for_admin(client, db, staffed):
    govern(client, db)
    ref = raise_move(client, staffed, "compensation", {"base_salary": "54321", "currency_code": "GBP"})
    submit_and_approve(client, db, staffed, ref)
    text = client.get(f"{A}/admin/audit", headers=auth(client, "cfg@x.com")).text
    assert '"applied"' in text and "54321" not in text


def decide(client, db, rid, decision="approve", email="hr-d@x.com", role=Role.HR):
    from sqlalchemy import select

    from app.models import User

    if not db.scalars(select(User).where(User.email == email)).first():
        make_user(db, email, role)
    return client.post(f"{A}/approvals/requests/{rid}/decide", headers=auth(client, email),
                       json={"decision": decision, "comment": "ok"})


def test_stale_movement_is_refused_when_the_record_moved_on(client, db, staffed):
    govern(client, db)
    stale = raise_move(client, staffed, "compensation", {"base_salary": "52000", "currency_code": "GBP"})
    fresh = raise_move(client, staffed, "compensation", {"base_salary": "60000", "currency_code": "GBP"})
    rid_stale = client.post(f"{M}/{stale}/submit", headers=staffed).json()["approval_request_id"]
    submit_and_approve(client, db, staffed, fresh)
    r = decide(client, db, rid_stale)
    assert r.status_code == 422 and "changed" in r.text
    assert emp(client, staffed, "2024-07-02")["salary"]["base_salary"] == "60000.00"


def test_cancelling_an_old_returned_request_does_not_cancel_the_resubmitted_movement(client, db, staffed):
    govern(client, db)
    ref = raise_move(client, staffed, "assignment", {"grade": "G6"})
    old = client.post(f"{M}/{ref}/submit", headers=staffed).json()["approval_request_id"]
    assert decide(client, db, old, "return").status_code == 200
    new = client.post(f"{M}/{ref}/submit", headers=staffed).json()["approval_request_id"]
    client.post(f"{A}/approvals/requests/{old}/cancel", headers=staffed, json={"comment": "x"})
    assert client.get(f"{M}/{ref}", headers=staffed).json()["status"] == "pending_approval"
    assert decide(client, db, new).status_code == 200
    assert emp(client, staffed, "2024-07-02")["grade"] == "G6"


def test_first_ever_salary_routes_to_the_strictest_step(client, db, staffed):
    govern(client, db, {"steps": [POLICY["steps"][0], {"step_key": "finance", "name": "Finance", "approver_role": "finance",
                                                       "condition": {"field": "salary_change_pct", "op": ">", "value": "10"}}]})
    client.post(f"{A}/employees", headers=staffed, json={**employee_payload("E050"), "compensation": None})
    ref = raise_move(client, staffed, "compensation", {"base_salary": "250000", "currency_code": "GBP"}, emp="E050")
    rid = client.post(f"{M}/{ref}/submit", headers=staffed).json()["approval_request_id"]
    roles = [s["role"] for s in client.get(f"{A}/approvals/requests/{rid}", headers=staffed).json()["steps"]
             if s["status"] != "skipped"]
    assert roles == ["hr", "finance"]


def test_same_day_seat_move_and_double_leave(client, db, staffed):
    govern(client, db)
    ref = raise_move(client, staffed, "assignment", {"position_id": "P002"}, eff="2024-02-01")  # seat began that day
    submit_and_approve(client, db, staffed, ref)
    assert client.get(f"{A}/positions/P002?as_at=2024-02-02", headers=staffed).json()["occupants"] == ["E001"]
    assert client.get(f"{A}/positions/P001?as_at=2024-02-02", headers=staffed).json()["effective_status"] == "vacant"
    assert leave(client, staffed).status_code == 200
    assert leave(client, staffed, actual_last_working_date="2024-08-15").status_code == 422


def test_seat_routes_close_once_governed_and_creator_cannot_approve(client, db, staffed):
    govern(client, db)
    r = client.post(f"{A}/positions/P002/occupants", headers=staffed,
                    json={"employee_id": "E001", "effective_from": "2024-07-01", "fte": "1.0"})
    assert r.status_code == 409
    assert client.post(f"{A}/positions/P001/vacate", headers=staffed,
                       json={"employee_id": "E001", "effective_to": "2024-07-01"}).status_code == 409
    make_user(db, "hr-b@x.com", Role.HR)
    ref = raise_move(client, staffed, "assignment", {"grade": "G6"})  # drafted by the fixture HR user
    rid = client.post(f"{M}/{ref}/submit", headers=auth(client, "hr-b@x.com")).json()["approval_request_id"]
    mine = decide(client, db, rid, email="hr@x.com")  # the drafter, who is not the requester
    assert mine.status_code == 422 and "drafted" in mine.text


def test_a_policy_with_only_conditional_steps_is_refused(client, db):
    make_user(db, "cfg@x.com", Role.ADMIN)
    bad = {"steps": [{"step_key": "f", "name": "F", "approver_role": "finance",
                      "condition": {"field": "salary_change_pct", "op": ">", "value": "10"}}]}
    assert client.put(f"{A}/approvals/policies/movement", json=bad, headers=auth(client, "cfg@x.com")).status_code == 422
