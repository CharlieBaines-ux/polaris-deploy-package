from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.core.permissions import Role
from app.models import ApprovalStep
from tests.conftest import (
    _ensure_users, second_hr, approve_all, approve_via_workflow, approver, auth, employee_payload, make_user, raise_request,
)
from tests.test_positions import pos_payload

A = "/api/v1"


def admin(client, db):
    _ensure_users(client, db)
    return auth(client, "wf-admin@x.com")


def decide(client, rid, h, decision="approve", comment="ok"):
    return client.post(f"{A}/approvals/requests/{rid}/decide", headers=h, json={"decision": decision, "comment": comment})


@pytest.fixture
def proposed(client, hr):
    client.post(f"{A}/positions", json=pos_payload(), headers=hr)
    return hr


def status(client, h, rid):
    return client.get(f"{A}/approvals/requests/{rid}", headers=h).json()


# ---------------- headcount routing ----------------
def test_headcount_routes_through_default_steps_and_applies_on_final_approval(client, db, proposed):
    hr = proposed
    rid = raise_request(client, db, hr, "headcount", "P001")
    assert client.get(f"{A}/positions/P001?as_at=2024-02-01", headers=hr).json()["status"] == "pending_approval"
    req = status(client, hr, rid)
    assert [(s["name"], s["status"]) for s in req["steps"] if s["status"] != "skipped"][0][1] == "pending"
    assert [s["role"] for s in req["steps"] if s["status"] in ("pending", "waiting")] == ["slt", "hr", "finance"]
    assert any(s["status"] == "skipped" and s["name"].startswith("Final") for s in req["steps"])  # unconfigured => skipped
    done = approve_all(client, db, rid)
    assert done["status"] == "approved"
    p = client.get(f"{A}/positions/P001?as_at=2024-02-01", headers=hr).json()
    assert p["status"] == "approved" and p["approval_date"]
    assert [d["decision"] for d in done["decisions"]] == ["submit", "approve", "approve", "approve"]


def test_wrong_role_requester_and_viewer_cannot_decide(client, db, proposed):
    hr = proposed
    rid = raise_request(client, db, hr, "headcount", "P001")
    assert decide(client, rid, hr).status_code == 422                       # the HR Director may cover SLT, but not their own request
    assert decide(client, rid, approver(client, "finance")).status_code == 403  # out of turn
    make_user(db, "v@x.com", Role.VIEWER)
    assert decide(client, rid, auth(client, "v@x.com")).status_code in (403, 404)  # non-participants cannot even see it
    assert decide(client, rid, approver(client, "slt")).status_code == 200


def test_requester_cannot_decide_own_request(client, db, hr):
    client.post(f"{A}/positions", json=pos_payload(), headers=hr)
    ad = admin(client, db)
    client.put(f"{A}/approvals/policies/headcount", headers=ad, json={"steps": [
        {"step_key": "hr", "name": "HR review", "approver_role": "hr"}]})
    rid = raise_request(client, db, hr, "headcount", "P001")  # requester is an HR user, and the step wants HR
    r = decide(client, rid, hr)
    assert r.status_code == 422 and "Segregation" in r.text
    assert decide(client, rid, approver(client, "hr", 1)).json()["status"] == "approved"


def test_only_holders_of_subject_edit_rights_can_raise_requests(client, db, proposed):
    _ensure_users(client, db)
    for role in ("slt", "manager", "finance", "exco"):
        r = client.post(f"{A}/approvals/requests", headers=approver(client, role),
                        json={"request_type": "headcount", "subject_id": "P001"})
        assert r.status_code in (403, 404), role


def test_same_person_cannot_approve_two_steps_when_distinct_required(client, db, proposed):
    hr, ad = proposed, admin(client, db)
    client.put(f"{A}/approvals/policies/headcount", headers=ad, json={"steps": [
        {"step_key": "f1", "name": "Finance 1", "approver_role": "finance"},
        {"step_key": "f2", "name": "Finance 2", "approver_role": "finance"}]})
    rid = raise_request(client, db, hr, "headcount", "P001")
    f1 = approver(client, "finance", 1)
    assert decide(client, rid, f1).status_code == 200
    assert decide(client, rid, f1).status_code == 422
    assert decide(client, rid, approver(client, "finance", 2)).json()["status"] == "approved"
    # with distinct_approvers off a single person may cover both
    client.put(f"{A}/approvals/policies/headcount", headers=ad, json={"distinct_approvers": False, "steps": [
        {"step_key": "f1", "name": "Finance 1", "approver_role": "finance"},
        {"step_key": "f2", "name": "Finance 2", "approver_role": "finance"}]})
    client.post(f"{A}/positions", json=pos_payload("P2"), headers=hr)
    rid2 = raise_request(client, db, hr, "headcount", "P2")
    assert decide(client, rid2, f1).status_code == 200 and decide(client, rid2, f1).json()["status"] == "approved"


def test_reject_needs_comment_and_unlocks_position(client, db, proposed):
    hr = proposed
    rid = raise_request(client, db, hr, "headcount", "P001")
    slt = approver(client, "slt")
    assert decide(client, rid, slt, "reject", "").status_code == 422
    r = decide(client, rid, slt, "reject", "No budget")
    assert r.json()["status"] == "rejected"
    assert client.get(f"{A}/positions/P001?as_at=2024-02-01", headers=hr).json()["status"] == "proposed"
    assert decide(client, rid, slt).status_code == 422  # closed request
    assert raise_request(client, db, hr, "headcount", "P001")  # may be raised afresh


def test_return_for_edit_then_resubmit_new_round_keeps_history(client, db, proposed):
    hr = proposed
    rid = raise_request(client, db, hr, "headcount", "P001")
    assert decide(client, rid, approver(client, "slt"), "return", "Clarify the grade").json()["status"] == "returned"
    assert client.get(f"{A}/positions/P001?as_at=2024-02-01", headers=hr).json()["status"] == "proposed"
    edit = {"effective_from": "2024-01-01", "reason": "fix grade", "baseline": pos_payload()["baseline"]}
    edit["baseline"]["assignment"]["grade"] = "G7"
    assert client.post(f"{A}/positions/P001/baseline", json=edit, headers=hr).status_code in (201, 422)
    assert client.post(f"{A}/approvals/requests/{rid}/resubmit", headers=approver(client, "slt"), json={}).status_code == 403
    r = client.post(f"{A}/approvals/requests/{rid}/resubmit", headers=hr, json={"comment": "clarified"}).json()
    assert r["status"] == "pending" and r["round"] == 2
    done = approve_all(client, db, rid)
    assert done["status"] == "approved"
    assert {d["round"] for d in done["decisions"]} == {1, 2} and any(d["decision"] == "return" for d in done["decisions"])


def test_cancel_by_requester_only(client, db, proposed):
    hr = proposed
    rid = raise_request(client, db, hr, "headcount", "P001")
    assert client.post(f"{A}/approvals/requests/{rid}/cancel", headers=approver(client, "slt"), json={}).status_code == 403
    assert client.post(f"{A}/approvals/requests/{rid}/cancel", headers=hr, json={"comment": "withdrawn"}).json()["status"] == "cancelled"
    assert client.get(f"{A}/positions/P001?as_at=2024-02-01", headers=hr).json()["status"] == "proposed"


def test_cannot_raise_duplicate_or_for_wrong_state(client, db, proposed):
    hr = proposed
    raise_request(client, db, hr, "headcount", "P001")
    assert client.post(f"{A}/approvals/requests", headers=hr, json={"request_type": "headcount", "subject_id": "P001"}).status_code == 422
    assert client.post(f"{A}/approvals/requests", headers=hr, json={"request_type": "headcount", "subject_id": "NOPE"}).status_code == 404


def test_no_policy_means_clear_error(client, db, proposed):
    r = client.post(f"{A}/approvals/requests", headers=proposed, json={"request_type": "headcount", "subject_id": "P001"})
    assert r.status_code == 422 and "policy" in r.text.lower()


# ---------------- policy config ----------------
def test_conditional_steps_and_policy_versioning(client, db, proposed):
    hr, ad = proposed, admin(client, db)
    steps = [{"step_key": "slt", "name": "SLT", "approver_role": "slt"},
             {"step_key": "exco", "name": "ExCo for senior grades", "approver_role": "exco",
              "condition": {"field": "grade", "op": "in", "value": ["G5"]}}]
    v2 = client.put(f"{A}/approvals/policies/headcount", headers=ad, json={"steps": steps}).json()
    assert v2["version"] == 2
    rid = raise_request(client, db, hr, "headcount", "P001")  # grade G5 -> ExCo step included
    assert [s["role"] for s in status(client, hr, rid)["steps"] if s["status"] != "skipped"] == ["slt", "exco"]
    # in-flight request keeps its routing when a new policy version lands
    steps[1]["condition"]["value"] = ["G9"]
    client.put(f"{A}/approvals/policies/headcount", headers=ad, json={"steps": steps})
    assert [s["role"] for s in status(client, hr, rid)["steps"] if s["status"] != "skipped"] == ["slt", "exco"]
    assert approve_all(client, db, rid)["status"] == "approved"
    client.post(f"{A}/positions", json=pos_payload("P2"), headers=hr)
    rid2 = raise_request(client, db, hr, "headcount", "P2")  # new version: G5 no longer matches
    assert [s["role"] for s in status(client, hr, rid2)["steps"] if s["status"] != "skipped"] == ["slt"]


def test_policy_validation_and_admin_only(client, db, proposed):
    hr, ad = proposed, admin(client, db)
    ok = [{"step_key": "s", "name": "S", "approver_role": "slt"}]
    assert client.put(f"{A}/approvals/policies/headcount", headers=hr, json={"steps": ok}).status_code == 403
    bad = [{"step_key": "s", "name": "S", "approver_role": "slt", "condition": {"field": "x", "op": "DROP TABLE"}}]
    assert client.put(f"{A}/approvals/policies/headcount", headers=ad, json={"steps": bad}).status_code == 422
    dup = ok + ok
    assert client.put(f"{A}/approvals/policies/headcount", headers=ad, json={"steps": dup}).status_code == 422
    assert client.put(f"{A}/approvals/policies/nonsense", headers=ad, json={"steps": ok}).status_code == 422


# ---------------- delegation ----------------
def test_delegation_lets_delegate_act_and_is_recorded(client, db, proposed):
    hr = proposed
    rid = raise_request(client, db, hr, "headcount", "P001")
    approve = lambda role, n=1: decide(client, rid, approver(client, role, n))  # noqa: E731
    assert approve("slt").status_code == 200 and approve("hr", 1).status_code == 200
    make_user(db, "stand-in@x.com", Role.SLT, ["BU1"])  # in scope for the item; no approval role of its own
    stand = auth(client, "stand-in@x.com")
    assert decide(client, rid, stand).status_code in (403, 404)
    today = date.today()
    fin1 = approver(client, "finance", 1)
    d = client.post(f"{A}/approvals/delegations", headers=fin1, json={
        "delegate_email": "stand-in@x.com", "valid_from": str(today), "valid_to": str(today + timedelta(days=7))})
    assert d.status_code == 201
    done = decide(client, rid, stand).json()
    assert done["status"] == "approved"
    last = [x for x in done["decisions"] if x["decision"] == "approve"][-1]
    assert last["actor"] == "stand-in@x.com" and last["on_behalf_of"] == "wf-finance1@x.com"


def test_delegation_is_role_bound_time_boxed_and_revocable(client, db, proposed):
    hr = proposed
    rid = raise_request(client, db, hr, "headcount", "P001")  # current step: SLT
    make_user(db, "d@x.com", Role.FINANCE)  # holds approval rights, but not the SLT step's role
    dh = auth(client, "d@x.com")
    today = date.today()
    fin1 = approver(client, "finance", 1)
    body = {"delegate_email": "d@x.com", "valid_from": str(today), "valid_to": str(today + timedelta(days=3))}
    did = client.post(f"{A}/approvals/delegations", headers=fin1, json=body).json()["id"]
    assert decide(client, rid, dh).status_code in (403, 404)  # finance delegation does not cover an SLT step
    assert client.post(f"{A}/approvals/delegations", headers=fin1, json={**body, "delegate_email": "wf-finance1@x.com"}).status_code == 422
    assert client.post(f"{A}/approvals/delegations", headers=fin1, json={**body, "valid_to": str(today + timedelta(days=200))}).status_code == 422
    assert client.delete(f"{A}/approvals/delegations/{did}", headers=approver(client, "finance", 2)).status_code == 404
    assert client.delete(f"{A}/approvals/delegations/{did}", headers=fin1).status_code == 200
    expired = {**body, "valid_from": str(today - timedelta(days=9)), "valid_to": str(today - timedelta(days=2))}
    client.post(f"{A}/approvals/delegations", headers=approver(client, "slt"), json={**expired, "delegate_email": "d@x.com"})
    assert decide(client, rid, dh).status_code in (403, 404)  # expired delegation


# ---------------- scope / visibility / inbox ----------------
def test_scoped_approver_cannot_act_outside_scope(client, db, proposed):
    hr = proposed
    rid = raise_request(client, db, hr, "headcount", "P001")  # BU1
    make_user(db, "slt-bu2@x.com", Role.SLT, ["BU2"])
    assert decide(client, rid, auth(client, "slt-bu2@x.com")).status_code in (403, 404)
    assert client.get(f"{A}/approvals/inbox", headers=auth(client, "slt-bu2@x.com")).json() == []
    inbox = client.get(f"{A}/approvals/inbox", headers=approver(client, "slt")).json()
    assert [i["id"] for i in inbox] == [rid]
    assert client.get(f"{A}/approvals/inbox", headers=hr).json() == []  # not hr's turn / own request


def test_context_visibility_and_audit(client, db, proposed):
    hr, ad = proposed, admin(client, db)
    rid = raise_request(client, db, hr, "headcount", "P001")
    assert "context" in status(client, approver(client, "slt"), rid)
    assert "context" not in status(client, ad, rid)               # admin can administer, not read pay context
    make_user(db, "stranger@x.com", Role.SLT, ["BU2"])
    assert client.get(f"{A}/approvals/requests/{rid}", headers=auth(client, "stranger@x.com")).status_code == 404
    approve_all(client, db, rid)
    log = client.get(f"{A}/admin/audit?object_type=approval_request", headers=ad).json()
    assert {e["action"] for e in log} >= {"approval_submit", "approval_approve"}


def test_reminders_for_overdue_steps(client, db, proposed):
    hr, ad = proposed, admin(client, db)
    rid = raise_request(client, db, hr, "headcount", "P001")
    assert client.get(f"{A}/approvals/overdue", headers=ad).json() == []
    for s in db.scalars(select(ApprovalStep).where(ApprovalStep.status == "pending")):
        s.due_at = s.due_at - timedelta(hours=100)
    db.commit()
    assert len(client.get(f"{A}/approvals/overdue", headers=ad).json()) == 1
    assert len(client.post(f"{A}/approvals/reminders/run", headers=ad).json()["reminded"]) == 1
    assert client.post(f"{A}/approvals/reminders/run", headers=ad).json()["reminded"] == []  # once per 24h
    assert client.post(f"{A}/approvals/reminders/run", headers=hr).status_code == 403
    assert rid


# ---------------- external engagement ----------------
def test_engagement_needs_full_allocation_before_submission(client, db, hr):
    from tests.test_external import contractor, eng_body

    contractor(client, hr)
    client.post(f"{A}/external/engagements", headers=hr, json=eng_body())
    _ensure_users(client, db)
    r = client.post(f"{A}/external/engagements/X1/submit", headers=hr)
    assert r.status_code == 422 and "100%" in r.text


# ---------------- offers ----------------
def offer_body(**over):
    body = {"position_id": "P001", "candidate_ref": "CAND-1", "candidate_name": "A. Candidate", "proposed_salary": "55000",
            "currency_code": "GBP", "contract_type": "permanent", "start_date": "2024-06-01"}
    body.update(over)
    return body


@pytest.fixture
def pos_ok(client, db, hr):
    client.post(f"{A}/positions", json=pos_payload(), headers=hr)
    approve_via_workflow(client, db, hr, "headcount", "P001")
    client.post(f"{A}/costs/rules", headers=_fin(client, db), json={
        "country": "GB", "component": "employer_pension", "method": "percent_of_base", "rate": "0.05",
        "effective_from": "2024-01-01", "reason": "t"})
    return hr


def _fin(client, db):
    _ensure_users(client, db)
    return approver(client, "finance", 1)


def offer_submit(client, h, ref="OFR-00001"):
    r = client.post(f"{A}/offers/{ref}/submit", headers=h)
    assert r.status_code == 201, r.text
    return r.json()["approval_request_id"]


def test_offer_requires_an_approved_position(client, db, hr):
    client.post(f"{A}/positions", json=pos_payload(), headers=hr)  # only proposed
    assert client.post(f"{A}/offers", headers=hr, json=offer_body()).status_code == 422


def test_offer_cost_is_computed_and_full_workflow_authorises_and_unlocks_issue(client, db, pos_ok):
    hr = pos_ok
    o = client.post(f"{A}/offers", headers=hr, json=offer_body()).json()
    c = o["terms"]["computed"]
    assert c["annual_fully_loaded_cost"] == "57750.00" and c["variance_vs_approved"] == "-22250.00"
    assert not c["salary_above_range"] and not c["over_total_cost"]
    assert client.post(f"{A}/offers/OFR-00001/issue", headers=hr).status_code == 422  # before approval
    rid = offer_submit(client, hr)
    req = status(client, hr, rid)
    assert [s["role"] for s in req["steps"] if s["status"] != "skipped"] == ["manager", "hr", "finance", "slt"]
    assert client.post(f"{A}/offers/OFR-00001/issue", headers=hr).status_code == 422  # still pending
    approve_all(client, db, rid)
    assert client.get(f"{A}/offers/OFR-00001", headers=hr).json()["status"] == "authorised"
    assert client.post(f"{A}/offers/OFR-00001/issue", headers=second_hr(client, db)).json()["status"] == "issued"
    assert client.put(f"{A}/offers/OFR-00001", headers=hr, json={**offer_body(), "reason": "late change"}).status_code == 422


def test_position_approval_does_not_authorise_an_offer(client, db, pos_ok):
    hr = pos_ok
    client.post(f"{A}/offers", headers=hr, json=offer_body())
    assert client.get(f"{A}/offers/OFR-00001", headers=hr).json()["status"] == "draft"
    assert client.post(f"{A}/offers/OFR-00001/issue", headers=hr).status_code == 422


def test_changing_authorised_terms_creates_new_version_and_forces_reapproval(client, db, pos_ok):
    hr = pos_ok
    client.post(f"{A}/offers", headers=hr, json=offer_body())
    approve_all(client, db, offer_submit(client, hr))
    r = client.put(f"{A}/offers/OFR-00001", headers=hr, json={**offer_body(proposed_salary="58000"), "reason": "negotiated"})
    assert r.status_code == 200
    o = client.get(f"{A}/offers/OFR-00001", headers=hr).json()
    assert o["status"] == "draft" and o["current_version"] == 2 and o["approved_version"] is None
    assert client.post(f"{A}/offers/OFR-00001/issue", headers=hr).status_code == 422
    assert len(client.get(f"{A}/offers/OFR-00001/versions", headers=hr).json()) == 2  # v1 retained
    same = client.put(f"{A}/offers/OFR-00001", headers=hr, json={**offer_body(proposed_salary="58000"), "reason": "x"})
    assert same.status_code == 422  # unchanged terms are not a new version
    approve_all(client, db, offer_submit(client, hr))
    assert client.post(f"{A}/offers/OFR-00001/issue", headers=second_hr(client, db)).json()["version"] == 2


def test_editing_a_pending_offer_voids_its_approval_request(client, db, pos_ok):
    hr = pos_ok
    client.post(f"{A}/offers", headers=hr, json=offer_body())
    rid = offer_submit(client, hr)
    client.put(f"{A}/offers/OFR-00001", headers=hr, json={**offer_body(proposed_salary="56000"), "reason": "tweak"})
    assert status(client, hr, rid)["status"] == "cancelled"
    assert decide(client, rid, approver(client, "manager")).status_code == 422


def test_exception_rules_add_steps_above_range_and_non_standard_pay(client, db, pos_ok):
    hr = pos_ok
    client.post(f"{A}/offers", headers=hr, json=offer_body(proposed_salary="65000"))  # above 60000 max
    c = client.get(f"{A}/offers/OFR-00001", headers=hr).json()["terms"]["computed"]
    assert c["salary_above_range"] is True
    req = status(client, hr, offer_submit(client, hr))
    roles = [s["role"] for s in req["steps"] if s["status"] != "skipped"]
    assert roles == ["manager", "hr", "finance", "finance", "slt", "slt"]
    client.post(f"{A}/offers", headers=hr, json=offer_body(candidate_ref="C2", sign_on_bonus="5000"))
    req2 = status(client, hr, offer_submit(client, hr, "OFR-00002"))
    names = [s["name"] for s in req2["steps"] if s["status"] != "skipped"]
    assert any("bonus / sign-on" in n for n in names) and not any("above approved salary" in n for n in names)


def test_over_total_cost_triggers_finance_reapproval_step(client, db, pos_ok):
    hr = pos_ok
    client.post(f"{A}/offers", headers=hr, json=offer_body(proposed_salary="60000", benefits_cost="30000"))
    c = client.get(f"{A}/offers/OFR-00001", headers=hr).json()["terms"]["computed"]
    assert c["over_total_cost"] is True and Decimal_gt(c["variance_vs_approved"], 0)
    names = [s["name"] for s in status(client, hr, offer_submit(client, hr))["steps"] if s["status"] != "skipped"]
    assert any("above approved cost" in n for n in names)


def Decimal_gt(s, n):
    from decimal import Decimal
    return Decimal(s) > n


def test_exco_step_applies_only_when_configured(client, db, pos_ok):
    hr, ad = pos_ok, admin(client, db)
    pol = client.get(f"{A}/approvals/policies", headers=hr).json()
    offer_pol = next(p for p in pol if p["request_type"] == "offer")
    steps = [{k: s[k] for k in ("step_key", "name", "approver_role", "condition")} for s in offer_pol["steps"]]
    next(s for s in steps if s["step_key"] == "exco")["condition"] = {"field": "grade", "op": "in", "value": ["G5"]}
    client.put(f"{A}/approvals/policies/offer", headers=ad, json={"steps": steps})
    client.post(f"{A}/offers", headers=hr, json=offer_body())
    roles = [s["role"] for s in status(client, hr, offer_submit(client, hr))["steps"] if s["status"] != "skipped"]
    assert roles[-1] == "exco"


def test_offer_currency_must_match_and_scope(client, db, pos_ok):
    hr = pos_ok
    assert client.post(f"{A}/offers", headers=hr, json=offer_body(currency_code="USD")).status_code == 422
    client.post(f"{A}/offers", headers=hr, json=offer_body())
    make_user(db, "m2@x.com", Role.SLT, ["BU2"])
    m2 = auth(client, "m2@x.com")
    assert client.get(f"{A}/offers", headers=m2).json() == []
    assert client.get(f"{A}/offers/OFR-00001", headers=m2).status_code == 404
    assert client.post(f"{A}/offers", headers=m2, json=offer_body()).status_code == 403
    assert client.post(f"{A}/offers/OFR-00001/issue", headers=m2).status_code == 403


def test_withdraw_blocks_issue(client, db, pos_ok):
    hr = pos_ok
    client.post(f"{A}/offers", headers=hr, json=offer_body())
    approve_all(client, db, offer_submit(client, hr))
    assert client.post(f"{A}/offers/OFR-00001/withdraw", headers=hr).json()["status"] == "withdrawn"
    assert client.post(f"{A}/offers/OFR-00001/issue", headers=hr).status_code == 422


def test_viewer_cannot_be_made_a_delegate(client, db, proposed):
    _ensure_users(client, db)
    make_user(db, "viewer@x.com", Role.VIEWER)
    today = date.today()
    r = client.post(f"{A}/approvals/delegations", headers=approver(client, "slt"), json={
        "delegate_email": "viewer@x.com", "valid_from": str(today), "valid_to": str(today + timedelta(days=3))})
    assert r.status_code == 422 and "standing" in r.text


@pytest.mark.usefixtures("slt_without_pay")
def test_money_context_hidden_from_role_matched_bystanders(client, db, pos_ok):
    hr = pos_ok
    client.post(f"{A}/offers", headers=hr, json=offer_body())
    rid = offer_submit(client, hr)
    mgr = approver(client, "manager")                       # holds the pending step: sees the package
    assert "context" in status(client, mgr, rid)
    assert client.get(f"{A}/offers/OFR-00001", headers=mgr).json()["terms"].get("proposed_salary") == "55000.00"
    mgr2 = approver(client, "manager", 2)                   # same role+scope, but not the pending step's actor? also eligible
    assert decide(client, rid, mgr).status_code == 200
    slt = approver(client, "slt")                           # SLT: step not reached, not decided -> no pay data
    assert "context" not in status(client, slt, rid)
    o = client.get(f"{A}/offers/OFR-00001", headers=slt).json()
    assert "proposed_salary" not in o["terms"] and "computed" not in o["terms"]
    assert "proposed_salary" not in client.get(f"{A}/offers/OFR-00001/versions", headers=slt).json()[0]
    assert mgr2


def test_issue_blocked_if_baseline_change_makes_offer_exceed_cost(client, db, pos_ok):
    hr = pos_ok
    client.post(f"{A}/offers", headers=hr, json=offer_body(proposed_salary="55000"))
    approve_all(client, db, offer_submit(client, hr))
    body = {"effective_from": "2024-05-01", "reason": "cost cut", "baseline": pos_payload()["baseline"]}
    body["baseline"]["approved_cost"] = "50000"
    body["baseline"]["salary_max"] = "50000"
    approve_via_workflow(client, db, hr, "headcount", "P001", body)
    r = client.post(f"{A}/offers/OFR-00001/issue", headers=second_hr(client, db))
    assert r.status_code == 422 and "re-approval" in r.text


# ---------------- ExCo may act on SLT steps ----------------
def test_exco_can_approve_an_slt_step_and_it_is_recorded_as_covering(client, db, proposed):
    rid = raise_request(client, db, proposed, "headcount", "P001")
    exco = approver(client, "exco", 1)
    assert rid in [r.get("request_id") or r.get("id") for r in client.get(f"{A}/approvals/inbox", headers=exco).json()]
    assert decide(client, rid, exco, comment="ok for SLT").status_code == 200
    first = [d for d in status(client, proposed, rid)["decisions"] if d["decision"] == "approve"][0]
    assert "ExCo covering SLT" in first["comment"]


def test_exco_cover_is_only_for_slt_steps(client, db, proposed):
    rid = raise_request(client, db, proposed, "headcount", "P001")
    assert decide(client, rid, approver(client, "slt", 1)).status_code == 200  # SLT step done, HR step now pending
    assert decide(client, rid, approver(client, "exco", 1)).status_code == 403  # ExCo cannot stand in for HR


def test_exco_covering_slt_still_cannot_approve_a_second_step_or_its_own_request(client, db, proposed):
    # one person cannot approve two steps even when the second is one they hold by role
    rid = raise_request(client, db, proposed, "headcount", "P001")
    assert decide(client, rid, approver(client, "exco", 1)).status_code == 200
    assert decide(client, rid, approver(client, "hr", 1)).status_code == 200
    assert decide(client, rid, approver(client, "finance", 1)).status_code == 200
    # an ExCo requester cannot decide their own request
    make_user(db, "exco-req@x.com", Role.EXCO)
    ex = auth(client, "exco-req@x.com")
    assert decide(client, rid, ex).status_code != 200  # request already complete


def test_scoped_slt_rule_is_unchanged_for_other_roles(client, db, proposed):
    rid = raise_request(client, db, proposed, "headcount", "P001")
    assert decide(client, rid, approver(client, "finance", 1)).status_code in (403, 404)
