"""Local HR and Local Finance: the same screens as their directors, limited to the legal entities they are
responsible for, with no company-wide views and no company-wide powers."""
import pytest
from sqlalchemy import select

from app.core.permissions import Role
from app.models import LegalEntity, User, UserScopeAssignment
from tests.conftest import approve_via_workflow, auth, employee_payload, make_user
from tests.test_finance import PERIOD, approve_budget, fin, line, make_budget, year  # noqa: F401  (fixtures)
from tests.test_positions import pos_payload

A = "/api/v1"


def emp(eid, entity="E-UK", country="GB"):
    body = employee_payload(eid)
    body["assignment"] = {**body["assignment"], "legal_entity": entity, "country": country}
    return body


def pos(pid, entity="E-UK", country="GB"):
    body = pos_payload(pid)
    body["baseline"]["assignment"] = {**body["baseline"]["assignment"], "legal_entity": entity, "country": country}
    return body


@pytest.fixture
def org(client, db, hr):
    """Same business unit, two legal entities: E-UK (E001, P001) and E-US (E002, P002)."""
    r = client.post(f"{A}/organisation/legal-entities", headers=hr, json={"code": "E-US", "name": "US Inc", "parent_code": "US"})
    assert r.status_code == 201, r.text
    client.post(f"{A}/organisation/work-locations", headers=hr, json={"code": "NYC", "name": "New York", "parent_code": "US"})
    for body in (emp("E001"), emp("E002", "E-US", "US")):
        assert client.post(f"{A}/employees", json=body, headers=hr).status_code == 201, body
    for body in (pos("P001"), pos("P002", "E-US", "US")):
        assert client.post(f"{A}/positions", json=body, headers=hr).status_code == 201, body
    return hr


@pytest.fixture
def local_hr(client, db, org):
    make_user(db, "lhr@x.com", Role.LOCAL_HR, entity_codes=("E-UK",))
    return auth(client, "lhr@x.com")


@pytest.fixture
def local_fin(client, db, org):
    make_user(db, "lfin@x.com", Role.LOCAL_FINANCE, entity_codes=("E-UK",))
    return auth(client, "lfin@x.com")


def ids(rows, key="employee_id"):
    return sorted(r[key] for r in rows)


# ---------------- Local HR ----------------
def test_local_hr_sees_only_its_entity(client, local_hr, org):
    assert ids(client.get(f"{A}/employees", headers=local_hr).json()["items"]) == ["E001"]
    assert client.get(f"{A}/employees/E002", headers=local_hr).status_code == 404
    assert client.get(f"{A}/employees/E001", headers=local_hr).status_code == 200
    assert ids(client.get(f"{A}/positions", headers=local_hr).json(), "position_id") == ["P001"]
    assert client.get(f"{A}/positions/P002", headers=local_hr).status_code == 404
    assert ids(client.get(f"{A}/employees", headers=org).json()["items"]) == ["E001", "E002"]


def test_local_hr_sees_pay_for_its_entity_only(client, local_hr, org):
    e = client.get(f"{A}/employees/E001", headers=local_hr).json()
    assert e["salary"]["base_salary"]
    assert client.get(f"{A}/costs/employees/E002", headers=local_hr).status_code == 404


def test_local_hr_dashboard_reports_and_alerts_stay_in_the_entity(client, db, local_hr, org):
    assert client.get(f"{A}/dashboard/executive?as_at=2024-06-30", headers=local_hr).json()["workforce"]["headcount"] == 1
    rows = client.get(f"{A}/reports/employee_listing?as_at=2024-06-30", headers=local_hr).json()
    assert [r["employee_id"] for r in rows["rows"]] == ["E001"]
    approve_via_workflow(client, db, org, "headcount", "P001")
    approve_via_workflow(client, db, org, "headcount", "P002")
    refs = [a["reference"] for a in client.get(f"{A}/alerts?as_at=2024-06-30", headers=local_hr).json()["alerts"]]
    assert "P002" not in refs


def test_local_hr_can_write_inside_its_entity_only(client, local_hr, org):
    # new people come in through recruitment, offer approval and starters: no direct create for a local login
    r = client.post(f"{A}/employees", json=emp("E010"), headers=local_hr)
    assert r.status_code == 403 and "recruitment" in r.text
    assert client.post(f"{A}/employees", json=emp("E011", "E-US", "US"), headers=local_hr).status_code in (403, 404)
    assert client.get(f"{A}/employees/E010", headers=org).status_code == 404  # nothing was created
    assert client.post(f"{A}/employees/E002/lifecycle/notice", json={"expected_leave_date": "2099-01-31"},
                       headers=local_hr).status_code == 404
    assert client.post(f"{A}/positions", json=pos("P010"), headers=local_hr).status_code == 201
    assert client.post(f"{A}/positions", json=pos("P011", "E-US", "US"), headers=local_hr).status_code in (403, 404)
    body = pos("P001")["baseline"]
    assert client.post(f"{A}/positions/P002/baseline", headers=local_hr,
                       json={"effective_from": "2024-06-01", "baseline": body, "reason": "x"}).status_code == 404
    moved = pos("P001", "E-US", "US")["baseline"]  # cannot pull a seat out to another entity either
    assert client.post(f"{A}/positions/P001/baseline", headers=local_hr,
                       json={"effective_from": "2024-06-01", "baseline": moved, "reason": "x"}).status_code in (403, 404)


def test_local_hr_cannot_raise_a_movement_for_or_into_another_entity(client, local_hr, org):
    base = {"kind": "assignment", "effective_from": "2024-07-01", "reason": "r"}
    assert client.post(f"{A}/movements", headers=local_hr,
                       json={**base, "employee_id": "E002", "change": {"grade": "G6"}}).status_code == 404
    assert client.post(f"{A}/movements", headers=local_hr,
                       json={**base, "employee_id": "E001", "change": {"legal_entity": "E-US", "country": "US",
                                                                       "work_location": "NYC"}}).status_code in (403, 404)


@pytest.mark.parametrize("method,path", [
    ("get", "/scenarios"), ("get", "/reconciliation?period=2024-06"), ("get", "/org-design/structure"),
    ("get", "/scorecards/slt/units"), ("get", "/finance/years"), ("get", "/org-design/proposals"),
    ("get", "/admin/audit"), ("post", "/imports/preview"),
])
def test_local_hr_has_no_company_wide_views(client, local_hr, method, path):
    assert getattr(client, method)(f"{A}{path}", headers=local_hr).status_code in (403, 404, 405, 422) and \
        getattr(client, method)(f"{A}{path}", headers=local_hr).status_code != 200


def test_local_hr_cannot_decide_approvals_or_configure_policy(client, db, local_hr, org):
    assert client.put(f"{A}/approvals/policies/headcount", headers=local_hr, json={"steps": []}).status_code == 403
    assert client.get(f"{A}/approvals/inbox", headers=local_hr).json() == []


def test_local_roles_without_an_entity_see_nothing(client, db, org):
    make_user(db, "nobody@x.com", Role.LOCAL_HR)
    h = auth(client, "nobody@x.com")
    assert client.get(f"{A}/employees", headers=h).json()["items"] == []
    assert client.get(f"{A}/positions", headers=h).json() == []


def test_a_whole_unit_row_does_not_scope_a_local_role(client, db, org):
    from app.models import BusinessUnit
    u = make_user(db, "lhr-bu@x.com", Role.LOCAL_HR)
    bu = db.scalars(select(BusinessUnit).where(BusinessUnit.code == "BU1")).one()
    db.add(UserScopeAssignment(user_id=u.id, business_unit_id=bu.id))
    db.commit()
    assert client.get(f"{A}/employees", headers=auth(client, "lhr-bu@x.com")).json()["items"] == []


# ---------------- Local Finance ----------------
def test_local_finance_sees_only_its_entity_and_cannot_write(client, db, local_fin, org):
    assert ids(client.get(f"{A}/employees", headers=local_fin).json()["items"]) == ["E001"]
    assert client.get(f"{A}/costs/employees/E002", headers=local_fin).status_code == 404
    assert client.get(f"{A}/costs/employees/E001", headers=local_fin).status_code == 200
    assert client.put(f"{A}/fx/policies/staff_cost", headers=local_fin,
                      json={"rate_type": "monthly_average", "max_age_days": 400}).status_code == 403
    assert client.post(f"{A}/finance/years", headers=local_fin, json={"label": "Y", "start_date": "2026-01-01"}).status_code == 403


def test_local_finance_budget_lines_are_limited_to_its_entity(client, db, local_fin, org, year, fin):
    ref = make_budget(client, fin, [line(amount="1000", legal_entity="E-UK"), line(amount="500", legal_entity="E-US"),
                                    line(amount="300")])  # a line with no entity belongs to no local scope
    approve_budget(client, db, fin, ref)
    seen = client.get(f"{A}/finance/budgets/{ref}", headers=local_fin).json()
    assert seen["lines"] == 1
    assert [i["amount"] for i in seen["line_items"]] == ["1000.00"]
    assert client.get(f"{A}/finance/budgets/{ref}", headers=fin).json()["lines"] == 3
    d = client.get(f"{A}/finance/variance?year=FY-T&group_by=business_unit&currency=GBP", headers=local_fin).json()
    i = d["periods"].index(PERIOD)
    assert [g["budget"][i] for g in d["groups"]] == ["1000.00"]


def test_entities_can_be_assigned_through_the_scope_table(client, db, org):
    u = make_user(db, "x@x.com", Role.LOCAL_FINANCE, entity_codes=("E-UK", "E-US"))
    rows = db.execute(select(UserScopeAssignment.legal_entity_id, UserScopeAssignment.business_unit_id)
                      .where(UserScopeAssignment.user_id == u.id)).all()
    assert len(rows) == 2 and all(bu is None for _, bu in rows)
    uk = db.scalars(select(LegalEntity).where(LegalEntity.code == "E-UK")).one()
    assert (uk.id, None) in rows
    assert db.scalars(select(User).where(User.email == "x@x.com")).one()


def test_company_wide_position_and_cost_rule_views_are_not_for_entity_scoped_logins(client, local_hr, local_fin, org):
    for h in (local_hr, local_fin):
        assert client.get(f"{A}/positions/reconciliation", headers=h).status_code == 403
        assert client.get(f"{A}/costs/rules", headers=h).status_code == 403
    assert client.get(f"{A}/positions/reconciliation", headers=org).status_code == 200
    assert client.get(f"{A}/costs/rules", headers=org).status_code == 200


def test_forecast_assumptions_are_withheld_from_scoped_callers(client, db, local_fin, org):
    from app.models import ForecastVersion
    db.add(ForecastVersion(forecast_ref="FC-9", start_period="2026-01", horizon_months=12, currency_code="GBP",
                           assumptions={"growth": "x"}, warnings=["w"], fx_notes=["n"], headcount=[1], planned_headcount=[0],
                           created_by=__import__("uuid").uuid4()))
    db.commit()
    rows = client.get(f"{A}/finance/forecasts", headers=local_fin).json()
    assert rows and all(r["assumptions"] == {} for r in rows)
