"""Organisation design (spec 16.3): live structure Group > BU > Division > Department with people, positions,
vacancies, FTE, cost and SLT/ExCo ownership; proposed structures kept apart from live and compared with it."""
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.permissions import Role
from app.models import AuditEvent
from tests.conftest import approve_via_workflow, auth, direct_occupy, employee_payload, make_user
from tests.test_positions import pos_payload

A = "/api/v1"
S = f"{A}/org-design/structure"
P = f"{A}/org-design/proposals"
AS_AT = "as_at=2024-06-30"


def emp(eid, bu="BU1", start="2023-06-01", fte="1.0", **asg):
    body = employee_payload(eid, bu=bu, start=start, fte=fte)
    body["assignment"] = {**body["assignment"], **asg}
    return body


@pytest.fixture
def org(client, db, hr):
    """BU1: E001 (leads, SLT owner S01), E002 (0.5 FTE, reports to E001); BU2: E003. P001 approved in BU1."""
    for body in (emp("S01", bu="BU2", start="2020-01-01", job_title="SLT member"),
                 emp("E001", slt_member_employee_id="S01", job_title="Lead"),
                 emp("E002", fte="0.5", manager_employee_id="E001", slt_member_employee_id="S01"),
                 emp("E003", bu="BU2")):
        assert client.post(f"{A}/employees", json=body, headers=hr).status_code == 201, body
    client.post(f"{A}/positions", json=pos_payload("P001"), headers=hr)
    client.post(f"{A}/positions", json=pos_payload("P002", fte="0.5"), headers=hr)
    approve_via_workflow(client, db, hr, "headcount", "P001")
    approve_via_workflow(client, db, hr, "headcount", "P002")
    direct_occupy(client, "P001", "E001", "2024-02-01")
    r = client.post(f"{A}/recruitment/vacancies", json={"position_id": "P002", "fte": "0.5"}, headers=hr)
    assert r.status_code == 201, r.text
    return hr


def tree(client, h, query=AS_AT):
    r = client.get(f"{S}?{query}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def find(node, level, code):
    if node["level"] == level and node["code"] == code:
        return node
    for c in node["children"]:
        if (hit := find(c, level, code)) is not None:
            return hit
    return None


# ---------------- live structure ----------------
def test_live_structure_is_group_bu_division_department_with_people_and_fte(client, org):
    t = tree(client, org)["tree"]
    assert t["level"] == "group" and [c["code"] for c in t["children"]] == ["BU1", "BU2"]
    bu1 = find(t, "business_unit", "BU1")
    assert [c["code"] for c in bu1["children"]] == ["BU1-D"]
    dep = find(t, "department", "BU1-DEP")
    assert dep["headcount"] == 2 and Decimal(dep["fte"]) == Decimal("1.5")
    assert t["headcount"] == 4 and Decimal(t["fte"]) == Decimal("3.5")


def test_live_structure_shows_positions_vacancies_and_vacant_fte(client, org):
    dep = find(tree(client, org)["tree"], "department", "BU1-DEP")
    assert dep["approved_positions"] == 2 and Decimal(dep["approved_fte"]) == Decimal("1.5")
    assert Decimal(dep["vacant_fte"]) == Decimal("0.5")
    assert dep["open_vacancies"] == 1 and Decimal(dep["vacancy_fte"]) == Decimal("0.5")


def test_live_structure_shows_slt_and_exco_ownership(client, org):
    bu1 = find(tree(client, org)["tree"], "business_unit", "BU1")
    assert bu1["slt_owners"] == [{"employee_id": "S01", "job_title": "SLT member", "headcount": 2}]
    assert bu1["exco_owners"] == []


def test_empty_reference_units_are_shown(client, db, org):
    client.post(f"{A}/organisation/departments", json={"code": "BU1-EMPTY", "name": "Empty", "parent_code": "BU1-D"},
                headers=org)
    dep = find(tree(client, org)["tree"], "department", "BU1-EMPTY")
    assert dep is not None and dep["headcount"] == 0


def test_cost_needs_compensation_view_and_an_fx_basis(client, db, org):
    no_fx = tree(client, org, AS_AT + "&currency=USD")
    assert no_fx["cost_available"] is False and "FX" in no_fx["cost_unavailable_reason"]
    same = tree(client, org, AS_AT + "&currency=GBP")
    if same["cost_available"]:  # GBP payroll reported in GBP needs no conversion
        assert Decimal(find(same["tree"], "department", "BU1-DEP")["cost"]) > 0
    make_user(db, "fin@x.com", Role.FINANCE)
    fin = auth(client, "fin@x.com")
    client.put(f"{A}/fx/policies/staff_cost", headers=fin, json={"rate_type": "monthly_average", "max_age_days": 400})
    client.post(f"{A}/fx/rates", headers=fin, json={"base_currency": "GBP", "quote_currency": "USD",
                                                    "rate_date": "2024-06-01", "rate_type": "monthly_average",
                                                    "rate": "1.25", "source": "t"})
    t = tree(client, fin, AS_AT + "&currency=USD")
    assert t["cost_available"] is True
    dep = find(t["tree"], "department", "BU1-DEP")
    assert Decimal(dep["cost"]) >= Decimal("75000") * Decimal("1.25")  # 1.5 FTE at 50k GBP base, loaded
    assert Decimal(t["tree"]["cost"]) == sum(Decimal(c["cost"]) for c in t["tree"]["children"])


@pytest.mark.usefixtures("slt_without_pay")
def test_scoped_slt_sees_own_units_only_and_no_cost(client, db, org):
    make_user(db, "slt@x.com", Role.SLT, ("BU1",))
    t = tree(client, auth(client, "slt@x.com"), AS_AT + "&currency=GBP")
    assert [c["code"] for c in t["tree"]["children"]] == ["BU1"]
    assert t["tree"]["headcount"] == 2
    assert "cost" not in t["tree"] and t["cost_available"] is False
    assert t["proposals_available"] is False
    assert tree(client, org)["proposals_available"] is True


def test_admin_and_viewer_have_no_access_to_people_figures(client, db, org):
    make_user(db, "admin@x.com", Role.ADMIN)
    make_user(db, "viewer@x.com", Role.VIEWER)
    for email in ("admin@x.com", "viewer@x.com"):
        assert client.get(f"{S}?{AS_AT}", headers=auth(client, email)).status_code == 403


def test_reporting_lines_for_a_unit(client, org):
    r = client.get(f"{S}/department/BU1-DEP/reporting-lines?{AS_AT}", headers=org)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["total"] == 2
    top = {p["employee_id"]: p for p in d["people"]}
    assert top["E002"]["manager_id"] == "E001" and top["E001"]["direct_reports"] == 1
    assert d["roots"] == ["E001"]


def test_reporting_lines_out_of_scope_is_404(client, db, org):
    make_user(db, "slt@x.com", Role.SLT, ("BU1",))
    slt = auth(client, "slt@x.com")
    assert client.get(f"{S}/department/BU2-DEP/reporting-lines?{AS_AT}", headers=slt).status_code == 404
    assert client.get(f"{S}/department/NOPE/reporting-lines?{AS_AT}", headers=slt).status_code == 404
    assert client.get(f"{S}/team/BU1-DEP/reporting-lines?{AS_AT}", headers=slt).status_code == 422


# ---------------- proposals ----------------
def new_proposal(client, h, name="Merge ops"):
    r = client.post(P, json={"name": name, "description": "test"}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["ref"]


def add(client, h, ref, change, status=201):
    r = client.post(f"{P}/{ref}/changes", json=change, headers=h)
    assert r.status_code == status, r.text
    return r.json()


def compare(client, h, ref, query=AS_AT):
    r = client.get(f"{P}/{ref}/compare?{query}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def row(cmp, level, code):
    return next(u for u in cmp["units"] if u["level"] == level and u["code"] == code)


def test_moving_a_department_shows_in_the_comparison_and_leaves_live_alone(client, db, org):
    ref = new_proposal(client, org)
    assert ref.startswith("ORG-")
    add(client, org, ref, {"change_type": "move_unit", "level": "department", "code": "BU1-DEP",
                           "parent_code": "BU2-D"})
    cmp = compare(client, org, ref)
    dep = row(cmp, "department", "BU1-DEP")
    assert "moved" in dep["status"] and dep["live"]["parent_code"] == "BU1-D"
    assert dep["proposed"]["parent_code"] == "BU2-D"
    assert row(cmp, "business_unit", "BU1")["proposed"]["headcount"] == 0
    assert row(cmp, "business_unit", "BU2")["proposed"]["headcount"] == 4
    assert cmp["totals"]["live"]["headcount"] == cmp["totals"]["proposed"]["headcount"] == 4
    # live records untouched
    assert find(tree(client, org)["tree"], "business_unit", "BU1")["headcount"] == 2
    e = client.get(f"{A}/employees/E001?{AS_AT}", headers=org).json()
    assert e["department"] == "BU1-DEP" and e["business_unit"] == "BU1"


def test_proposed_structure_tree(client, org):
    ref = new_proposal(client, org)
    add(client, org, ref, {"change_type": "add_unit", "level": "department", "code": "BU1-NEW", "name": "New",
                           "parent_code": "BU1-D"})
    add(client, org, ref, {"change_type": "move_positions", "position_ids": ["P001"], "department_code": "BU1-NEW"})
    r = client.get(f"{P}/{ref}/structure?{AS_AT}", headers=org)
    assert r.status_code == 200, r.text
    new = find(r.json()["tree"], "department", "BU1-NEW")
    assert new["headcount"] == 1 and new["approved_positions"] == 1  # E001 sits in P001
    cmp = compare(client, org, ref)
    assert row(cmp, "department", "BU1-NEW")["status"] == ["added"]
    assert row(cmp, "department", "BU1-DEP")["proposed"]["headcount"] == 1


def test_merge_rename_and_owner_changes(client, org):
    ref = new_proposal(client, org)
    add(client, org, ref, {"change_type": "merge_unit", "level": "business_unit", "code": "BU2", "into_code": "BU1"})
    add(client, org, ref, {"change_type": "rename_unit", "level": "business_unit", "code": "BU1", "name": "Combined"})
    add(client, org, ref, {"change_type": "set_owner", "level": "business_unit", "code": "BU1",
                           "slt_member_id": "E003"})
    cmp = compare(client, org, ref)
    assert row(cmp, "business_unit", "BU2")["status"] == ["removed"] and row(cmp, "business_unit", "BU2")["proposed"] is None
    bu1 = row(cmp, "business_unit", "BU1")
    assert {"renamed", "changed"} <= set(bu1["status"]) and bu1["proposed"]["name"] == "Combined"
    assert bu1["proposed"]["headcount"] == 4
    assert bu1["proposed"]["slt_owners"] == [{"employee_id": "E003", "job_title": "Analyst", "headcount": 4}]
    assert row(cmp, "division", "BU2-D")["proposed"]["parent_code"] == "BU1"


@pytest.mark.parametrize("change,needle", [
    ({"change_type": "move_unit", "level": "department", "code": "NOPE", "parent_code": "BU2-D"}, "Unknown"),
    ({"change_type": "move_unit", "level": "department", "code": "BU1-DEP", "parent_code": "BU2"}, "Unknown"),
    ({"change_type": "move_unit", "level": "business_unit", "code": "BU1", "parent_code": "X"}, "level"),
    ({"change_type": "add_unit", "level": "division", "code": "BU1-D", "name": "Dup", "parent_code": "BU1"}, "exists"),
    ({"change_type": "remove_unit", "level": "department", "code": "BU1-DEP"}, "empty"),
    ({"change_type": "merge_unit", "level": "department", "code": "BU1-DEP", "into_code": "BU1-DEP"}, "itself"),
    ({"change_type": "move_positions", "position_ids": ["NOPE"], "department_code": "BU2-DEP"}, "Unknown"),
    ({"change_type": "set_owner", "level": "business_unit", "code": "BU1", "exco_id": "NOBODY"}, "Unknown"),
    ({"change_type": "salary_change", "pct": "5"}, ""),
])
def test_invalid_changes_are_refused(client, org, change, needle):
    ref = new_proposal(client, org)
    r = client.post(f"{P}/{ref}/changes", json=change, headers=org)
    assert r.status_code == 422 and needle in r.text, r.text
    assert client.get(f"{P}/{ref}", headers=org).json()["changes"] == []


def test_remove_unit_after_it_is_emptied(client, org):
    ref = new_proposal(client, org)
    add(client, org, ref, {"change_type": "merge_unit", "level": "department", "code": "BU1-DEP",
                           "into_code": "BU2-DEP"})
    add(client, org, ref, {"change_type": "remove_unit", "level": "division", "code": "BU1-D"})
    cmp = compare(client, org, ref)
    assert row(cmp, "division", "BU1-D")["status"] == ["removed"]
    assert row(cmp, "department", "BU2-DEP")["proposed"]["approved_positions"] == 2


def test_deleting_a_change_and_finalising(client, org):
    ref = new_proposal(client, org)
    add(client, org, ref, {"change_type": "rename_unit", "level": "department", "code": "BU1-DEP", "name": "X"})
    add(client, org, ref, {"change_type": "rename_unit", "level": "department", "code": "BU2-DEP", "name": "Y"})
    assert client.delete(f"{P}/{ref}/changes/1", headers=org).status_code == 204
    assert [c["seq"] for c in client.get(f"{P}/{ref}", headers=org).json()["changes"]] == [2]
    assert client.post(f"{P}/{ref}/finalise", headers=org).status_code == 200
    add(client, org, ref, {"change_type": "rename_unit", "level": "department", "code": "BU1-DEP", "name": "Z"}, 409)
    assert client.delete(f"{P}/{ref}/changes/2", headers=org).status_code == 409


def test_change_that_no_longer_applies_is_reported_not_guessed(client, org):
    ref = new_proposal(client, org)
    add(client, org, ref, {"change_type": "add_unit", "level": "department", "code": "LATER", "name": "Later",
                           "parent_code": "BU1-D"})
    client.post(f"{A}/organisation/departments", json={"code": "LATER", "name": "Live now", "parent_code": "BU2-D"},
                headers=org)
    cmp = compare(client, org, ref)
    assert cmp["skipped_changes"] and cmp["skipped_changes"][0]["seq"] == 1
    assert row(cmp, "department", "LATER")["proposed"]["parent_code"] == "BU2-D"
    r = client.post(f"{P}/{ref}/finalise", headers=org)
    assert r.status_code == 409 and "no longer fits" in r.text


def test_proposal_access(client, db, org):
    ref = new_proposal(client, org)
    make_user(db, "fin@x.com", Role.FINANCE)
    make_user(db, "exco@x.com", Role.EXCO)
    make_user(db, "cco@x.com", Role.EXCO, ("BU1",))
    make_user(db, "slt@x.com", Role.SLT, ("BU1",))
    make_user(db, "admin@x.com", Role.ADMIN)
    fin, exco = auth(client, "fin@x.com"), auth(client, "exco@x.com")
    assert client.get(P, headers=fin).status_code == 200 and client.get(f"{P}/{ref}", headers=exco).status_code == 200
    assert client.post(P, json={"name": "x"}, headers=fin).status_code == 403
    assert client.post(f"{P}/{ref}/changes", json={"change_type": "rename_unit", "level": "department",
                                                   "code": "BU1-DEP", "name": "X"}, headers=exco).status_code == 403
    for email in ("cco@x.com", "slt@x.com", "admin@x.com"):
        h = auth(client, email)
        assert client.get(P, headers=h).status_code == 403
        assert client.get(f"{P}/{ref}/compare?{AS_AT}", headers=h).status_code == 403
    assert client.get(f"{P}/ORG-99999", headers=org).status_code == 404


def test_proposal_audit_has_no_plan_details(client, db, org):
    ref = new_proposal(client, org)
    add(client, org, ref, {"change_type": "rename_unit", "level": "department", "code": "BU1-DEP", "name": "Secret"})
    events = db.scalars(select(AuditEvent).where(AuditEvent.object_type == "org_design")).all()
    assert [e.action for e in events] == ["create", "add_change"]
    assert "Secret" not in str([e.after for e in events])
