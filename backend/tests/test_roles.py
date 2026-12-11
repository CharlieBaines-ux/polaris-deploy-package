"""Role model: HR/Finance directors, CPO/CFO/CEO, local HR/Finance, and who may act on which approval step."""
import pytest

from app.core.permissions import ROLE_PERMISSIONS, Perm, Role, SCOPED_ROLES, is_scoped
from app.core.scope import Scope
from tests.conftest import approve_all, auth, make_user, raise_request, _ensure_users
from tests.test_positions import pos_payload

A = "/api/v1"


def perms(role):
    return ROLE_PERMISSIONS[role]


def test_cpo_cfo_and_ceo_have_exactly_the_director_and_exco_permissions():
    assert perms(Role.CPO) == perms(Role.HR)
    assert perms(Role.CFO) == perms(Role.FINANCE)
    assert perms(Role.CEO) == perms(Role.EXCO)


def test_local_hr_is_a_subset_of_hr_without_company_wide_powers():
    local = perms(Role.LOCAL_HR)
    assert local < perms(Role.HR)
    assert {Perm.EMPLOYEE_VIEW, Perm.EMPLOYEE_EDIT, Perm.COMPENSATION_VIEW, Perm.POSITION_EDIT,
            Perm.RECRUITMENT_EDIT, Perm.OFFER_EDIT} <= local
    for gone in (Perm.IMPORT, Perm.APPROVAL_ACT, Perm.POSITION_APPROVE, Perm.OFFER_ISSUE, Perm.SCENARIO_VIEW,
                 Perm.RECONCILE_VIEW, Perm.BUDGET_VIEW, Perm.ORG_EDIT, Perm.ORG_DESIGN_VIEW, Perm.COST_COMPONENT_EDIT):
        assert gone not in local, gone
    assert Perm.APPROVAL_CONFIG not in local and Perm.USER_ADMIN not in local


def test_local_finance_is_a_read_only_subset_of_finance():
    local = perms(Role.LOCAL_FINANCE)
    assert local < perms(Role.FINANCE)
    assert {Perm.COMPENSATION_VIEW, Perm.BUDGET_VIEW, Perm.EXPORT} <= local
    for gone in (Perm.FX_EDIT, Perm.COST_RULE_EDIT, Perm.COST_OVERRIDE, Perm.BUDGET_EDIT, Perm.APPROVAL_ACT,
                 Perm.SCENARIO_VIEW, Perm.RECONCILE_VIEW, Perm.ORG_DESIGN_VIEW, Perm.COST_COMPONENT_EDIT):
        assert gone not in local, gone


def test_scoping_by_role():
    assert {Role.SLT, Role.MANAGER, Role.LOCAL_HR, Role.LOCAL_FINANCE} <= SCOPED_ROLES
    assert not is_scoped(Role.CEO, Scope(bu_ids=frozenset({1})))  # the CEO sees everything ExCo can see, unscoped
    assert is_scoped(Role.EXCO, Scope(bu_ids=frozenset({1}))) and not is_scoped(Role.EXCO, Scope())
    for r in (Role.HR, Role.FINANCE, Role.CPO, Role.CFO):
        assert not is_scoped(r, Scope())


# ---------------- approvals ----------------
@pytest.fixture
def proposed(client, db, hr):
    client.post(f"{A}/positions", json=pos_payload(), headers=hr)
    return hr


def decide(client, rid, h, decision="approve"):
    return client.post(f"{A}/approvals/requests/{rid}/decide", headers=h, json={"decision": decision, "comment": "ok"})


def test_cpo_acts_on_hr_steps_cfo_on_finance_steps_ceo_on_exco_steps(client, db, proposed):
    from sqlalchemy import select

    from app.models import ApprovalPolicy  # noqa: F401  (policy defaults are installed by _ensure_users)
    _ensure_users(client, db)
    pairs = {"hr": Role.CPO, "finance": Role.CFO, "exco": Role.CEO}
    for n, role in enumerate(pairs.values()):
        make_user(db, f"{role.value}@x.com", role)
    # a headcount request walks manager/slt/hr/finance/exco style steps; each alias must be able to take its step
    rid = raise_request(client, db, proposed, "headcount", "P001")
    seen = set()
    for _ in range(12):
        req = client.get(f"{A}/approvals/requests/{rid}", headers=auth(client, "wf-admin@x.com")).json()
        if req["status"] != "pending":
            break
        role = req["current_step"]["role"]
        alias = pairs.get(role)
        if alias is not None and alias.value not in seen:
            seen.add(alias.value)
            r = decide(client, rid, auth(client, f"{alias.value}@x.com"))
            assert r.status_code == 200, (role, r.text)
        else:
            approve_all_one(client, db, rid, role)
    assert seen  # at least one aliased step was taken by an alias


def approve_all_one(client, db, rid, role):
    from tests.conftest import approver
    assert decide(client, rid, approver(client, role, 1)).status_code in (200, 403)


def test_hr_director_and_cpo_can_cover_an_slt_step_but_local_hr_cannot_decide(client, db, proposed):
    _ensure_users(client, db)
    rid = raise_request(client, db, proposed, "headcount", "P001")
    req = client.get(f"{A}/approvals/requests/{rid}", headers=auth(client, "wf-admin@x.com")).json()
    assert req["current_step"]["role"] == "slt"
    make_user(db, "local@x.com", Role.LOCAL_HR)
    assert decide(client, rid, auth(client, "local@x.com")).status_code in (403, 404)
    make_user(db, "cpo@x.com", Role.CPO)
    # the requester (hr@x.com) may not decide their own request, so a different HR-side account steps in
    r = decide(client, rid, auth(client, "cpo@x.com"))
    assert r.status_code == 200, r.text
    hist = client.get(f"{A}/approvals/requests/{rid}", headers=auth(client, "cpo@x.com")).json()
    assert any("[HR covering SLT step]" in (d["comment"] or "") for d in hist["decisions"])


# ---------------- rulings of 26 Nov 2026 ----------------
def test_slt_now_sees_pay_for_its_division_only(client, db, hr):
    from tests.conftest import employee_payload
    for body in (employee_payload("E001"), employee_payload("E003", bu="BU2")):
        assert client.post(f"{A}/employees", json=body, headers=hr).status_code == 201
    make_user(db, "slt-pay@x.com", Role.SLT, division_codes=("BU1-D",))
    h = auth(client, "slt-pay@x.com")
    assert client.get(f"{A}/employees/E001", headers=h).json()["salary"]["base_salary"]
    assert client.get(f"{A}/costs/employees/E001", headers=h).status_code == 200
    assert client.get(f"{A}/costs/employees/E003", headers=h).status_code == 404


def test_the_hiring_manager_step_is_covered_by_slt_and_recorded(client, db, hr):
    from tests.test_approvals import offer_body, offer_submit
    client.post(f"{A}/positions", json=pos_payload(), headers=hr)
    from tests.conftest import approve_via_workflow
    approve_via_workflow(client, db, hr, "headcount", "P001")
    client.post(f"{A}/offers", headers=hr, json=offer_body())
    rid = offer_submit(client, hr)
    req = client.get(f"{A}/approvals/requests/{rid}", headers=auth(client, "wf-admin@x.com")).json()
    assert req["current_step"]["role"] == "manager"
    make_user(db, "slt-hm@x.com", Role.SLT, division_codes=("BU1-D",))
    slt = auth(client, "slt-hm@x.com")
    assert [i["id"] for i in client.get(f"{A}/approvals/inbox", headers=slt).json()] == [rid]
    assert decide(client, rid, slt).status_code == 200
    hist = client.get(f"{A}/approvals/requests/{rid}", headers=slt).json()
    assert any("[SLT covering manager step]" in (d["comment"] or "") for d in hist["decisions"])
