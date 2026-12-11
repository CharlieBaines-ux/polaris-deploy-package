from decimal import Decimal

import pytest

from app.core.permissions import Role
from tests.conftest import _ensure_users, approve_all, auth, employee_payload, make_user

A = "/api/v1"


@pytest.fixture
def fin(client, db):
    make_user(db, "fin@x.com", Role.FINANCE)
    return auth(client, "fin@x.com")


def provider(client, h, pid="PR1", **kw):
    body = {"provider_id": pid, "name": "Acme Consulting", "category": "consultancy", "currency_code": "GBP",
            "business_owner_employee_id": None, **kw}
    return client.post(f"{A}/external/providers", headers=h, json=body)


def contractor(client, h, cid="C1"):
    return client.post(f"{A}/external/contractors", headers=h,
                       json={"contractor_id": cid, "name": "Jo Freelance", "worker_type": "contractor"})


def eng_body(eid="X1", **over):
    body = {"engagement_id": eid, "engagement_type": "individual_contractor", "contractor_id": "C1",
            "legal_entity": "E-UK", "country": "GB", "start_date": "2024-01-01",
            "classification_scheme": "IR35", "classification_outcome": "outside",
            "terms": {"rate_type": "daily", "rate": "500", "currency_code": "GBP", "expected_units": "20",
                      "end_date": "2024-12-31", "po_reference": "PO-1", "contract_reference": "CT-1"}}
    body.update(over)
    return body


def alloc(h, client, eid="X1", lines=None, frm="2024-01-01"):
    lines = lines or [{"business_unit": "BU1", "division": "BU1-D", "department": "BU1-DEP", "legal_entity": "E-UK",
                       "country": "GB", "cost_centre": "CC1", "percent": "100"}]
    return client.put(f"{A}/external/engagements/{eid}/allocations", headers=h, json={"effective_from": frm, "lines": lines})


@pytest.fixture
def draft(client, hr):
    contractor(client, hr)
    r = client.post(f"{A}/external/engagements", headers=hr, json=eng_body())
    assert r.status_code == 201, r.text
    return hr


def submit_and_approve(client, db, hr, eid="X1", route="submit"):
    _ensure_users(client, db)
    r = client.post(f"{A}/external/engagements/{eid}/{route}", headers=hr)
    assert r.status_code == 201, r.text
    return approve_all(client, db, r.json()["approval_request_id"])


def go_active(client, hr, fin, eid="X1", db=None):
    assert alloc(hr, client, eid).status_code == 200
    submit_and_approve(client, db, hr, eid)
    r = client.post(f"{A}/external/engagements/{eid}/activate", headers=hr)
    assert r.status_code == 200, r.text


def test_provider_crud_and_duplicates(client, hr):
    assert provider(client, hr).status_code == 201
    assert provider(client, hr).status_code == 422
    body = {"provider_id": "PR1", "name": "Renamed", "category": "consultancy", "currency_code": "GBP"}
    assert client.put(f"{A}/external/providers/PR1", headers=hr, json=body).json()["name"] == "Renamed"
    assert client.put(f"{A}/external/providers/PR1", headers=hr, json={**body, "provider_id": "PR2"}).status_code == 422


def test_tcv_computed_and_engagement_type_must_match_party(client, hr):
    contractor(client, hr)
    e = client.post(f"{A}/external/engagements", headers=hr, json=eng_body()).json()
    assert e["total_contract_value"] == "10000.00" and e["status"] == "draft"
    provider(client, hr)
    bad = eng_body("X2", provider_id="PR1", contractor_id=None)
    assert client.post(f"{A}/external/engagements", headers=hr, json=bad).status_code == 422  # individual needs contractor
    both = eng_body("X3", provider_id="PR1")
    assert client.post(f"{A}/external/engagements", headers=hr, json=both).status_code == 422


def test_cannot_commence_without_approval_docs_allocation(client, draft, fin):
    hr = draft
    r = client.post(f"{A}/external/engagements/X1/activate", headers=hr)
    assert r.status_code == 422 and "approved" in r.text and "allocations" in r.text


def test_no_direct_approval_route_and_requester_cannot_decide(client, db, draft, fin):
    hr = draft
    _ensure_users(client, db)
    alloc(hr, client)
    r = client.post(f"{A}/external/engagements/X1/submit", headers=hr)
    assert r.status_code == 201
    assert client.post(f"{A}/external/engagements/X1/approve", headers=hr).status_code in (404, 405)
    assert client.get(f"{A}/external/engagements/X1", headers=hr).json()["status"] == "pending_approval"
    rid = r.json()["approval_request_id"]
    # the requester (hr) may cover an SLT step but never decide their own request; finance cannot jump the queue
    assert client.post(f"{A}/approvals/requests/{rid}/decide", headers=hr, json={"decision": "approve"}).status_code == 422
    assert client.post(f"{A}/approvals/requests/{rid}/decide", headers=fin, json={"decision": "approve"}).status_code == 403


def test_missing_po_and_classification_block_commencement(client, db, hr, fin):
    contractor(client, hr)
    body = eng_body(classification_outcome="undetermined")
    body["terms"].pop("po_reference")
    client.post(f"{A}/external/engagements", headers=hr, json=body)
    alloc(hr, client)
    submit_and_approve(client, db, hr)
    r = client.post(f"{A}/external/engagements/X1/activate", headers=hr)
    assert r.status_code == 422 and "purchase order" in r.text and "classification" in r.text


def test_full_lifecycle_activates(client, db, draft, fin):
    go_active(client, draft, fin, db=db)
    assert client.get(f"{A}/external/engagements/X1", headers=draft).json()["status"] == "active"


def test_allocations_must_total_100_and_reconcile(client, draft):
    hr = draft
    line = lambda pct, bu="BU1": {"business_unit": bu, "division": f"{bu}-D", "department": f"{bu}-DEP",  # noqa: E731
                                   "legal_entity": "E-UK", "country": "GB", "cost_centre": "CC1", "percent": pct}
    assert alloc(hr, client, lines=[line("60"), line("39.9", "BU2")]).status_code == 422
    assert alloc(hr, client, lines=[line("60"), line("40", "BU2")]).status_code == 200
    thirds = [line("33.333"), line("33.333", "BU2")]
    assert alloc(hr, client, lines=thirds + [{**line("33.334"), "cost_centre": "CC1", "department": "BU1-DEP", "business_unit": "BU1"}],
                 frm="2024-02-01").status_code == 422  # duplicate dimension tuple
    assert alloc(hr, client, lines=[line("100", "BU2")], frm="2024-03-01").status_code == 200
    old = client.get(f"{A}/external/engagements/X1?as_at=2024-01-15", headers=hr).json()
    assert old["allocation_total"] == "100.000" and len(old["allocations"]) == 2  # history kept
    bad = line("100"); bad["division"] = "BU2-D"
    assert alloc(hr, client, lines=[bad], frm="2024-04-01").status_code == 422


def test_invoices_only_after_commencement_and_unique(client, db, draft, fin):
    hr = draft
    inv = {"invoice_ref": "INV1", "period": "2024-03-15", "amount": "1000", "currency_code": "GBP", "units": "2"}
    assert client.post(f"{A}/external/engagements/X1/invoices", headers=hr, json=inv).status_code == 422
    go_active(client, hr, fin, db=db)
    assert client.post(f"{A}/external/engagements/X1/invoices", headers=hr, json=inv).status_code == 201
    assert client.post(f"{A}/external/engagements/X1/invoices", headers=hr, json=inv).status_code == 422
    e = client.get(f"{A}/external/engagements/X1", headers=hr).json()
    assert e["utilisation"] == "0.1000" and e["units_billed"] == "2.00"


def test_terms_change_is_versioned_and_increase_needs_reapproval(client, db, draft, fin):
    hr = draft
    go_active(client, hr, fin, db=db)
    t = eng_body()["terms"] | {"rate": "600", "expected_units": "25", "end_date": "2025-03-31"}
    r = client.post(f"{A}/external/engagements/X1/terms", headers=hr,
                    json={"effective_from": "2024-06-01", "reason": "Extension", "terms": t})
    assert r.status_code == 201
    old = client.get(f"{A}/external/engagements/X1?as_at=2024-03-01", headers=hr).json()
    new = client.get(f"{A}/external/engagements/X1?as_at=2024-07-01", headers=hr).json()
    assert old["rate"] == "500.00" and new["rate"] == "600.00" and new["end_date"] == "2025-03-31"
    alerts = client.get(f"{A}/external/alerts?as_at=2024-07-01", headers=hr).json()
    assert any(a["type"] == "reapproval_required" for a in alerts)
    assert submit_and_approve(client, db, hr, route="reapprove")["status"] == "approved"
    assert not any(a["type"] == "reapproval_required" for a in client.get(f"{A}/external/alerts?as_at=2024-07-01", headers=hr).json())


def test_summary_splits_by_allocation_converts_and_reconciles(client, db, draft, fin):
    hr = draft
    line = lambda pct, bu: {"business_unit": bu, "division": f"{bu}-D", "department": f"{bu}-DEP",  # noqa: E731
                            "legal_entity": "E-UK", "country": "GB", "cost_centre": "CC1", "percent": pct}
    alloc(hr, client, lines=[line("60", "BU1"), line("40", "BU2")])
    submit_and_approve(client, db, hr)
    client.post(f"{A}/external/engagements/X1/activate", headers=hr)
    client.post(f"{A}/external/engagements/X1/invoices", headers=hr,
                json={"invoice_ref": "I1", "period": "2024-02-01", "amount": "1000", "currency_code": "GBP"})
    # no FX policy yet: conversion must fail loudly
    assert client.get(f"{A}/external/summary?as_at=2024-06-01&group_by=business_unit&currency=USD", headers=hr).status_code == 422
    client.put(f"{A}/fx/policies/external_cost", headers=fin, json={"rate_type": "monthly_average"})
    client.post(f"{A}/fx/rates", headers=fin, json={"base_currency": "GBP", "quote_currency": "USD", "rate_date": "2024-01-31",
                                                   "rate_type": "monthly_average", "rate": "1.25", "source": "t"})
    s = client.get(f"{A}/external/summary?as_at=2024-06-01&group_by=business_unit&currency=USD", headers=hr).json()
    by = {g["group"]: g for g in s["groups"]}
    assert by["BU1"]["commitment"] == "7500.00" and by["BU2"]["commitment"] == "5000.00"  # 12500 USD x 60/40
    assert by["BU1"]["spend"] == "750.00"
    assert Decimal(s["total_commitment"]) == Decimal("12500.00") == sum(Decimal(g["commitment"]) for g in s["groups"])
    typ = client.get(f"{A}/external/summary?as_at=2024-06-01&group_by=engagement_type&currency=USD", headers=hr).json()
    assert typ["groups"][0]["group"] == "individual_contractor" and typ["total_spend"] == "1250.00"


def test_alerts_expiry_spend_and_ownership(client, db, hr, fin):
    contractor(client, hr)
    client.post(f"{A}/external/engagements", headers=hr, json=eng_body())
    go_active(client, hr, fin, db=db)
    provider(client, hr, contract_end="2024-07-10", risk_rating="high")
    client.post(f"{A}/external/engagements/X1/invoices", headers=hr,
                json={"invoice_ref": "BIG", "period": "2024-05-01", "amount": "11000", "currency_code": "GBP"})
    types = {(a["type"], a["reference"]) for a in client.get(f"{A}/external/alerts?as_at=2024-12-15", headers=hr).json()}
    assert ("engagement_expiry", "X1") in types          # ends 31 Dec
    assert ("spend_over_commitment", "X1") in types
    assert ("missing_owner", "X1") in types              # no hiring manager / SLT owner
    assert ("missing_owner", "PR1") in types and ("supplier_risk", "PR1") in types
    assert ("provider_contract_expiry_overdue", "PR1") in types


@pytest.mark.usefixtures("slt_without_pay")
def test_scoped_manager_sees_only_in_scope_and_no_money(client, db, hr, fin):
    contractor(client, hr)
    client.post(f"{A}/external/engagements", headers=hr, json=eng_body())
    go_active(client, hr, fin, db=db)  # allocated 100% BU1
    make_user(db, "m1@x.com", Role.SLT, ["BU1"])
    make_user(db, "m2@x.com", Role.SLT, ["BU2"])
    m1, m2 = auth(client, "m1@x.com"), auth(client, "m2@x.com")
    e = client.get(f"{A}/external/engagements/X1?as_at=2024-06-01", headers=m1).json()
    assert "rate" not in e and "total_contract_value" not in e and "invoices" not in e
    assert client.get(f"{A}/external/engagements/X1?as_at=2024-06-01", headers=m2).status_code == 404
    assert client.get(f"{A}/external/engagements?as_at=2024-06-01", headers=m2).json() == []
    assert client.get(f"{A}/external/providers", headers=m1).status_code == 403
    assert client.get(f"{A}/external/summary", headers=m1).status_code == 403
    assert client.post(f"{A}/external/engagements", headers=m1, json=eng_body("X9")).status_code == 403


def test_viewer_has_no_access(client, db):
    make_user(db, "v@x.com", Role.VIEWER)
    assert client.get(f"{A}/external/engagements", headers=auth(client, "v@x.com")).status_code == 403


def test_end_and_terminate(client, db, draft, fin):
    hr = draft
    go_active(client, hr, fin, db=db)
    assert client.post(f"{A}/external/engagements/X1/end", headers=hr, json={"outcome": "terminated", "reason": "scope cut"}).json()["status"] == "terminated"
    assert client.post(f"{A}/external/engagements/X1/end", headers=hr, json={}).status_code == 422
    t = eng_body()["terms"]
    assert client.post(f"{A}/external/engagements/X1/terms", headers=hr,
                       json={"effective_from": "2024-09-01", "reason": "x", "terms": t}).status_code == 422


def test_commitment_increase_freezes_spend_and_pending_approval_is_voided(client, db, draft, fin):
    hr = draft
    go_active(client, hr, fin, db=db)
    big = eng_body()["terms"] | {"rate": "900", "expected_units": "30", "end_date": "2025-06-30"}
    # future-dated increase must still be caught (latest version, not "today's")
    assert client.post(f"{A}/external/engagements/X1/terms", headers=hr, json={
        "effective_from": "2099-01-01", "reason": "ext", "terms": big}).status_code == 201
    inv = {"invoice_ref": "I1", "period": "2024-03-01", "amount": "100", "currency_code": "GBP"}
    r = client.post(f"{A}/external/engagements/X1/invoices", headers=hr, json=inv)
    assert r.status_code == 422 and "frozen" in r.text
    rid = client.post(f"{A}/external/engagements/X1/reapprove", headers=hr).json()["approval_request_id"]
    # terms change while the re-approval is pending -> that approval is voided, not applied to unseen terms
    bigger = big | {"rate": "1000"}
    client.post(f"{A}/external/engagements/X1/terms", headers=hr, json={"effective_from": "2099-02-01", "reason": "again", "terms": bigger})
    assert client.get(f"{A}/approvals/requests/{rid}", headers=hr).json()["status"] == "cancelled"
    approve_all(client, db, client.post(f"{A}/external/engagements/X1/reapprove", headers=hr).json()["approval_request_id"])
    assert client.post(f"{A}/external/engagements/X1/invoices", headers=hr, json=inv).status_code == 201


def test_currency_switch_cannot_dodge_the_approved_ceiling(client, db, draft, fin):
    hr = draft
    go_active(client, hr, fin, db=db)
    jpy = eng_body()["terms"] | {"currency_code": "JPY", "rate": "100", "expected_units": "100000"}  # 10,000,000 JPY
    client.post(f"{A}/external/engagements/X1/terms", headers=hr, json={"effective_from": "2024-06-01", "reason": "fx", "terms": jpy})
    alerts = client.get(f"{A}/external/alerts?as_at=2024-07-01", headers=hr).json()
    assert any(a["type"] == "reapproval_required" for a in alerts)  # no FX path -> assumed over, not silently fine
