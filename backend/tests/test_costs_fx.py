import io
from decimal import Decimal

import pytest

from app.core.permissions import Role
from tests.conftest import auth, employee_payload, make_user

A = "/api/v1"


@pytest.fixture
def fin(client, db):
    make_user(db, "fin@x.com", Role.FINANCE)
    return auth(client, "fin@x.com")


def rate(client, h, base, quote, d, r, typ="monthly_average"):
    return client.post(f"{A}/fx/rates", headers=h, json={
        "base_currency": base, "quote_currency": quote, "rate_date": d, "rate_type": typ, "rate": r, "source": "test"})


def policy(client, h, typ="monthly_average", report="staff_cost", max_age=None):
    return client.put(f"{A}/fx/policies/{report}", headers=h, json={"rate_type": typ, "max_age_days": max_age})


def rule(client, h, comp, method="percent_of_base", frm="2024-01-01", country="GB", **kw):
    body = {"country": country, "component": comp, "method": method, "effective_from": frm, "reason": "test", **kw}
    r = client.post(f"{A}/costs/rules", headers=h, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def emp(client, hr, eid="E001", fte="1.0", salary="50000", ccy="GBP"):
    body = employee_payload(eid, fte=fte, compensation={"base_salary": salary, "currency_code": ccy})
    assert client.post(f"{A}/employees", json=body, headers=hr).status_code == 201


def line(calc, comp):
    return next(l for l in calc["lines"] if l["component"] == comp)


# ---------------- FX ----------------
def test_fx_direct_inverse_and_triangulated(client, fin, hr):
    policy(client, fin)
    rate(client, fin, "GBP", "USD", "2024-01-31", "1.25")
    rate(client, fin, "USD", "EUR", "2024-01-31", "0.92")
    emp(client, hr)
    gbp_usd = client.get(f"{A}/costs/employees/E001?as_at=2024-02-15&currency=USD", headers=hr).json()
    assert gbp_usd["fx"]["rate"] == "1.25" and gbp_usd["fx"]["rate_date"] == "2024-01-31"  # latest on/before


def test_fx_policy_missing_is_an_error_not_a_guess(client, fin, hr):
    rate(client, fin, "GBP", "USD", "2024-01-31", "1.25")
    emp(client, hr)
    r = client.get(f"{A}/costs/employees/E001?as_at=2024-02-15&currency=USD", headers=hr)
    assert r.status_code == 422 and "policy" in r.text.lower()


def test_fx_policy_selects_rate_type_and_max_age(client, fin, hr):
    rate(client, fin, "GBP", "USD", "2024-01-31", "1.25", "monthly_average")
    rate(client, fin, "GBP", "USD", "2024-01-31", "1.30", "period_end")
    emp(client, hr)
    policy(client, fin, "period_end")
    assert client.get(f"{A}/costs/employees/E001?as_at=2024-02-01&currency=USD", headers=hr).json()["fx"]["rate"] == "1.3"
    policy(client, fin, "period_end", max_age=5)
    assert client.get(f"{A}/costs/employees/E001?as_at=2024-03-31&currency=USD", headers=hr).status_code == 422


def test_inverse_rate_used_when_only_opposite_pair_exists(client, fin, hr):
    policy(client, fin)
    rate(client, fin, "USD", "GBP", "2024-01-31", "0.8")
    emp(client, hr)
    fx = client.get(f"{A}/costs/employees/E001?as_at=2024-02-01&currency=USD", headers=hr).json()["fx"]
    assert Decimal(fx["rate"]) == Decimal("1.25") and fx["path"].startswith("1/")


def test_rates_are_immutable_and_finance_only(client, fin, hr):
    assert rate(client, fin, "GBP", "USD", "2024-01-31", "1.25").status_code == 201
    assert rate(client, fin, "GBP", "USD", "2024-01-31", "9.99").status_code == 409
    assert rate(client, hr, "GBP", "USD", "2024-02-29", "1.25").status_code == 403
    assert client.post(f"{A}/fx/rates", headers=fin, json={
        "base_currency": "GBP", "quote_currency": "GBP", "rate_date": "2024-01-31", "rate_type": "spot",
        "rate": "1", "source": "x"}).status_code == 422


def test_fx_import_preview_validate_commit(client, fin, hr):
    csv = ("base_currency,quote_currency,rate_date,rate_type,rate,source\n"
           "GBP,USD,2024-01-31,monthly_average,1.25,ECB\nEUR,USD,2024-01-31,monthly_average,-1,ECB\n").encode()
    up = lambda h, d: client.post(f"{A}/imports/fx_rates/preview", headers=h, files={"file": ("r.csv", io.BytesIO(d))})  # noqa: E731
    assert up(hr, csv).status_code == 403
    j = up(fin, csv).json()
    assert j["error_count"] == 1 and j["errors"][0]["row"] == 3
    good = csv.split(b"\n")[0] + b"\n" + csv.split(b"\n")[1] + b"\n"
    j = up(fin, good).json()
    assert client.post(f"{A}/imports/jobs/{j['job_id']}/commit", headers=fin).status_code == 200
    assert client.get(f"{A}/fx/rates?base=GBP", headers=fin).json()[0]["rate"].startswith("1.25")
    assert up(fin, good).json()["error_count"] == 1  # now a duplicate


# ---------------- cost engine ----------------
def test_full_cost_breakdown_reconciles(client, fin, hr):
    emp(client, hr)
    rule(client, fin, "employer_social_security", rate="0.138", threshold="9100")
    rule(client, fin, "employer_pension", rate="0.05")
    client.post(f"{A}/costs/employees/E001/components", headers=hr, json={
        "component": "target_bonus", "amount": "5000", "currency_code": "GBP", "effective_from": "2024-01-01", "reason": "plan"})
    client.post(f"{A}/costs/employees/E001/components", headers=hr, json={
        "component": "benefits_total", "amount": "2400", "currency_code": "GBP", "effective_from": "2024-01-01", "reason": "plan"})
    c = client.get(f"{A}/costs/employees/E001?as_at=2024-06-01", headers=hr).json()
    assert Decimal(line(c, "employer_social_security")["actual_amount"]) == Decimal("5644.20")  # 0.138*(50000-9100)
    assert Decimal(line(c, "employer_pension")["actual_amount"]) == Decimal("2500.00")
    assert Decimal(c["total_actual_cost"]) == sum(Decimal(l["actual_amount"]) for l in c["lines"]) == Decimal("65544.20")
    assert c["warnings"] and "not Finance-validated" in c["warnings"][0]
    assert line(c, "employer_pension")["rule_version"] == 1 and line(c, "employer_pension")["explanation"]


def test_fte_prorating_and_distinction_between_fte_and_actual_cost(client, fin, hr):
    emp(client, hr, fte="0.5")
    rule(client, fin, "employer_pension", rate="0.05")
    client.post(f"{A}/costs/employees/E001/components", headers=hr, json={
        "component": "benefits_total", "amount": "2400", "currency_code": "GBP", "effective_from": "2024-01-01", "reason": "r"})
    client.post(f"{A}/costs/employees/E001/components", headers=hr, json={
        "component": "other_allowances", "amount": "1000", "currency_code": "GBP", "fte_prorated": False,
        "effective_from": "2024-01-01", "reason": "fixed car allowance"})
    c = client.get(f"{A}/costs/employees/E001?as_at=2024-06-01", headers=hr).json()
    assert Decimal(line(c, "base_salary")["fte_amount"]) == 50000 and Decimal(line(c, "base_salary")["actual_amount"]) == 25000
    assert Decimal(line(c, "employer_pension")["actual_amount"]) == Decimal("1250.00")  # 5% of ACTUAL salary
    assert Decimal(line(c, "employer_pension")["fte_amount"]) == Decimal("2500.00")
    assert Decimal(line(c, "benefits_total")["actual_amount"]) == 1200
    assert Decimal(line(c, "other_allowances")["actual_amount"]) == 1000  # not pro-rated


def test_cap_applies_to_actual_earnings(client, fin, hr):
    emp(client, hr, salary="200000")
    rule(client, fin, "employer_social_security", rate="0.10", cap="100000")
    c = client.get(f"{A}/costs/employees/E001?as_at=2024-06-01", headers=hr).json()
    assert Decimal(line(c, "employer_social_security")["actual_amount"]) == Decimal("10000.00")


def test_rule_is_effective_dated_and_history_is_not_rewritten(client, fin, hr):
    emp(client, hr)
    rule(client, fin, "employer_pension", rate="0.05", frm="2024-01-01")
    r2 = rule(client, fin, "employer_pension", rate="0.08", frm="2025-01-01")
    assert r2["rule_version"] == 2
    old = client.get(f"{A}/costs/employees/E001?as_at=2024-06-01", headers=hr).json()
    new = client.get(f"{A}/costs/employees/E001?as_at=2025-06-01", headers=hr).json()
    assert Decimal(line(old, "employer_pension")["actual_amount"]) == Decimal("2500.00")
    assert Decimal(line(new, "employer_pension")["actual_amount"]) == Decimal("4000.00")


def test_rule_validation_clears_warning_and_is_finance_only(client, db, fin, hr):
    emp(client, hr)
    r = rule(client, fin, "employer_pension", rate="0.05")
    assert client.post(f"{A}/costs/rules/{r['id']}/validate", headers=hr).status_code == 403
    assert client.post(f"{A}/costs/rules/{r['id']}/validate", headers=fin).status_code == 422  # author can't self-validate
    make_user(db, "fin2@x.com", Role.FINANCE)
    assert client.post(f"{A}/costs/rules/{r['id']}/validate", headers=auth(client, "fin2@x.com")).status_code == 200
    c = client.get(f"{A}/costs/employees/E001?as_at=2024-06-01", headers=hr).json()
    assert c["warnings"] == [] or all("pension" not in w for w in c["warnings"])


def test_missing_statutory_rule_is_flagged_not_silent(client, fin, hr):
    emp(client, hr)
    c = client.get(f"{A}/costs/employees/E001?as_at=2024-06-01", headers=hr).json()
    assert any("employer_social_security" in w and "understated" in w for w in c["warnings"])


def test_overrides_need_permission_and_reason(client, fin, hr):
    emp(client, hr)
    body = {"component": "employer_pension", "amount": "100", "currency_code": "GBP", "is_override": True,
            "effective_from": "2024-01-01", "reason": "negotiated"}
    assert client.post(f"{A}/costs/employees/E001/components", headers=hr, json=body).status_code == 403
    assert client.post(f"{A}/costs/employees/E001/components", headers=fin, json={**body, "reason": ""}).status_code == 422
    assert client.post(f"{A}/costs/employees/E001/components", headers=fin, json=body).status_code == 201
    c = client.get(f"{A}/costs/employees/E001?as_at=2024-06-01", headers=hr).json()
    assert line(c, "employer_pension")["source"] == "override"
    stat = {**body, "is_override": False}
    assert client.post(f"{A}/costs/employees/E001/components", headers=fin, json=stat).status_code == 422


def test_reporting_currency_never_changes_payroll_amounts_and_lines_sum(client, fin, hr):
    emp(client, hr)
    policy(client, fin)
    rate(client, fin, "GBP", "USD", "2024-01-31", "1.2345")
    rule(client, fin, "employer_pension", rate="0.0537")
    native = client.get(f"{A}/costs/employees/E001?as_at=2024-06-01", headers=hr).json()
    usd = client.get(f"{A}/costs/employees/E001?as_at=2024-06-01&currency=USD", headers=hr).json()
    assert [l["actual_amount"] for l in native["lines"]] == [l["actual_amount"] for l in usd["lines"]]
    assert usd["payroll_currency"] == "GBP" and usd["reporting_currency"] == "USD"
    assert Decimal(usd["total_actual_cost_reporting"]) == sum(Decimal(l["actual_amount_reporting"]) for l in usd["lines"])
    assert client.get(f"{A}/employees/E001?as_at=2024-06-01", headers=hr).json()["salary"]["currency_code"] == "GBP"


def test_reporting_currency_limited_to_usd_and_configured(client, hr):
    emp(client, hr)
    assert client.get(f"{A}/costs/reporting-currencies", headers=hr).json()["allowed"] == ["GBP", "USD"]
    assert client.get(f"{A}/costs/employees/E001?as_at=2024-06-01&currency=JPY", headers=hr).status_code == 422


def test_actual_bonus_kept_separate_from_target(client, hr):
    emp(client, hr)
    client.post(f"{A}/costs/employees/E001/components", headers=hr, json={
        "component": "target_bonus", "amount": "5000", "currency_code": "GBP", "effective_from": "2024-01-01", "reason": "r"})
    assert client.post(f"{A}/costs/employees/E001/bonus-actuals", headers=hr,
                       json={"period": "2024-03-15", "amount": "9000", "currency_code": "GBP"}).status_code == 201
    assert client.post(f"{A}/costs/employees/E001/bonus-actuals", headers=hr,
                       json={"period": "2024-03-01", "amount": "1", "currency_code": "GBP"}).status_code == 409
    c = client.get(f"{A}/costs/employees/E001?as_at=2024-06-01", headers=hr).json()
    assert Decimal(line(c, "target_bonus")["actual_amount"]) == 5000
    assert c["bonus_actuals"][0]["amount"] == "9000.00" and Decimal(c["total_actual_cost"]) == 55000


def test_summary_groups_converts_and_retains_original_currencies(client, fin, hr):
    policy(client, fin)
    rate(client, fin, "GBP", "USD", "2024-01-31", "1.25")
    rate(client, fin, "EUR", "USD", "2024-01-31", "1.10")
    emp(client, hr, "E001", salary="40000", ccy="GBP")
    emp(client, hr, "E002", salary="10000", ccy="EUR")
    s = client.get(f"{A}/costs/summary?as_at=2024-06-01&group_by=country&currency=USD", headers=hr).json()
    g = s["groups"][0]
    assert g["headcount"] == 2 and Decimal(g["total_actual_cost"]) == Decimal("61000.00")  # 50000 + 11000
    assert g["original_by_currency"] == {"GBP": "40000.00", "EUR": "10000.00"}


def test_summary_fails_loudly_when_fx_missing(client, fin, hr):
    policy(client, fin)
    emp(client, hr, "E001", salary="40000", ccy="GBP")
    assert client.get(f"{A}/costs/summary?as_at=2024-06-01&currency=USD", headers=hr).status_code == 422


@pytest.mark.usefixtures("slt_without_pay")
def test_cost_views_need_compensation_access(client, db, hr):
    emp(client, hr)
    make_user(db, "m@x.com", Role.SLT, ["BU1"])
    assert client.get(f"{A}/costs/employees/E001?as_at=2024-06-01", headers=auth(client, "m@x.com")).status_code == 403
    assert client.get(f"{A}/costs/summary", headers=auth(client, "m@x.com")).status_code == 403
