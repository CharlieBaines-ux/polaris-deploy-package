import pytest
"""Phase 10 authorisation fixes (found by the whole-codebase security sweep): scoped external
summary, drafter segregation of duties on external engagements, pay-band flags in alerts."""
from datetime import date, timedelta

from app.core.permissions import Role
from tests.conftest import (  # noqa: F401  (fixtures)
    approve_via_workflow, auth, client, db, hr, make_user, raise_request, second_hr, _ensure_users, approver,
)
from tests.test_alerts import staffed  # noqa: F401
from tests.test_approvals import pos_ok  # noqa: F401
from tests.test_external import alloc, contractor, eng_body, submit_and_approve
from tests.test_positions import pos_payload

A = "/api/v1"
PW = "correct-horse-battery"




def test_scoped_exco_external_summary_is_limited_to_scope(client, db, hr):
    make_user(db, "exco-bu1@x.com", Role.EXCO, ["BU1"])
    contractor(client, hr)
    assert client.post(f"{A}/external/engagements", headers=hr, json=eng_body("X2")).status_code == 201
    bu2 = [{"business_unit": "BU2", "division": "BU2-D", "department": "BU2-DEP", "legal_entity": "E-UK",
            "country": "GB", "cost_centre": "CC1", "percent": "100"}]
    assert alloc(hr, client, "X2", lines=bu2).status_code == 200
    submit_and_approve(client, db, hr, "X2")
    make_user(db, "fin-probe@x.com", Role.FINANCE)
    fin = auth(client, "fin-probe@x.com")
    client.put(f"{A}/fx/policies/external_cost", headers=fin, json={"rate_type": "monthly_average"})
    client.post(f"{A}/fx/rates", headers=fin, json={"base_currency": "GBP", "quote_currency": "USD", "rate_date": "2024-01-31",
                                                   "rate_type": "monthly_average", "rate": "1.25", "source": "probe"})
    exco = auth(client, "exco-bu1@x.com")
    as_at = "2024-06-01"
    hr_groups = [g["group"] for g in client.get(f"{A}/external/summary?as_at={as_at}&group_by=business_unit&currency=USD", headers=hr).json()["groups"]]
    assert "BU2" in hr_groups, f"control failed: HR does not see BU2 either: {hr_groups}"
    r = client.get(f"{A}/external/summary?as_at={as_at}&group_by=business_unit&currency=USD", headers=exco)
    assert r.status_code == 403, f"BU1-scoped ExCo got the company-wide external summary: {r.text[:200]}"


def test_engagement_drafter_cannot_approve_it(client, db, hr):
    contractor(client, hr)
    assert client.post(f"{A}/external/engagements", headers=hr, json=eng_body("X3")).status_code == 201
    assert alloc(hr, client, "X3").status_code == 200
    _ensure_users(client, db)
    hr2 = second_hr(client, db)
    r = client.post(f"{A}/external/engagements/X3/submit", headers=hr2)
    assert r.status_code == 201, r.text
    rid = r.json()["approval_request_id"]
    assert client.post(f"{A}/approvals/requests/{rid}/decide", headers=approver(client, "slt", 1),
                       json={"decision": "approve", "comment": "ok"}).status_code == 200
    r = client.post(f"{A}/approvals/requests/{rid}/decide", headers=hr,
                    json={"decision": "approve", "comment": "ok"})
    assert r.status_code in (403, 422), f"drafter approved own engagement: {r.status_code} {r.text[:200]}"


@pytest.mark.usefixtures("slt_without_pay")
def test_offer_pay_flags_hidden_from_roles_without_compensation_view(client, db, pos_ok, staffed):  # noqa: F811
    from tests.test_approvals import offer_body
    assert client.post(f"{A}/offers", headers=pos_ok, json=offer_body(final_salary="65000")).status_code == 201
    make_user(db, "mgr-bu1@x.com", Role.SLT, ["BU1"])
    mgr = auth(client, "mgr-bu1@x.com")
    items = client.get(f"{A}/alerts", headers=mgr, params={"type": "offer_exception"}).json()["alerts"]
    assert items == [], f"manager (no compensation:view) sees pay-band flag: {[i['message'] for i in items]}"



def _approve(decisions):
    return next(d for d in decisions if d['decision'] == 'approve')


@pytest.mark.usefixtures("slt_without_pay")
def test_decision_comments_are_hidden_from_readers_without_pay_access(client, db, hr):
    client.post(f"{A}/positions", json=pos_payload("P002", "BU1"), headers=hr)
    approve_via_workflow(client, db, hr, "headcount", "P002")
    make_user(db, "slt-bu1b@x.com", Role.SLT, ["BU1"])
    make_user(db, "slt-bu1c@x.com", Role.SLT, ["BU1"])
    slt, other = auth(client, "slt-bu1b@x.com"), auth(client, "slt-bu1c@x.com")
    rid = raise_request(client, db, hr, "position_status", "P002", {"status": "frozen", "reason": "probe"})
    assert client.post(f"{A}/approvals/requests/{rid}/decide", headers=slt,
                       json={"decision": "approve", "comment": "agreed, raised to 88k"}).status_code == 200
    own = client.get(f"{A}/approvals/requests/{rid}", headers=slt).json()["decisions"]
    assert _approve(own)["comment"] == "agreed, raised to 88k"  # the author still sees their own comment
    seen = client.get(f"{A}/approvals/requests/{rid}", headers=hr).json()["decisions"]
    assert _approve(seen)["comment"] == "agreed, raised to 88k"  # compensation viewers see all
    third = client.get(f"{A}/approvals/requests/{rid}", headers=other)
    assert third.status_code == 200
    d = _approve(third.json()["decisions"])  # a non-author without pay access: withheld
    assert d["comment"] is None and d["comment_hidden"] is True


def test_delegate_must_be_in_scope_for_the_item(client, db, hr):
    client.post(f"{A}/positions", json=pos_payload("P003", "BU1"), headers=hr)
    approve_via_workflow(client, db, hr, "headcount", "P003")
    make_user(db, "slt-bu1d@x.com", Role.SLT, ["BU1"])
    make_user(db, "mgr-bu2d@x.com", Role.SLT, ["BU2"])
    slt, mgr = auth(client, "slt-bu1d@x.com"), auth(client, "mgr-bu2d@x.com")
    rid = raise_request(client, db, hr, "position_status", "P003", {"status": "frozen", "reason": "probe"})
    today = date.today()
    assert client.post(f"{A}/approvals/delegations", headers=slt, json={
        "delegate_email": "mgr-bu2d@x.com", "valid_from": today.isoformat(),
        "valid_to": (today + timedelta(days=1)).isoformat(), "reason": "probe"}).status_code == 201
    r = client.post(f"{A}/approvals/requests/{rid}/decide", headers=mgr,
                    json={"decision": "approve", "comment": "x"})
    assert r.status_code in (403, 404), f"out-of-scope delegate acted: {r.status_code}"
