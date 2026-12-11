"""Scenario planning (spec 16.4): model changes without touching live records; versioned and access-controlled."""
from datetime import date
from decimal import Decimal

import pytest

from app.core.permissions import Role
from tests.conftest import auth, employee_payload, make_user
from tests.test_external import contractor, eng_body, go_active

A = "/api/v1"
Y = date.today().year + 1  # a full future year: no partial current month in the horizon
START = f"{Y}-01"


def p(month: int) -> str:
    return f"{Y}-{month:02d}"


@pytest.fixture
def fin(client, db):
    make_user(db, "fin@x.com", Role.FINANCE)
    return auth(client, "fin@x.com")


@pytest.fixture
def staff(client, hr):
    for eid, bu, sal in (("E001", "BU1", "60000"), ("E002", "BU2", "120000")):
        body = employee_payload(eid, bu=bu, compensation={"base_salary": sal, "currency_code": "GBP"})
        assert client.post(f"{A}/employees", json=body, headers=hr).status_code == 201
    return hr


def create(client, h, **over):
    body = {"name": "Test plan", "description": "", "start_period": START, "horizon_months": 12,
            "currency": "GBP", "confidential": False, **over}
    r = client.post(f"{A}/scenarios", headers=h, json=body)
    assert r.status_code == 201, r.text
    return r.json()["scenario_ref"]


def change(client, h, ref, change_type, period=START, expect=201, **params):
    r = client.post(f"{A}/scenarios/{ref}/changes", headers=h,
                    json={"change_type": change_type, "period": period, "params": params})
    assert r.status_code == expect, r.text
    return r.json()


def run(client, h, ref):
    r = client.post(f"{A}/scenarios/{ref}/run", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def D(x) -> Decimal:
    return Decimal(x)


def month(res, i, side="scenario"):
    return res["periods"][i][side]


# ---------------- baseline and changes ----------------
def test_no_changes_means_scenario_equals_baseline(client, staff):
    res = run(client, staff, create(client, staff))
    m = month(res, 0)
    assert m["headcount"] == 2 and D(m["fte"]) == 2
    assert D(m["employee_cost"]) == D("15000.00")  # (60,000 + 120,000) / 12
    assert res["periods"][0]["baseline"] == m
    assert D(res["summary"]["annualised_impact"]) == 0 and D(res["summary"]["period_impact"]) == 0


def test_add_headcount_from_a_month(client, staff):
    ref = create(client, staff)
    change(client, staff, ref, "add_headcount", p(4), count=2, business_unit="BU1", division="BU1-D",
           department="BU1-DEP", country="GB", legal_entity="E-UK", job_title="Analyst", base_salary="30000",
           fte="1.0", currency_code="GBP")
    res = run(client, staff, ref)
    assert month(res, 2)["headcount"] == 2 and month(res, 3)["headcount"] == 4
    assert D(res["summary"]["annualised_impact"]) == D("60000.00")
    assert D(res["summary"]["period_impact"]) == D("45000.00")  # 2 x 2,500 x 9 months


def test_remove_employee_with_configured_exit_cost(client, staff):
    ref = create(client, staff)
    change(client, staff, ref, "remove_employees", p(7), employee_ids=["E002"], exit_cost="10000", exit_cost_currency="GBP")
    res = run(client, staff, ref)
    assert month(res, 5)["headcount"] == 2 and month(res, 6)["headcount"] == 1
    assert D(month(res, 6)["one_off"]) == D("10000.00")
    assert D(res["summary"]["annualised_impact"]) == D("-120000.00")
    assert D(res["summary"]["period_impact"]) == D("-50000.00")  # -10,000 x 6 months + 10,000 exit


def test_salary_and_fte_changes(client, staff):
    ref = create(client, staff)
    change(client, staff, ref, "salary_change", START, employee_ids=["E001"], pct="10")
    change(client, staff, ref, "fte_change", p(7), employee_id="E002", fte="0.5")
    res = run(client, staff, ref)
    assert D(month(res, 0)["employee_cost"]) == D("15500.00")
    assert D(month(res, 6)["fte"]) == D("1.5")
    assert D(res["summary"]["annualised_impact"]) == D("-54000.00")  # +6,000 - 60,000


def test_moving_a_department_regroups_cost_without_changing_totals(client, staff):
    ref = create(client, staff)
    change(client, staff, ref, "move_org", START, employee_ids=["E001"], business_unit="BU2", division="BU2-D",
           department="BU2-DEP")
    res = run(client, staff, ref)
    by = {r["business_unit"]: r for r in res["by_business_unit"]}
    assert D(by["BU1"]["scenario_annual"]) == 0 and D(by["BU2"]["scenario_annual"]) == D("180000.00")
    assert D(res["summary"]["annualised_impact"]) == 0


def test_remove_position_removes_its_occupant(client, db, staff):
    from app.models import EmployeeAssignment, Employee
    from sqlalchemy import select

    emp = db.scalars(select(Employee).where(Employee.employee_id == "E001")).one()
    db.scalars(select(EmployeeAssignment).where(EmployeeAssignment.employee_pk == emp.id)).one().position_id = "P-1"
    db.commit()
    ref = create(client, staff)
    change(client, staff, ref, "remove_position", START, position_id="P-1")
    assert D(run(client, staff, ref)["summary"]["annualised_impact"]) == D("-60000.00")


def test_change_of_country_allocation_reapplies_that_countrys_rules(client, staff, fin):
    r = client.post(f"{A}/costs/rules", headers=fin, json={"country": "US", "component": "employer_pension",
                    "method": "percent_of_base", "rate": "0.05", "effective_from": "2024-01-01", "reason": "t"})
    assert r.status_code == 201, r.text
    ref = create(client, staff)
    change(client, staff, ref, "change_allocation", START, employee_ids=["E001"], country="US", legal_entity="E-UK")
    assert D(run(client, staff, ref)["summary"]["annualised_impact"]) == D("3000.00")  # 5% of 60,000


def test_contractor_reduction_and_replacement(client, db, hr, fin):
    contractor(client, hr)
    end = f"{Y}-12-31"
    body = eng_body(start_date=f"{Y - 1}-01-01", terms={**eng_body()["terms"], "end_date": end, "expected_units": "240"})
    assert client.post(f"{A}/external/engagements", headers=hr, json=body).status_code == 201
    go_active(client, hr, fin, db=db)
    ref = create(client, hr)
    base = run(client, hr, ref)
    ext = D(month(base, 0)["external_cost"])
    assert ext > 0
    change(client, hr, ref, "reduce_contractor_spend", p(4), engagement_id="X1", pct="50")
    res = run(client, hr, ref)
    assert abs(D(month(res, 3)["external_cost"]) - ext / 2) <= D("0.01")
    ref2 = create(client, hr)
    change(client, hr, ref2, "replace_external", p(4), engagement_id="X1", business_unit="BU1", division="BU1-D",
           department="BU1-DEP", country="GB", legal_entity="E-UK", job_title="Engineer", base_salary="48000",
           fte="1.0", currency_code="GBP")
    res2 = run(client, hr, ref2)
    assert D(month(res2, 3)["external_cost"]) == 0 and month(res2, 3)["headcount"] == 1
    assert D(month(res2, 3)["employee_cost"]) == D("4000.00")


def test_budget_variance_against_the_approved_budget(client, db, staff, fin):
    from tests.test_finance import approve_budget, make_budget

    assert client.post(f"{A}/finance/years", headers=fin, json={"label": "FY-N", "start_date": f"{Y}-01-01"}).status_code == 201
    ref_b = make_budget(client, fin, [{"period": START, "category": "employee_cost", "business_unit": "BU1",
                                       "currency_code": "GBP", "amount": "14000"}], label="FY-N")
    approve_budget(client, db, fin, ref_b)
    res = run(client, staff, create(client, staff))
    first = res["periods"][0]
    assert D(first["budget"]) == D("14000.00") and D(first["budget_variance"]) == D("1000.00")


# ---------------- live records, validation, access, versioning ----------------
def test_running_a_scenario_never_changes_live_records(client, staff):
    ref = create(client, staff)
    change(client, staff, ref, "salary_change", START, employee_ids=["E001"], pct="50")
    change(client, staff, ref, "remove_employees", START, employee_ids=["E002"])
    change(client, staff, ref, "move_org", START, employee_ids=["E001"], business_unit="BU2", division="BU2-D",
           department="BU2-DEP")
    before = client.get(f"{A}/employees/E001", headers=staff).json()
    run(client, staff, ref)
    after = client.get(f"{A}/employees/E001", headers=staff).json()
    assert before == after
    assert client.get(f"{A}/employees/E002", headers=staff).json()["lifecycle_status"] == "active"


@pytest.mark.parametrize("ctype, period, params", [
    ("remove_employees", START, {"employee_ids": ["NOPE"]}),
    ("fte_change", START, {"employee_id": "E001", "fte": "3"}),
    ("add_headcount", START, {"count": 1, "business_unit": "XX", "division": "BU1-D", "department": "BU1-DEP",
                              "country": "GB", "legal_entity": "E-UK", "job_title": "A", "base_salary": "1",
                              "fte": "1", "currency_code": "GBP"}),
    ("salary_change", f"{Y + 2}-01", {"employee_ids": ["E001"], "pct": "5"}),
    ("teleport", START, {}),
])
def test_invalid_changes_are_refused(client, staff, ctype, period, params):
    ref = create(client, staff)
    change(client, staff, ref, ctype, period, expect=422, **params)


def test_horizon_and_period_validation(client, staff):
    for over in ({"horizon_months": 6}, {"horizon_months": 25}, {"start_period": "2026-13"}, {"currency": "gbp"}):
        r = client.post(f"{A}/scenarios", headers=staff, json={"name": "x", "start_period": START, "horizon_months": 12,
                                                               "currency": "GBP", **over})
        assert r.status_code == 422


def test_roles(client, db, staff):
    ref = create(client, staff)
    make_user(db, "x@x.com", Role.EXCO)
    exco = auth(client, "x@x.com")
    assert client.get(f"{A}/scenarios/{ref}", headers=exco).status_code == 200
    assert client.post(f"{A}/scenarios/{ref}/run", headers=exco).status_code == 403
    make_user(db, "m@x.com", Role.SLT, ("BU1",))
    assert client.get(f"{A}/scenarios", headers=auth(client, "m@x.com")).status_code == 403


def test_confidential_scenarios_are_limited_to_named_participants(client, db, staff):
    ref = create(client, staff, confidential=True)
    make_user(db, "hr2@x.com", Role.HR)
    hr2 = auth(client, "hr2@x.com")
    assert client.get(f"{A}/scenarios/{ref}", headers=hr2).status_code == 404
    assert ref not in [s["scenario_ref"] for s in client.get(f"{A}/scenarios", headers=hr2).json()]
    assert client.put(f"{A}/scenarios/{ref}/participants", headers=hr2, json={"emails": ["hr2@x.com"]}).status_code == 404
    r = client.put(f"{A}/scenarios/{ref}/participants", headers=staff, json={"emails": ["hr2@x.com"]})
    assert r.status_code == 200, r.text
    assert client.get(f"{A}/scenarios/{ref}", headers=hr2).status_code == 200
    assert client.put(f"{A}/scenarios/{ref}/participants", headers=staff,
                      json={"emails": ["nobody@x.com"]}).status_code == 422
    # a participant may branch a version, but the owner stays the owner and only the owner names participants
    v2 = client.post(f"{A}/scenarios/{ref}/versions", headers=hr2).json()
    make_user(db, "hr3@x.com", Role.HR)
    hr3 = auth(client, "hr3@x.com")
    assert client.put(f"{A}/scenarios/{v2['scenario_ref']}/participants", headers=hr2,
                      json={"emails": ["hr3@x.com"]}).status_code == 403
    assert client.get(f"{A}/scenarios/{v2['scenario_ref']}", headers=hr3).status_code == 404
    assert client.post(f"{A}/scenarios/{ref}/changes", headers=hr3, json={"change_type": "fte_change", "period": START,
                       "params": {"employee_id": "E001", "fte": "0.5"}}).status_code == 404


def test_final_versions_are_frozen_and_new_versions_copy_changes(client, staff):
    ref = create(client, staff)
    change(client, staff, ref, "salary_change", START, employee_ids=["E001"], pct="10")
    assert client.post(f"{A}/scenarios/{ref}/finalise", headers=staff).status_code == 200
    change(client, staff, ref, "salary_change", START, expect=409, employee_ids=["E001"], pct="5")
    assert client.delete(f"{A}/scenarios/{ref}/changes/1", headers=staff).status_code == 409
    r = client.post(f"{A}/scenarios/{ref}/versions", headers=staff)
    assert r.status_code == 201, r.text
    v2 = r.json()
    assert v2["version"] == 2 and v2["status"] == "draft" and v2["family_ref"] == ref and len(v2["changes"]) == 1
    assert client.delete(f"{A}/scenarios/{v2['scenario_ref']}/changes/1", headers=staff).status_code == 204
    assert len(client.get(f"{A}/scenarios/{ref}", headers=staff).json()["changes"]) == 1
    assert len(client.get(f"{A}/scenarios/{ref}", headers=staff).json()["versions"]) == 2


def test_audit_log_records_scenario_activity_without_amounts(client, db, staff):
    from app.models import AuditEvent
    from sqlalchemy import select

    ref = create(client, staff)
    change(client, staff, ref, "salary_change", START, employee_ids=["E001"], pct="10")
    run(client, staff, ref)
    rows = [e for e in db.scalars(select(AuditEvent)) if e.object_type == "scenario"]
    assert {e.action for e in rows} >= {"create", "add_change", "run"}
    assert all("60000" not in str(e.after) and "15500" not in str(e.after) for e in rows)


def test_confidential_plans_keep_change_details_out_of_the_audit_log(client, db, staff):
    from app.models import AuditEvent
    from sqlalchemy import select

    ref = create(client, staff, confidential=True)
    change(client, staff, ref, "remove_employees", START, employee_ids=["E002"])
    rows = [e for e in db.scalars(select(AuditEvent)) if e.object_type == "scenario" and e.object_id == ref]
    assert rows and all("remove_employees" not in str(e.after) for e in rows)


def test_a_scenario_holds_a_bounded_number_of_changes(client, staff, monkeypatch):
    from app.api.v1 import scenarios as api

    monkeypatch.setattr(api, "MAX_CHANGES", 2)
    ref = create(client, staff)
    for _ in range(2):
        change(client, staff, ref, "fte_change", START, employee_id="E001", fte="0.5")
    change(client, staff, ref, "fte_change", START, expect=422, employee_id="E001", fte="0.5")


def test_changes_apply_in_month_order_not_entry_order(client, staff):
    ref = create(client, staff)
    change(client, staff, ref, "fte_change", p(7), employee_id="E002", fte="0.5")
    change(client, staff, ref, "fte_change", p(4), employee_id="E002", fte="0.8")
    res = run(client, staff, ref)
    assert D(month(res, 3)["fte"]) == D("1.8") and D(month(res, 6)["fte"]) == D("1.5")


def test_one_off_exit_costs_are_not_counted_against_the_budget(client, db, staff, fin):
    from tests.test_finance import approve_budget, make_budget

    assert client.post(f"{A}/finance/years", headers=fin, json={"label": "FY-N", "start_date": f"{Y}-01-01"}).status_code == 201
    ref_b = make_budget(client, fin, [{"period": p(7), "category": "employee_cost", "business_unit": "BU1",
                                       "currency_code": "GBP", "amount": "5000"}], label="FY-N")
    approve_budget(client, db, fin, ref_b)
    ref = create(client, staff)
    change(client, staff, ref, "remove_employees", p(7), employee_ids=["E002"], exit_cost="10000", exit_cost_currency="GBP")
    res = run(client, staff, ref)
    assert D(res["periods"][6]["budget_variance"]) == D("0.00")  # 5,000 recurring vs 5,000 budget
    assert D(res["summary"]["one_off_total"]) == D("10000.00")


def test_annualised_impact_uses_full_monthly_run_rate(client, staff, db):
    from app.services import employee_service as emp_svc

    emp_svc.set_notice(db, emp_svc.get_employee(db, "E002"), date(Y, 12, 15))
    db.commit()
    ref = create(client, staff)
    change(client, staff, ref, "salary_change", START, employee_ids=["E001"], pct="10")
    # E002 leaves mid-December anyway, so only E001's rise counts in the run-rate after the horizon
    assert D(run(client, staff, ref)["summary"]["annualised_impact"]) == D("6000.00")
