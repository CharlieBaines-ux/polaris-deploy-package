"""Scope by role: ExCo manage a business unit, SLT members manage a division inside it.

BU1 has two divisions here (BU1-D and BU1-E). An SLT member of BU1-D must see BU1-D and nothing else, not the rest of
BU1; an ExCo user scoped to BU1 sees all of BU1."""
import pytest
from sqlalchemy import select

from app.core.permissions import Role
from app.core.scope import Scope
from app.models import AuditEvent, BusinessUnit, Division, User, UserScopeAssignment
from tests.conftest import (
    _ensure_users, approve_via_workflow, auth, employee_payload, make_user, raise_request,
)
from tests.test_external import alloc, contractor, eng_body, go_active
from tests.test_positions import pos_payload

A = "/api/v1"


def emp(eid, division="BU1-D", dep="BU1-DEP", bu="BU1"):
    body = employee_payload(eid, bu=bu)
    body["assignment"] = {**body["assignment"], "division": division, "department": dep}
    return body


def pos(pid, division="BU1-D", dep="BU1-DEP"):
    body = pos_payload(pid)
    body["baseline"]["assignment"] = {**body["baseline"]["assignment"], "division": division, "department": dep}
    return body


@pytest.fixture
def org(client, db, hr):
    """BU1: division D (E001, P001) and division E (E002, P002); BU2: E003."""
    assert client.post(f"{A}/organisation/divisions", headers=hr,
                       json={"code": "BU1-E", "name": "Division E", "parent_code": "BU1"}).status_code == 201
    assert client.post(f"{A}/organisation/departments", headers=hr,
                       json={"code": "BU1-E-DEP", "name": "Dep E", "parent_code": "BU1-E"}).status_code == 201
    for body in (emp("E001"), emp("E002", "BU1-E", "BU1-E-DEP"), emp("E003", bu="BU2", division="BU2-D", dep="BU2-DEP")):
        assert client.post(f"{A}/employees", json=body, headers=hr).status_code == 201, body
    for body in (pos("P001"), pos("P002", "BU1-E", "BU1-E-DEP")):
        assert client.post(f"{A}/positions", json=body, headers=hr).status_code == 201
    return hr


@pytest.fixture
def slt_d(client, db, org):
    make_user(db, "slt-d@x.com", Role.SLT, division_codes=("BU1-D",))
    return auth(client, "slt-d@x.com")


@pytest.fixture
def exco_bu1(client, db, org):
    make_user(db, "exco1@x.com", Role.EXCO, ("BU1",))
    return auth(client, "exco1@x.com")


def ids(rows, key="employee_id"):
    return sorted(r[key] for r in rows)


# ---------------- who gets what scope ----------------
def test_scope_object_checks_the_pair_and_never_widens_a_division_to_its_unit():
    bu, div, other = "bu", "div", "other"
    s = Scope(division_ids=frozenset({div}))
    assert s.allows(bu, div) and not s.allows(bu, other)
    assert (bu, div) in s and (bu, other) not in s
    assert bu not in s  # a check that only knows the business unit does not match a division scope
    assert Scope(bu_ids=frozenset({bu})).allows(bu, other)


def test_slt_scope_is_its_divisions_and_exco_scope_is_its_business_units(client, db, org, slt_d, exco_bu1):
    me = client.get(f"{A}/auth/me", headers=slt_d).json()
    assert me["scope_business_unit_ids"] == [] and len(me["scope_division_ids"]) == 1
    me = client.get(f"{A}/auth/me", headers=exco_bu1).json()
    assert len(me["scope_business_unit_ids"]) == 1 and me["scope_division_ids"] == []


def test_a_whole_unit_assignment_on_an_slt_user_is_never_widened(client, db, org):
    u = make_user(db, "old-slt@x.com", Role.SLT)
    bu = db.scalars(select(BusinessUnit).where(BusinessUnit.code == "BU1")).one()
    db.add(UserScopeAssignment(user_id=u.id, business_unit_id=bu.id))  # legacy row: BU only, no division
    db.commit()
    h = auth(client, "old-slt@x.com")
    assert client.get(f"{A}/employees", headers=h).json()["items"] == []
    assert client.get(f"{A}/employees/E001", headers=h).status_code == 404


# ---------------- admin creates scoped users ----------------
def test_admin_creates_slt_with_division_and_exco_with_business_unit(client, db, org):
    make_user(db, "admin@x.com", Role.ADMIN)
    ad = auth(client, "admin@x.com")
    pw = "correct-horse-battery"
    r = client.post(f"{A}/admin/users", headers=ad, json={"email": "s@x.com", "password": pw, "role": "slt",
                                                           "division_codes": ["BU1-D"]})
    assert r.status_code == 201, r.text
    row = db.execute(select(UserScopeAssignment.business_unit_id, UserScopeAssignment.division_id)
                     .join(User, User.id == UserScopeAssignment.user_id).where(User.email == "s@x.com")).one()
    div = db.scalars(select(Division).where(Division.code == "BU1-D")).one()
    assert row == (div.business_unit_id, div.id)
    assert client.post(f"{A}/admin/users", headers=ad, json={"email": "e@x.com", "password": pw, "role": "exco",
                                                              "business_unit_codes": ["BU1"]}).status_code == 201
    scope = [e.after["scope"] for e in db.scalars(select(AuditEvent).where(AuditEvent.object_type == "user"))
             if e.after and "scope" in e.after]
    assert ["BU1-D"] in scope and ["BU1"] in scope


@pytest.mark.parametrize("body,needle", [
    ({"role": "slt"}, "division"),
    ({"role": "slt", "business_unit_codes": ["BU1"]}, "division"),
    ({"role": "slt", "division_codes": ["NOPE"]}, "Unknown division"),
    ({"role": "exco", "division_codes": ["BU1-D"]}, "SLT"),
    ({"role": "manager", "division_codes": ["BU1-D"]}, "Managers do not have access"),
])
def test_admin_refuses_a_scope_that_does_not_fit_the_role(client, db, org, body, needle):
    make_user(db, "admin@x.com", Role.ADMIN)
    r = client.post(f"{A}/admin/users", headers=auth(client, "admin@x.com"),
                    json={"email": "n@x.com", "password": "correct-horse-battery", **body})
    assert r.status_code == 422 and needle in r.text, r.text
    assert db.scalars(select(User).where(User.email == "n@x.com")).first() is None


# ---------------- people and positions ----------------
def test_slt_sees_only_its_division_while_exco_sees_the_whole_unit(client, org, slt_d, exco_bu1):
    assert ids(client.get(f"{A}/employees", headers=slt_d).json()["items"]) == ["E001"]
    assert ids(client.get(f"{A}/employees", headers=exco_bu1).json()["items"]) == ["E001", "E002"]
    assert client.get(f"{A}/employees/E002", headers=slt_d).status_code == 404  # same unit, other division
    assert client.get(f"{A}/employees/E001", headers=slt_d).status_code == 200
    assert client.get(f"{A}/employees/E002", headers=exco_bu1).status_code == 200
    assert client.get(f"{A}/employees/E003", headers=exco_bu1).status_code == 404


def test_positions_are_limited_to_the_division(client, org, slt_d, exco_bu1):
    assert ids(client.get(f"{A}/positions", headers=slt_d).json(), "position_id") == ["P001"]
    assert ids(client.get(f"{A}/positions", headers=exco_bu1).json(), "position_id") == ["P001", "P002"]
    assert client.get(f"{A}/positions/P002", headers=slt_d).status_code == 404
    assert client.get(f"{A}/positions/P002/history", headers=slt_d).status_code == 404
    assert client.get(f"{A}/positions/P001", headers=slt_d).status_code == 200


def test_vacancies_follow_the_division(client, db, org, slt_d):
    for pid in ("P001", "P002"):
        approve_via_workflow(client, db, org, "headcount", pid)
        assert client.post(f"{A}/recruitment/vacancies", json={"position_id": pid, "fte": "1.0"},
                           headers=org).status_code == 201
    rows = client.get(f"{A}/recruitment/vacancies", headers=slt_d).json()
    assert ids(rows, "position_id") == ["P001"]
    assert client.get(f"{A}/recruitment/vacancies/VAC-00002", headers=slt_d).status_code == 404


# ---------------- approvals ----------------
def test_slt_approves_only_requests_in_its_division(client, db, org, slt_d):
    _ensure_users(client, db)
    r1 = raise_request(client, db, org, "headcount", "P001")
    r2 = raise_request(client, db, org, "headcount", "P002")
    inbox = [i["id"] for i in client.get(f"{A}/approvals/inbox", headers=slt_d).json()]
    assert inbox == [r1]
    assert client.get(f"{A}/approvals/requests/{r2}", headers=slt_d).status_code == 404
    r = client.post(f"{A}/approvals/requests/{r2}/decide", headers=slt_d, json={"decision": "approve", "comment": "x"})
    assert r.status_code in (403, 404)
    r = client.post(f"{A}/approvals/requests/{r1}/decide", headers=slt_d, json={"decision": "approve", "comment": "ok"})
    assert r.status_code == 200, r.text


def test_a_delegate_must_manage_the_items_division(client, db, org):
    """SLT in BU1-E cannot be delegated BU1-D items even though both sit in BU1."""
    make_user(db, "slt-d2@x.com", Role.SLT, division_codes=("BU1-D",))
    make_user(db, "slt-e@x.com", Role.SLT, division_codes=("BU1-E",))
    delegator, delegate = auth(client, "slt-d2@x.com"), auth(client, "slt-e@x.com")
    rid = raise_request(client, db, org, "headcount", "P001")
    from datetime import date, timedelta
    d = client.post(f"{A}/approvals/delegations", headers=delegator,
                    json={"delegate_email": "slt-e@x.com", "valid_from": date.today().isoformat(),
                          "valid_to": (date.today() + timedelta(days=5)).isoformat()})
    if d.status_code in (200, 201):  # creating it may itself be refused; either way the delegate cannot act
        r = client.post(f"{A}/approvals/requests/{rid}/decide", headers=delegate, json={"decision": "approve"})
        assert r.status_code in (403, 404)


# ---------------- org design, scorecards, dashboard, alerts, reports ----------------
def find(node, level, code):
    if node["level"] == level and node["code"] == code:
        return node
    for c in node["children"]:
        if (hit := find(c, level, code)) is not None:
            return hit
    return None


def test_org_design_shows_the_slt_member_its_division_inside_its_unit(client, org, slt_d, exco_bu1):
    t = client.get(f"{A}/org-design/structure?as_at=2024-06-30", headers=slt_d).json()
    bu1 = find(t["tree"], "business_unit", "BU1")
    assert [c["code"] for c in bu1["children"]] == ["BU1-D"] and bu1["headcount"] == 1
    assert [c["code"] for c in t["tree"]["children"]] == ["BU1"]
    assert find(t["tree"], "division", "BU1-E") is None
    t = client.get(f"{A}/org-design/structure?as_at=2024-06-30", headers=exco_bu1).json()
    assert [c["code"] for c in find(t["tree"], "business_unit", "BU1")["children"]] == ["BU1-D", "BU1-E"]
    ok = client.get(f"{A}/org-design/structure/division/BU1-D/reporting-lines?as_at=2024-06-30", headers=slt_d)
    assert ok.status_code == 200 and ok.json()["total"] == 1
    for path in ("division/BU1-E", "business_unit/BU2", "department/BU1-E-DEP"):
        assert client.get(f"{A}/org-design/structure/{path}/reporting-lines", headers=slt_d).status_code == 404


def test_scorecard_is_a_division_for_slt_and_a_unit_for_exco(client, org, slt_d, exco_bu1):
    url = f"{A}/scorecards/slt"
    units = client.get(f"{url}/units", headers=slt_d).json()["units"]
    assert units == [{"code": "BU1", "name": "BU1", "whole_unit": False,
                      "divisions": [{"code": "BU1-D", "name": "Div"}]}]
    d = client.get(f"{url}?business_unit=BU1&division=BU1-D", headers=slt_d).json()
    assert d["workforce"]["headcount"] == 1 and d["division"]["code"] == "BU1-D"
    assert client.get(f"{url}?business_unit=BU1&division=BU1-E", headers=slt_d).status_code == 404
    assert client.get(f"{url}?business_unit=BU1", headers=slt_d).status_code == 404
    whole = client.get(f"{url}?business_unit=BU1", headers=exco_bu1).json()
    assert whole["workforce"]["headcount"] == 2 and whole["division"] is None
    one = client.get(f"{url}?business_unit=BU1&division=BU1-E", headers=exco_bu1).json()
    assert one["workforce"]["headcount"] == 1
    assert client.get(f"{url}?business_unit=BU1&division=BU2-D", headers=exco_bu1).status_code == 404


def test_dashboard_alerts_and_reports_stay_inside_the_division(client, db, org, slt_d):
    dash = client.get(f"{A}/dashboard/executive?as_at=2024-06-30", headers=slt_d).json()
    assert dash["workforce"]["headcount"] == 1
    listing = client.get(f"{A}/reports/employee_listing?as_at=2024-06-30", headers=slt_d).json()
    assert [r["employee_id"] for r in listing["rows"]] == ["E001"] and listing["total"] == 1
    hc = client.get(f"{A}/reports/headcount_fte?as_at=2024-06-30&group_by=division", headers=slt_d).json()
    assert [r["group"] for r in hc["rows"]] == ["BU1-D"]
    approve_via_workflow(client, db, org, "headcount", "P001")
    approve_via_workflow(client, db, org, "headcount", "P002")
    items = client.get(f"{A}/alerts?as_at=2024-06-30", headers=slt_d).json()["alerts"]
    assert items and all(i.get("reference") != "P002" for i in items)


# ---------------- external workforce ----------------
def test_external_engagements_follow_the_allocation_division(client, db, org, slt_d, exco_bu1):
    contractor(client, org)
    client.post(f"{A}/external/engagements", headers=org, json=eng_body())
    make_user(db, "fin@x.com", Role.FINANCE)
    go_active(client, org, auth(client, "fin@x.com"), db=db)  # 100% BU1-D
    url = f"{A}/external/engagements/X1?as_at=2024-06-01"
    assert client.get(url, headers=slt_d).status_code == 200
    make_user(db, "slt-e@x.com", Role.SLT, division_codes=("BU1-E",))
    assert client.get(url, headers=auth(client, "slt-e@x.com")).status_code == 404  # same unit, other division
    assert client.get(url, headers=exco_bu1).status_code == 200


# ---------------- review fixes ----------------
def test_slt_sees_only_its_own_allocation_lines_of_a_split_engagement(client, db, org, slt_d):
    contractor(client, org)
    client.post(f"{A}/external/engagements", headers=org, json=eng_body())
    lines = [{"business_unit": "BU1", "division": div, "department": dep, "legal_entity": "E-UK", "country": "GB",
              "cost_centre": "CC1", "percent": pct} for div, dep, pct in
             (("BU1-D", "BU1-DEP", "60"), ("BU1-E", "BU1-E-DEP", "40"))]
    assert alloc(org, client, lines=lines).status_code == 200
    make_user(db, "fin@x.com", Role.FINANCE)
    go_active_split(client, db, org)
    one = client.get(f"{A}/external/engagements/X1?as_at=2024-06-01", headers=slt_d).json()
    assert [a["division"] for a in one["allocations"]] == ["BU1-D"] and one["allocations_hidden"] == 1
    listed = client.get(f"{A}/external/engagements?as_at=2024-06-01", headers=slt_d).json()
    assert [[a["division"] for a in e["allocations"]] for e in listed] == [["BU1-D"]]
    full = client.get(f"{A}/external/engagements/X1?as_at=2024-06-01", headers=org).json()
    assert len(full["allocations"]) == 2 and full["allocations_hidden"] == 0


def go_active_split(client, db, hr):
    from tests.conftest import _ensure_users, approve_all
    _ensure_users(client, db)
    r = client.post(f"{A}/external/engagements/X1/submit", headers=hr)
    assert r.status_code == 201, r.text
    approve_all(client, db, r.json()["approval_request_id"])
    assert client.post(f"{A}/external/engagements/X1/activate", headers=hr).status_code == 200


def test_a_transfer_needs_an_approver_who_manages_the_destination_too(client, db, org):
    make_user(db, "cfg@x.com", Role.ADMIN)
    pol = {"steps": [{"step_key": "slt", "name": "SLT", "approver_role": "slt", "condition": None}]}
    assert client.put(f"{A}/approvals/policies/movement", json=pol, headers=auth(client, "cfg@x.com")).status_code == 200
    ref = client.post(f"{A}/movements", headers=org, json={
        "employee_id": "E001", "kind": "assignment", "effective_from": "2024-07-01", "reason": "move",
        "change": {"division": "BU1-E", "department": "BU1-E-DEP"}})
    assert ref.status_code == 201, ref.text
    sub = client.post(f"{A}/movements/{ref.json()['movement_ref']}/submit", headers=org)
    assert sub.status_code == 201, sub.text
    rid = sub.json()["approval_request_id"]
    make_user(db, "slt-from@x.com", Role.SLT, division_codes=("BU1-D",))
    make_user(db, "slt-to@x.com", Role.SLT, division_codes=("BU1-E",))
    for who in ("slt-from@x.com", "slt-to@x.com"):  # origin only, destination only: neither covers both ends
        r = client.post(f"{A}/approvals/requests/{rid}/decide", headers=auth(client, who),
                        json={"decision": "approve", "comment": "ok"})
        assert r.status_code in (403, 404), (who, r.text)
    make_user(db, "slt-both@x.com", Role.SLT, division_codes=("BU1-D", "BU1-E"))
    r = client.post(f"{A}/approvals/requests/{rid}/decide", headers=auth(client, "slt-both@x.com"),
                    json={"decision": "approve", "comment": "ok"})
    assert r.status_code == 200, r.text


def test_an_exco_user_with_only_division_rows_is_scoped_to_nothing_not_the_company(client, db, org):
    u = make_user(db, "odd-exco@x.com", Role.EXCO)
    div = db.scalars(select(Division).where(Division.code == "BU1-D")).one()
    db.add(UserScopeAssignment(user_id=u.id, business_unit_id=div.business_unit_id, division_id=div.id))
    db.commit()
    h = auth(client, "odd-exco@x.com")
    assert client.get(f"{A}/employees", headers=h).json()["items"] == []
    assert client.get(f"{A}/employees/E001", headers=h).status_code == 404


def test_business_unit_codes_are_refused_for_roles_that_do_not_use_them(client, db, org):
    make_user(db, "admin@x.com", Role.ADMIN)
    r = client.post(f"{A}/admin/users", headers=auth(client, "admin@x.com"),
                    json={"email": "h@x.com", "password": "correct-horse-battery", "role": "hr",
                          "business_unit_codes": ["BU1"]})
    assert r.status_code == 422 and "ExCo and managers" in r.text


def test_approval_list_is_not_cut_short_by_requests_the_caller_cannot_see(client, db, org, slt_d):
    r1 = raise_request(client, db, org, "headcount", "P001")
    raise_request(client, db, org, "headcount", "P002")  # newer, outside the SLT's division
    ids_ = [r["id"] for r in client.get(f"{A}/approvals/requests?limit=1", headers=slt_d).json()]
    assert ids_ == [r1]
