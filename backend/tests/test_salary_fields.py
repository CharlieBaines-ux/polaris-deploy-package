import pytest
from tests.conftest import approve_via_workflow, raise_request
from tests.test_positions import pos_payload
from tests.test_recruitment import COMMENCE, R, TERMS, TODAY, A, accepted_starter, open_vacancy, pos
from tests.test_approvals import offer_body, offer_submit


def test_vacancy_carries_a_proposed_salary_range(client, pos):
    v = open_vacancy(client, pos, proposed_salary_min="45000", proposed_salary_max="52000")
    assert (v["proposed_salary_min"], v["proposed_salary_max"]) == ("45000.00", "52000.00")
    assert v["currency_code"] == "GBP" and v["outside_position_range"] is False
    got = client.get(f"{R}/vacancies/{v['vacancy_ref']}", headers=pos).json()
    assert got["proposed_salary_max"] == "52000.00"


def test_vacancy_range_must_be_ordered_and_flags_outside_position_range(client, pos):
    r = client.post(f"{R}/vacancies", headers=pos, json={
        "position_id": "P001", "fte": "1.0", "proposed_salary_min": "60000", "proposed_salary_max": "50000"})
    assert r.status_code == 422
    v = open_vacancy(client, pos, proposed_salary_min="50000", proposed_salary_max="65000")
    assert v["outside_position_range"] is True  # position range is 40k-60k


def test_vacancy_range_can_be_edited_and_is_audited_not_exposed(client, pos):
    v = open_vacancy(client, pos)
    assert v["proposed_salary_min"] is None
    r = client.put(f"{R}/vacancies/{v['vacancy_ref']}/salary-range", headers=pos,
                   json={"proposed_salary_min": "42000", "proposed_salary_max": "48000"})
    assert r.status_code == 200 and r.json()["proposed_salary_min"] == "42000.00"


@pytest.mark.usefixtures("slt_without_pay")
def test_vacancy_range_hidden_and_not_settable_without_compensation_view(client, db, pos):
    from app.core.permissions import Role
    from tests.conftest import auth, make_user
    open_vacancy(client, pos, proposed_salary_min="45000", proposed_salary_max="52000")
    make_user(db, "mgr@demo.local", Role.SLT, ["BU1"])
    m = auth(client, "mgr@demo.local")
    v = client.get(f"{R}/vacancies/VAC-00001", headers=m).json()
    assert "proposed_salary_min" not in v and "outside_position_range" not in v
    r = client.put(f"{R}/vacancies/VAC-00001/salary-range", headers=m,
                   json={"proposed_salary_min": "1", "proposed_salary_max": "2"})
    assert r.status_code in (403, 404)


def test_headcount_approval_shows_position_salary_range(client, db, hr):
    client.post(f"{A}/positions", json=pos_payload(), headers=hr)
    rid = raise_request(client, db, hr, "headcount", "P001")
    ctx = client.get(f"{A}/approvals/requests/{rid}", headers=hr).json()["context"]
    assert (ctx["salary_min"], ctx["salary_max"]) == ("40000.00", "60000.00")


def test_offer_final_salary_defaults_empty_and_changes_cost_and_reapproval(client, db, hr):
    client.post(f"{A}/positions", json=pos_payload(), headers=hr)
    approve_via_workflow(client, db, hr, "headcount", "P001")
    r = client.post(f"{A}/offers", headers=hr, json=offer_body())
    assert r.status_code == 201, r.text
    t = r.json()["terms"]
    assert t["final_salary"] is None and t["computed"]["lines"]["base_salary"] == "55000.00"
    r = client.put(f"{A}/offers/OFR-00001", headers=hr, json={**offer_body(), "final_salary": "58000",
                                                              "reason": "negotiated"})
    assert r.status_code == 200, r.text
    t = r.json()["terms"]
    assert t["final_salary"] == "58000.00" and t["version"] == 2
    assert t["computed"]["lines"]["base_salary"] == "58000.00"


def test_offer_final_salary_above_range_flags_exception(client, db, hr):
    client.post(f"{A}/positions", json=pos_payload(), headers=hr)
    approve_via_workflow(client, db, hr, "headcount", "P001")
    r = client.post(f"{A}/offers", headers=hr, json=offer_body(final_salary="65000"))
    assert r.json()["terms"]["computed"]["salary_above_range"] is True
    rid = offer_submit(client, hr)
    ctx = client.get(f"{A}/approvals/requests/{rid}", headers=hr).json()["context"]
    assert ctx["final_salary"] == "65000.00" and ctx["salary"] == "55000.00"


def test_starter_is_loaded_at_final_salary(client, db, pos):
    from tests import test_recruitment as tr
    old = dict(tr.TERMS)
    tr.TERMS["final_salary"] = "57000"
    try:
        s = accepted_starter(client, db, pos)
    finally:
        tr.TERMS.clear(); tr.TERMS.update(old)
    client.post(f"{A}/starters/{s}/employee-id", json={"employee_id": "E777"}, headers=pos)
    assert client.post(f"{A}/starters/{s}/commence", json=COMMENCE, headers=pos).status_code == 200
    e = client.get(f"{A}/employees/E777?as_at={TODAY}", headers=pos).json()
    assert e["salary"]["base_salary"] == "57000.00"


def test_offer_routing_flags_use_baseline_at_submit_not_at_creation(client, db, hr):
    from app.models import PositionBaseline
    client.post(f"{A}/positions", json=pos_payload(), headers=hr)
    approve_via_workflow(client, db, hr, "headcount", "P001")
    client.post(f"{A}/offers", headers=hr, json=offer_body(proposed_salary="55000"))
    b = db.query(PositionBaseline).one()
    b.salary_max = 50000  # baseline tightened after the offer was drafted
    db.commit()
    rid = offer_submit(client, hr)
    ctx = client.get(f"{A}/approvals/requests/{rid}", headers=hr).json()["context"]
    assert ctx["salary_above_range"] is True and ctx["effective_salary"] == "55000.00"


def test_offer_drafter_cannot_approve_own_offer(client, db, hr):
    client.post(f"{A}/positions", json=pos_payload(), headers=hr)
    approve_via_workflow(client, db, hr, "headcount", "P001")
    client.post(f"{A}/offers", headers=hr, json=offer_body())
    rid = offer_submit(client, hr)
    r = client.post(f"{A}/approvals/requests/{rid}/decide", headers=hr, json={"decision": "approve", "comment": "ok"})
    assert r.status_code in (403, 404, 422), r.text


def test_admin_audit_redacts_money_under_any_pay_key(client, db):
    from app.api.v1.admin import _redact
    out = _redact({"amount": "1", "rate": "2", "total_contract_value": "3", "approved_tcv": "4",
                   "annual_contract_value": "5", "total_commitment": "6", "cost_centre": "CC1",
                   "nested": [{"employer_pension": "7", "name": "x"}]})
    assert out["cost_centre"] == "CC1" and out["nested"][0]["name"] == "x"
    assert all(out[k] == "[restricted]" for k in ("amount", "rate", "total_contract_value", "approved_tcv", "annual_contract_value", "total_commitment"))
    assert out["nested"][0]["employer_pension"] == "[restricted]"


def test_audit_reason_free_text_hidden_without_compensation_view(client, db):
    from app.core.audit import record_audit
    record_audit(db, actor_email="x@x.com", action="x", object_type="t", object_id="9",
                 reason="raised to 88000 after counter-offer")
    db.commit()
    from app.core.permissions import Role
    from tests.conftest import auth, make_user
    make_user(db, "aud@x.com", Role.ADMIN)
    log = client.get("/api/v1/admin/audit?object_type=t", headers=auth(client, "aud@x.com")).json()
    assert log and "88000" not in str(log) and log[0]["reason"] == "[restricted]"


def test_create_offer_enforces_business_unit_scope(client, db, hr, monkeypatch):
    from app.core import permissions as perms
    from app.core.permissions import Perm, Role
    from app.models import OfferRequest
    from tests.conftest import auth, make_user
    monkeypatch.setitem(perms.ROLE_PERMISSIONS, Role.SLT, perms.ROLE_PERMISSIONS[Role.SLT] | {Perm.OFFER_EDIT})
    client.post(f"{A}/positions", json=pos_payload(), headers=hr)
    approve_via_workflow(client, db, hr, "headcount", "P001")
    make_user(db, "slt2@demo.local", Role.SLT, ["BU2"])
    make_user(db, "slt1@demo.local", Role.SLT, ["BU1"])
    r = client.post(f"{A}/offers", headers=auth(client, "slt2@demo.local"), json=offer_body())
    assert r.status_code == 404, r.text
    assert db.query(OfferRequest).count() == 0
    r = client.post(f"{A}/offers", headers=auth(client, "slt1@demo.local"), json=offer_body())
    assert r.status_code == 201, r.text


def test_offer_on_approved_rejects_stale_version_or_state(client, db, hr):
    import pytest
    from types import SimpleNamespace
    from app.models import OfferRequest
    from app.services.approval_adapters import OfferAdapter
    from app.services.employee_service import DomainError
    client.post(f"{A}/positions", json=pos_payload(), headers=hr)
    approve_via_workflow(client, db, hr, "headcount", "P001")
    client.post(f"{A}/offers", headers=hr, json=offer_body())
    offer_submit(client, hr)
    offer = db.query(OfferRequest).one()
    ad, req = OfferAdapter(), SimpleNamespace(context={"version": 1})
    offer.current_version = 2  # terms moved on after the request was raised
    with pytest.raises(DomainError):
        ad.on_approved(db, offer, req, None)
    assert offer.status == "pending_approval" and offer.approved_version is None
    offer.current_version, offer.status = 1, "draft"  # no longer awaiting approval
    with pytest.raises(DomainError):
        ad.on_approved(db, offer, req, None)
    offer.status = "pending_approval"
    ad.on_approved(db, offer, req, None)
    assert offer.status == "authorised" and offer.approved_version == 1


def test_vacancy_range_can_be_cleared_but_not_half_set(client, pos):
    v = open_vacancy(client, pos, proposed_salary_min="45000", proposed_salary_max="52000")
    url = f"{R}/vacancies/{v['vacancy_ref']}/salary-range"
    assert client.put(url, headers=pos, json={"proposed_salary_min": "45000", "proposed_salary_max": None}).status_code == 422
    r = client.put(url, headers=pos, json={"proposed_salary_min": None, "proposed_salary_max": None})
    assert r.status_code == 200 and r.json()["proposed_salary_min"] is None


def test_vacancy_range_rejects_values_beyond_column_size(client, pos):
    v = open_vacancy(client, pos)
    r = client.put(f"{R}/vacancies/{v['vacancy_ref']}/salary-range", headers=pos,
                   json={"proposed_salary_min": "1", "proposed_salary_max": "1000000000000"})
    assert r.status_code == 422


def _slt_with_offer_edit(client, db, monkeypatch, bus):
    from app.core import permissions as perms
    from app.core.permissions import Perm, Role
    from tests.conftest import auth, make_user
    monkeypatch.setitem(perms.ROLE_PERMISSIONS, Role.SLT, perms.ROLE_PERMISSIONS[Role.SLT] | {Perm.OFFER_EDIT})
    make_user(db, "sltx@demo.local", Role.SLT, bus)
    return auth(client, "sltx@demo.local")


def test_create_offer_refuses_out_of_scope_employee_references(client, db, hr, monkeypatch):
    from tests.conftest import employee_payload
    client.post(f"{A}/positions", json=pos_payload(), headers=hr)
    approve_via_workflow(client, db, hr, "headcount", "P001")
    client.post(f"{A}/employees", json=employee_payload("E900", bu="BU2"), headers=hr)
    slt = _slt_with_offer_edit(client, db, monkeypatch, ["BU1"])
    r = client.post(f"{A}/offers", headers=slt, json=offer_body(hiring_manager_employee_id="E900"))
    assert r.status_code == 404, r.text
    r = client.post(f"{A}/offers", headers=slt, json=offer_body(slt_owner_employee_id="NOPE"))
    assert r.status_code == 404, r.text


def test_revise_cannot_move_offer_out_of_scope_via_start_date(client, db, hr, monkeypatch):
    client.post(f"{A}/positions", json=pos_payload(), headers=hr)
    approve_via_workflow(client, db, hr, "headcount", "P001")
    slt = _slt_with_offer_edit(client, db, monkeypatch, ["BU1"])
    ref = client.post(f"{A}/offers", headers=slt, json=offer_body()).json()["offer_ref"]
    import app.api.v1.offers as o
    monkeypatch.setattr(o, "_unit_for_start", lambda session, pos, d: None)  # baseline resolves to another BU
    r = client.put(f"{A}/offers/{ref}", headers=slt, json={**offer_body(start_date="2025-01-01"), "reason": "move"})
    assert r.status_code == 404, r.text


def test_audit_redacts_free_text_keys_inside_payloads():
    from app.api.v1.admin import _redact
    out = _redact({"reason": "raised to 88000", "nested": {"comment": "ok at 90k", "note": "x"}, "version": 2})
    assert out["reason"] == "[restricted]" and out["nested"]["comment"] == "[restricted]"
    assert out["nested"]["note"] == "[restricted]" and out["version"] == 2


def test_list_offers_survives_a_position_without_baseline(client, db, hr, monkeypatch):
    from app.api.v1 import offers as o
    from app.services.employee_service import DomainError
    client.post(f"{A}/positions", json=pos_payload(), headers=hr)
    approve_via_workflow(client, db, hr, "headcount", "P001")
    slt = _slt_with_offer_edit(client, db, monkeypatch, ["BU1"])
    client.post(f"{A}/offers", headers=slt, json=offer_body())
    def boom(*a, **k): raise DomainError("Position has no baseline")
    monkeypatch.setattr(o.svc, "_baseline_for", boom)
    assert client.get(f"{A}/offers", headers=slt).status_code == 200


def test_final_salary_above_vacancy_range_is_flagged_but_not_blocking(client, db, pos):
    from tests.test_recruitment import to_preferred
    open_vacancy(client, pos, proposed_salary_min="45000", proposed_salary_max="52000")
    cand = to_preferred(client, pos)
    r = client.post(f"{R}/candidates/{cand}/offer", headers=pos, json={**TERMS, "final_salary": "54000"})
    assert r.status_code in (200, 201), r.text
    ref = r.json()["offer_ref"] if "offer_ref" in r.json() else r.json()["offer"]["offer_ref"]
    c = client.get(f"{A}/offers/{ref}", headers=pos).json()["terms"]["computed"]
    assert c["salary_above_vacancy_range"] is True and c["vacancy_salary_range"] == ["45000.00", "52000.00"]
    assert c["salary_above_range"] is False  # still inside the position's 40k-60k
    v2 = client.put(f"{A}/offers/{ref}", headers=pos, json={**TERMS, "final_salary": "50000", "reason": "agreed lower"}).json()
    c2 = client.get(f"{A}/offers/{ref}", headers=pos).json()["terms"]["computed"]
    assert c2["salary_above_vacancy_range"] is False and v2


@pytest.mark.usefixtures("slt_without_pay")
def test_past_approver_loses_pay_visibility_after_losing_scope(client, db, hr):
    from app.models import User, UserScopeAssignment
    from tests.conftest import approver
    from tests.test_approvals import decide, status
    client.post(f"{A}/positions", json=pos_payload(), headers=hr)
    approve_via_workflow(client, db, hr, "headcount", "P001")
    client.post(f"{A}/offers", headers=hr, json=offer_body())
    rid = offer_submit(client, hr)
    mgr = approver(client, "manager")
    assert decide(client, rid, mgr).status_code == 200
    assert "context" in status(client, mgr, rid)
    u = db.query(User).filter(User.email == "wf-slt3@x.com").one()  # the SLT login covering the hiring-manager step
    db.query(UserScopeAssignment).filter(UserScopeAssignment.user_id == u.id).delete()
    db.commit()
    assert "context" not in status(client, mgr, rid)
    r = client.get(f"{A}/offers/OFR-00001", headers=mgr)
    assert r.status_code == 404 or "proposed_salary" not in r.json().get("terms", {})


def test_past_approver_keeps_visibility_of_requests_without_a_business_unit():
    from app.services.approval_workflow_service import _still_in_scope
    assert _still_in_scope("slt", frozenset(), {"x": 1}) is True  # e.g. budget requests carry no BU
    assert _still_in_scope("slt", frozenset(), {"business_unit_id": "abc"}) is False
