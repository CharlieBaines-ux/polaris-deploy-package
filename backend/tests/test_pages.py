"""Each login's tabs: the API says which pages a role sees, and the UI shows only those."""
import pytest

from app.core.pages import PAGES, pages_for
from app.core.permissions import Role
from tests.conftest import auth, make_user

A = "/api/v1"


def paths(role, entity_scoped=False):
    return {p["path"] for p in pages_for(role, entity_scoped)}


def test_admin_sees_only_administration_and_logins():
    assert paths(Role.ADMIN) == {"/administration", "/logins"}


def test_viewer_sees_no_pages():
    assert paths(Role.VIEWER) == set()


def test_hr_director_sees_the_full_hr_set_but_not_logins():
    p = paths(Role.HR)
    assert {"/employees", "/organisation-design", "/administration",
            "/hiring", "/budgets"} <= p
    assert "/logins" not in p


def test_finance_director_sees_finance_pages():
    p = paths(Role.FINANCE)
    assert {"/budgets", "/employees", "/organisation-design", "/external-workforce"} <= p
    assert "/logins" not in p


def test_cpo_and_cfo_see_what_their_directors_see_and_ceo_what_exco_sees():
    assert paths(Role.CPO) == paths(Role.HR)
    assert paths(Role.CFO) == paths(Role.FINANCE)
    assert paths(Role.CEO) == paths(Role.EXCO)


def test_exco_sees_money_pages_but_not_hr_admin_pages():
    p = paths(Role.EXCO)
    assert {"/dashboard", "/employees", "/budgets", "/organisation-design"} <= p
    assert "/logins" not in p


def test_slt_sees_its_division_pages_with_pay_but_no_budget_or_company_wide_pages():
    p = paths(Role.SLT)
    assert {"/dashboard", "/employees", "/positions", "/hiring", "/organisation-design"} <= p
    assert "/budgets" not in p


def test_managers_have_no_pages():
    assert paths(Role.MANAGER) == set()


def test_local_hr_is_a_watered_down_hr_with_no_company_wide_tabs():
    p = paths(Role.LOCAL_HR, entity_scoped=True)
    assert {"/employees", "/positions", "/hiring"} <= p
    assert not {"/organisation-design", "/budgets",
                "/logins"} & p
    assert paths(Role.LOCAL_HR, entity_scoped=True) < paths(Role.HR)


def test_local_finance_sees_costs_and_budgets_but_not_approvals_or_company_wide_tabs():
    p = paths(Role.LOCAL_FINANCE, entity_scoped=True)
    assert {"/budgets", "/employees", "/administration"} <= p
    assert "/organisation-design" not in p


def test_every_page_a_role_sees_is_one_of_the_known_pages():
    known = {p.path for p in PAGES}
    for role in Role:
        assert paths(role) <= known and paths(role, True) <= known


@pytest.mark.parametrize("role", [r for r in Role if r != Role.MANAGER])
def test_me_returns_the_same_pages(client, db, role):
    make_user(db, f"{role.value}@x.com", role)
    me = client.get(f"{A}/auth/me", headers=auth(client, f"{role.value}@x.com")).json()
    entity = role in (Role.LOCAL_HR, Role.LOCAL_FINANCE)
    assert [p["path"] for p in me["pages"]] == [p["path"] for p in pages_for(role, entity)]
