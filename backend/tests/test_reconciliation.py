"""Finance payroll-cost import and HR <-> Finance reconciliation, matched on employee id."""
import csv
import io
from datetime import date

import pytest

from app.core.permissions import Role
from app.services import employee_service as emp_svc
from app.services.import_service import TEMPLATES
from tests.conftest import auth, employee_payload, make_user

A = "/api/v1"
PERIOD = "2026-03-01"
BASE = {"period": PERIOD, "currency_code": "GBP", "base_pay": "4166.67", "source": "payroll-march"}
ON_TOP = ("employer_social_security", "employer_pension", "bonus", "benefits", "other_allowances",
          "other_employment_costs")


@pytest.fixture
def fin(client, db):
    make_user(db, "fin@x.com", Role.FINANCE)
    return auth(client, "fin@x.com")


def hr_emp(client, hr, eid, salary="50000", fte="1.0", ccy="GBP", start="2024-01-01"):
    body = employee_payload(eid, start=start, fte=fte, compensation={"base_salary": salary, "currency_code": ccy})
    assert client.post(f"{A}/employees", json=body, headers=hr).status_code == 201


def payroll_csv(rows):
    cols = TEMPLATES["finance_payroll"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for r in rows:
        w.writerow([r.get(c, "") for c in cols])
    return buf.getvalue().encode()


def load(client, h, rows, expect_errors=0):
    r = client.post(f"{A}/imports/finance_payroll/preview", headers=h,
                    files={"file": ("p.csv", io.BytesIO(payroll_csv(rows)))})
    assert r.status_code == 201, r.text
    j = r.json()
    assert j["error_count"] == expect_errors, j["errors"]
    if not expect_errors:
        c = client.post(f"{A}/imports/jobs/{j['job_id']}/commit", headers=h)
        assert c.status_code == 200, c.text
    return j


def recon(client, h, period="2026-03", **q):
    r = client.get(f"{A}/reconciliation", headers=h, params={"period": period, **q})
    assert r.status_code == 200, r.text
    return r.json()


def codes(report, eid=None):
    return sorted(i["code"] for i in report["issues"] if eid is None or i["employee_id"] == eid)


# ---------------- import ----------------
def test_template_lists_monthly_and_on_top_columns():
    cols = TEMPLATES["finance_payroll"]
    assert cols[:4] == ["employee_id", "period", "currency_code", "base_pay"]
    assert set(ON_TOP) <= set(cols) and "total_cost" in cols


def test_only_finance_may_load_payroll_costs(client, hr, fin):
    r = client.post(f"{A}/imports/finance_payroll/preview", headers=hr,
                    files={"file": ("p.csv", io.BytesIO(payroll_csv([{"employee_id": "E1", **BASE}])))})
    assert r.status_code == 403


def test_valid_file_previews_then_commits(client, hr, fin):
    hr_emp(client, hr, "E001")
    j = load(client, fin, [{"employee_id": "E001", **BASE, "employer_pension": "250", "total_cost": "4416.67"}])
    assert j["warnings"] == []
    # re-loading the same employee and period is refused (create-only)
    again = client.post(f"{A}/imports/finance_payroll/preview", headers=fin,
                        files={"file": ("p.csv", io.BytesIO(payroll_csv([{"employee_id": "E001", **BASE}])))}).json()
    assert again["error_count"] == 1 and "already" in again["errors"][0]["message"]


@pytest.mark.parametrize("over, field", [
    ({"period": "2026-03-15"}, "period"),
    ({"period": "March"}, "period"),
    ({"base_pay": "-1"}, "base_pay"),
    ({"base_pay": "abc"}, "base_pay"),
    ({"currency_code": "pound"}, "currency_code"),
    ({"employee_id": ""}, "employee_id"),
    ({"employer_pension": "100", "total_cost": "9999"}, "total_cost"),
])
def test_row_errors_are_flagged(client, fin, over, field):
    j = load(client, fin, [{"employee_id": "E001", **BASE, **over}], expect_errors=1)
    assert j["errors"][0]["field"] == field and j["errors"][0]["row"] == 2


def test_duplicate_rows_in_one_file_are_errors(client, fin):
    j = load(client, fin, [{"employee_id": "E001", **BASE}, {"employee_id": "E001", **BASE}], expect_errors=1)
    assert "Duplicate" in j["errors"][0]["message"]


def test_month_only_period_is_accepted(client, hr, fin):
    hr_emp(client, hr, "E001")
    load(client, fin, [{"employee_id": "E001", **BASE, "period": "2026-03"}])
    assert recon(client, fin)["summary"]["matched"] == 1


def test_preview_warns_about_unknown_employee_ids_but_still_allows_the_load(client, fin):
    j = load(client, fin, [{"employee_id": "GHOST", **BASE}])
    assert j["warnings"] and "GHOST" in j["warnings"][0]["message"]


# ---------------- reconciliation ----------------
def test_clean_match_has_no_issues(client, hr, fin):
    hr_emp(client, hr, "E001")
    load(client, fin, [{"employee_id": "E001", **BASE}])
    rep = recon(client, fin)
    assert rep["issues"] == [] and rep["summary"]["matched"] == 1
    assert rep["summary"]["hr_only"] == 0 and rep["summary"]["finance_only"] == 0


def test_records_missing_either_side_are_flagged(client, hr, fin):
    hr_emp(client, hr, "E001")
    hr_emp(client, hr, "E002")
    load(client, fin, [{"employee_id": "E001", **BASE}, {"employee_id": "E999", **BASE}])
    rep = recon(client, fin)
    assert codes(rep, "E002") == ["missing_in_finance"]
    assert codes(rep, "E999") == ["unknown_employee"]
    assert rep["summary"]["hr_only"] == 1 and rep["summary"]["finance_only"] == 1


def test_not_yet_started_and_already_left_are_flagged(client, hr, fin, db):
    hr_emp(client, hr, "FUTURE", start="2026-06-01")
    hr_emp(client, hr, "GONE", start="2024-01-01")
    emp_svc.set_leaver(db, emp_svc.get_employee(db, "GONE"), date(2026, 2, 10))
    db.commit()
    load(client, fin, [{"employee_id": "FUTURE", **BASE}, {"employee_id": "GONE", **BASE}])
    rep = recon(client, fin)
    assert codes(rep, "FUTURE") == ["paid_before_start"]
    assert codes(rep, "GONE") == ["paid_after_leaving"]
    # a leaver with no finance row is expected, not a gap
    assert "missing_in_finance" not in codes(rep, "GONE")


def test_currency_mismatch_is_flagged_and_pay_is_not_compared(client, hr, fin):
    hr_emp(client, hr, "E001")
    load(client, fin, [{"employee_id": "E001", **BASE, "currency_code": "EUR"}])
    assert "currency_mismatch" in codes(recon(client, fin), "E001")
    assert "base_pay_variance" not in codes(recon(client, fin), "E001")


def test_base_pay_variance_uses_fte_and_tolerance(client, hr, fin):
    hr_emp(client, hr, "E001", fte="0.5")  # 50,000 x 0.5 / 12 = 2,083.33
    load(client, fin, [{"employee_id": "E001", **BASE, "base_pay": "4166.67"}])
    rep = recon(client, fin)
    issue = next(i for i in rep["issues"] if i["code"] == "base_pay_variance")
    assert issue["hr_value"] == "2083.33" and issue["finance_value"] == "4166.67" and issue["variance"] == "2083.34"
    assert recon(client, fin, tolerance_pct=150)["issues"] == []


def test_on_top_costs_are_compared_only_where_hr_has_a_basis(client, hr, fin):
    hr_emp(client, hr, "E001")
    r = client.post(f"{A}/costs/employees/E001/components", headers=fin, json={
        "component": "target_bonus", "amount": "12000", "currency_code": "GBP", "effective_from": "2024-01-01",
        "reason": "test"})
    assert r.status_code == 201, r.text
    load(client, fin, [{"employee_id": "E001", **BASE, "bonus": "1500", "benefits": "200"}])
    rep = recon(client, fin)
    var = next(i for i in rep["issues"] if i["code"] == "component_variance")
    assert var["field"] == "bonus" and var["hr_value"] == "1000.00" and var["finance_value"] == "1500.00"
    nb = next(i for i in rep["issues"] if i["code"] == "no_hr_basis")
    assert "benefits" in nb["message"] and nb["severity"] == "info"


def test_missing_monthly_fx_rate_is_reported_per_currency(client, hr, fin):
    hr_emp(client, hr, "E001")
    load(client, fin, [{"employee_id": "E001", **BASE}])
    assert recon(client, fin)["fx_gaps"] == ["GBP"]
    r = client.post(f"{A}/fx/rates", headers=fin, json={
        "base_currency": "GBP", "quote_currency": "USD", "rate_date": "2026-03-31", "rate_type": "monthly_average",
        "rate": "1.27", "source": "test"})
    assert r.status_code == 201, r.text
    assert recon(client, fin)["fx_gaps"] == []


def test_fx_rates_load_through_the_import_centre(client, fin):
    csv = "base_currency,quote_currency,rate_date,rate_type,rate,source\nEUR,USD,2026-03-31,monthly_average,1.08,Treasury\n"
    r = client.post(f"{A}/imports/fx_rates/preview", headers=fin, files={"file": ("fx.csv", io.BytesIO(csv.encode()))})
    assert r.json()["error_count"] == 0
    assert client.post(f"{A}/imports/jobs/{r.json()['job_id']}/commit", headers=fin).status_code == 200


def test_issues_export_to_csv_and_neutralise_formulas(client, hr, fin):
    hr_emp(client, hr, "E001")
    load(client, fin, [{"employee_id": "=cmd()", **BASE}])
    r = client.get(f"{A}/reconciliation/issues.csv", headers=fin, params={"period": "2026-03"})
    assert r.status_code == 200 and r.text.startswith("severity,code,employee_id")
    assert ",=cmd()" not in r.text and "'=cmd()" in r.text


def test_only_hr_and_finance_may_reconcile(client, db, hr, fin):
    assert client.get(f"{A}/reconciliation", headers=hr, params={"period": "2026-03"}).status_code == 200
    make_user(db, "m@x.com", Role.SLT, ("BU1",))
    assert client.get(f"{A}/reconciliation", headers=auth(client, "m@x.com"),
                      params={"period": "2026-03"}).status_code == 403


def test_period_must_be_a_month(client, fin):
    for bad in ("2026-13", "March", "2026-03-15"):
        assert client.get(f"{A}/reconciliation", headers=fin, params={"period": bad}).status_code == 422


def test_decimal_comma_is_rejected_not_read_as_thousands(client, fin):
    j = load(client, fin, [{"employee_id": "E001", **BASE, "base_pay": "4166,67"}], expect_errors=1)
    assert j["errors"][0]["field"] == "base_pay"
    load(client, fin, [{"employee_id": "E002", **BASE, "base_pay": "4,166.67"}])  # real thousands separator


def test_part_month_joiners_are_not_compared_as_full_months(client, hr, fin):
    hr_emp(client, hr, "NEW", start="2026-03-15")
    load(client, fin, [{"employee_id": "NEW", **BASE, "base_pay": "2285.00"}])
    rep = recon(client, fin)
    assert codes(rep, "NEW") == ["partial_month"] and rep["summary"]["hr_total"] == {}


def test_period_year_zero_is_a_validation_error_not_a_500(client, fin):
    assert client.get(f"{A}/reconciliation", headers=fin, params={"period": "0000-01"}).status_code == 422
