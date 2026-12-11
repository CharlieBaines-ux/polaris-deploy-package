"""HR cost-component file (annual on-top costs per employee id) feeds the reconciliation's HR side."""
import csv
import io

import pytest

from app.core.permissions import Role
from tests.conftest import auth, employee_payload, make_user
from tests.test_reconciliation import A, BASE, hr_emp, load, recon

COLS = ["employee_id", "salary_currency", "cost_effective_date", "employer_social_security_annual",
        "employer_pension_annual", "target_bonus_annual", "benefits_total_annual", "other_allowances_annual",
        "other_employment_costs_annual"]
ROW = {"employee_id": "E001", "salary_currency": "GBP", "cost_effective_date": "2026-01-01",
       "employer_social_security_annual": "6000", "employer_pension_annual": "2400", "target_bonus_annual": "12000",
       "benefits_total_annual": "1200", "other_allowances_annual": "600", "other_employment_costs_annual": "300"}


def hr_file(rows, extra=None):
    cols = COLS + (extra or [])
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for r in rows:
        w.writerow([r.get(c, "x") for c in cols])
    return buf.getvalue().encode()


def upload(client, h, rows, extra=None):
    return client.post(f"{A}/imports/hr_cost_components/preview", headers=h,
                       files={"file": ("hr.csv", io.BytesIO(hr_file(rows, extra)))})


@pytest.fixture
def fin(client, db):
    make_user(db, "fin@x.com", Role.FINANCE)
    return auth(client, "fin@x.com")


def commit(client, h, r):
    assert r.json()["error_count"] == 0, r.json()["errors"]
    return client.post(f"{A}/imports/jobs/{r.json()['job_id']}/commit", headers=h)


def test_extra_columns_of_the_hr_file_are_ignored(client, hr, fin):
    hr_emp(client, hr, "E001")
    r = upload(client, fin, [ROW], extra=["employee_name", "role_level"])
    assert r.status_code == 201 and r.json()["error_count"] == 0


def test_a_missing_required_column_is_refused(client, fin):
    bad = b"employee_id,salary_currency\nE001,GBP\n"
    r = client.post(f"{A}/imports/hr_cost_components/preview", headers=fin, files={"file": ("h.csv", io.BytesIO(bad))})
    assert r.status_code == 422 and "Missing" in r.json()["detail"]


def test_only_finance_may_load_cost_components(client, hr):
    assert upload(client, hr, [ROW]).status_code == 403


@pytest.mark.parametrize("over, field", [
    ({"employee_id": "NOPE"}, "employee_id"), ({"salary_currency": "EUR"}, "salary_currency"),
    ({"target_bonus_annual": "-5"}, "target_bonus_annual"), ({"cost_effective_date": "soon"}, "cost_effective_date"),
])
def test_row_errors(client, hr, fin, over, field):
    hr_emp(client, hr, "E001")
    j = upload(client, fin, [{**ROW, **over}]).json()
    assert j["error_count"] == 1 and j["errors"][0]["field"] == field


def test_loaded_amounts_become_the_hr_basis_for_reconciliation(client, hr, fin):
    hr_emp(client, hr, "E001")
    assert commit(client, fin, upload(client, fin, [ROW])).status_code == 200
    # amounts are annual actuals: 6000/12 = 500, 12000/12 = 1000 a month; Finance bonus is 1500
    load(client, fin, [{"employee_id": "E001", **BASE, "employer_social_security": "500", "employer_pension": "200",
                        "bonus": "1500", "benefits": "100", "other_allowances": "50", "other_employment_costs": "25"}])
    rep = recon(client, fin)
    assert [(i["code"], i["field"]) for i in rep["issues"]] == [("component_variance", "bonus")]


def test_loading_twice_is_refused(client, hr, fin):
    hr_emp(client, hr, "E001")
    assert commit(client, fin, upload(client, fin, [ROW])).status_code == 200
    j = upload(client, fin, [ROW]).json()
    assert j["error_count"] == 1 and "already" in j["errors"][0]["message"]
