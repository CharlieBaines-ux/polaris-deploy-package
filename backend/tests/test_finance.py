from datetime import date
from decimal import Decimal

import pytest

from app.core.permissions import Role
from tests.conftest import approve_all, approve_via_workflow, auth, employee_payload, make_user
from tests.test_positions import pos_payload

A = "/api/v1"
F = f"{A}/finance"
POLICY = {"steps": [{"step_key": "finance", "name": "Finance approval", "approver_role": "finance", "condition": None}]}
TODAY = date.today()
START = date(TODAY.year, 1, 1).isoformat()  # financial year = calendar year in these tests (Finance defines it)
PERIOD = f"{TODAY.year}-{TODAY.month:02d}"


@pytest.fixture
def fin(client, db):
    make_user(db, "fin@x.com", Role.FINANCE)
    return auth(client, "fin@x.com")


@pytest.fixture
def year(client, fin):
    r = client.post(f"{F}/years", headers=fin, json={"label": "FY-T", "start_date": START})
    assert r.status_code == 201, r.text
    return r.json()


def line(period=PERIOD, category="employee_cost", amount="1000", bu="BU1", **over):
    return {"period": period, "category": category, "business_unit": bu, "currency_code": "GBP", "amount": amount, **over}


def make_budget(client, h, lines, label="FY-T"):
    r = client.post(f"{F}/budgets", headers=h, json={"year_label": label})
    assert r.status_code == 201, r.text
    ref = r.json()["budget_ref"]
    p = client.put(f"{F}/budgets/{ref}/lines", headers=h, json={"lines": lines})
    assert p.status_code == 200, p.text
    return ref


def configure(client, db):
    from sqlalchemy import select

    from app.models import User

    if not db.scalars(select(User).where(User.email == "cfg@x.com")).first():
        make_user(db, "cfg@x.com", Role.ADMIN)
    r = client.put(f"{A}/approvals/policies/budget", json=POLICY, headers=auth(client, "cfg@x.com"))
    assert r.status_code == 200, r.text


def approve_budget(client, db, h, ref):
    configure(client, db)
    r = client.post(f"{F}/budgets/{ref}/submit", headers=h)
    assert r.status_code == 201, r.text
    return approve_all(client, db, r.json()["approval_request_id"])


# ---- financial years ----
def test_year_must_start_on_the_first_of_a_month_and_not_overlap(client, fin):
    assert client.post(f"{F}/years", headers=fin, json={"label": "X", "start_date": "2026-01-15"}).status_code == 422
    client.post(f"{F}/years", headers=fin, json={"label": "FY-A", "start_date": "2026-04-01"})
    assert client.post(f"{F}/years", headers=fin, json={"label": "FY-B", "start_date": "2026-10-01"}).status_code == 422
    ys = client.get(f"{F}/years", headers=fin).json()
    assert ys[0]["periods"][0] == "2026-04" and ys[0]["periods"][-1] == "2027-03" and len(ys[0]["periods"]) == 12


# ---- budgets ----
def test_budget_lines_are_validated(client, fin, year):
    ref = client.post(f"{F}/budgets", headers=fin, json={"year_label": "FY-T"}).json()["budget_ref"]
    bad = [line(period="1999-01"), line(bu="NOPE"), line(category="snacks"), line(amount="-5"), line(currency_code="gbp")]
    for b in bad:
        assert client.put(f"{F}/budgets/{ref}/lines", headers=fin, json={"lines": [b]}).status_code == 422, b
    dup = [line(), line()]
    assert client.put(f"{F}/budgets/{ref}/lines", headers=fin, json={"lines": dup}).status_code == 422


def test_approval_freezes_a_budget_and_a_new_version_supersedes_it(client, db, fin, year):
    v1 = make_budget(client, fin, [line(amount="1000")])
    approve_budget(client, db, fin, v1)
    assert client.get(f"{F}/budgets/{v1}", headers=fin).json()["status"] == "approved"
    assert client.put(f"{F}/budgets/{v1}/lines", headers=fin, json={"lines": [line(amount="5")]}).status_code == 422
    v2 = make_budget(client, fin, [line(amount="2000")])
    assert v2.endswith("v2")
    approve_budget(client, db, fin, v2)
    status = {b["budget_ref"]: b["status"] for b in client.get(f"{F}/budgets", headers=fin).json()}
    assert status[v1] == "superseded" and status[v2] == "approved"  # history kept


def test_drafter_cannot_approve_own_budget(client, db, fin, year):
    ref = make_budget(client, fin, [line()])
    configure(client, db)
    make_user(db, "fin2@x.com", Role.FINANCE)
    rid = client.post(f"{F}/budgets/{ref}/submit", headers=auth(client, "fin2@x.com")).json()["approval_request_id"]
    r = client.post(f"{A}/approvals/requests/{rid}/decide", headers=fin, json={"decision": "approve", "comment": "ok"})
    assert r.status_code == 422


# ---- actuals and variance ----
def post_actuals(client, h, rows):
    r = client.post(f"{F}/actuals", headers=h, json={"rows": rows})
    assert r.status_code == 201, r.text


def test_variance_is_actual_minus_budget_with_percentage(client, db, fin, year):
    ref = make_budget(client, fin, [line(amount="1000"), line(bu="BU2", amount="500")])
    approve_budget(client, db, fin, ref)
    post_actuals(client, fin, [line(amount="1100"), line(bu="BU2", amount="400")])
    d = client.get(f"{F}/variance?year=FY-T&group_by=business_unit&currency=GBP", headers=fin).json()
    g = {r["group"]: r for r in d["groups"]}
    i = d["periods"].index(PERIOD)
    assert g["BU1"]["budget"][i] == "1000.00" and g["BU1"]["actual"][i] == "1100.00"
    assert g["BU1"]["variance"][i] == "100.00" and g["BU1"]["variance_pct"][i] == "10.00"
    assert g["BU2"]["variance"][i] == "-100.00" and g["BU2"]["variance_pct"][i] == "-20.00"
    assert d["totals"]["budget"] == "1500.00" and d["totals"]["actual"] == "1500.00" and d["totals"]["variance"] == "0.00"
    assert d["budget_ref"] == ref
    t = d["cost_table"]  # same grouping and filters as the grid, projected to the financial year end
    rows = {r["category"]: r for r in t["rows"]}
    assert set(rows) == {"BU1", "BU2"} and t["total"]["ytd_actual"] == "1500.00" and t["total"]["full_year_budget"] == "1500.00"
    assert rows["BU1"]["monthly_run_rate"] == "1100.00" and t["year_end_period"] == d["periods"][-1]
    assert d["projection"]["available"] is True and d["year_end_forecast"]["available"] is False  # no forecast run yet


def test_variance_before_any_approved_budget_says_so(client, fin, year):
    d = client.get(f"{F}/variance?year=FY-T&group_by=business_unit&currency=GBP", headers=fin).json()
    assert d["budget_ref"] is None and d["totals"]["budget"] == "0.00"


def test_conversion_needs_a_finance_policy_and_returns_the_rates_used(client, db, fin, year):
    ref = make_budget(client, fin, [line(amount="1000")])
    approve_budget(client, db, fin, ref)
    r = client.get(f"{F}/variance?year=FY-T&group_by=business_unit&currency=USD", headers=fin)
    assert r.status_code == 422 and "policy" in r.text  # never assumed
    client.put(f"{A}/fx/policies/budget_variance", headers=fin, json={"rate_type": "monthly_average", "max_age_days": 400})
    client.post(f"{A}/fx/rates", headers=fin, json={"base_currency": "GBP", "quote_currency": "USD", "rate_date": START,
                                                    "rate_type": "monthly_average", "rate": "1.25", "source": "t"})
    d = client.get(f"{F}/variance?year=FY-T&group_by=business_unit&currency=USD", headers=fin).json()
    assert d["totals"]["budget"] == "1250.00" and d["fx_notes"]


def test_actuals_cannot_be_duplicated_for_the_same_key(client, fin, year):
    post_actuals(client, fin, [line(amount="10")])
    dup = client.post(f"{F}/actuals", headers=fin, json={"rows": [line(amount="12")]})
    assert dup.status_code == 422


# ---- forecast ----
@pytest.fixture
def staff(client, db, fin):
    make_user(db, "hr@x.com", Role.HR)
    hr = auth(client, "hr@x.com")
    client.post(f"{A}/employees", headers=hr, json=employee_payload("E001", start="2020-01-01"))  # 50k GBP, BU1
    client.post(f"{A}/employees", headers=hr, json=employee_payload("E002", start="2020-01-01", bu="BU2"))
    return hr


def forecast(client, h, **over):
    body = {"horizon_months": 12, "start": f"{TODAY.year}-{TODAY.month:02d}", "currency": "GBP", **over}
    r = client.post(f"{F}/forecasts", headers=h, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def month_total(fc, category="employee_cost", idx=0):
    return Decimal(fc["totals"][category][idx])


def test_forecast_horizon_is_12_to_24_months(client, fin, year, staff):
    for n in (11, 25):
        assert client.post(f"{F}/forecasts", headers=fin, json={"horizon_months": n, "start": PERIOD, "currency": "GBP"}).status_code == 422
    assert len(forecast(client, fin, horizon_months=24)["periods"]) == 24


def test_forecast_carries_active_employees_forward_monthly(client, fin, year, staff):
    fc = forecast(client, fin)
    assert fc["forecast_ref"] == "FC-00001" and fc["headcount"][0] == 2
    assert month_total(fc) == Decimal("8333.34") or month_total(fc) == Decimal("8333.33")  # 100k a year, monthly share


def test_expected_leaver_stops_costing_after_the_leave_date(client, fin, year, staff):
    leave = date(TODAY.year, TODAY.month, 28)
    nxt = 1 if TODAY.month == 12 else TODAY.month + 1
    client.post(f"{A}/employees/E001/lifecycle/notice", headers=staff, json={"expected_leave_date": leave.isoformat()})
    fc = forecast(client, fin)
    assert fc["headcount"][0] == 2 and fc["headcount"][1] == 1
    # the leaver is paid for 28 of the month's days only
    days = (date(TODAY.year + (TODAY.month == 12), nxt, 1) - date(TODAY.year, TODAY.month, 1)).days
    one = Decimal(fc["by_business_unit"]["BU1"][0])
    full = Decimal(fc["by_business_unit"]["BU2"][0])
    assert abs(one - full * Decimal(28) / Decimal(days)) <= Decimal("0.02")


def test_salary_increase_assumption_applies_from_its_month(client, fin, year, staff):
    base = forecast(client, fin)
    up = forecast(client, fin, assumptions={"salary_increase_pct": "10", "salary_increase_from": PERIOD})
    assert abs(month_total(up) - month_total(base) * Decimal("1.10")) <= Decimal("0.02")  # rounded per business unit
    assert up["forecast_ref"] == "FC-00002"  # versions are kept


def test_vacancies_without_a_cost_basis_are_flagged_not_guessed(client, db, fin, year, staff):
    hr = staff
    client.post(f"{A}/positions", json=pos_payload("P009", fte="1.0"), headers=hr)
    approve_via_workflow(client, db, hr, "headcount", "P009")
    client.post(f"{A}/recruitment/vacancies", headers=hr, json={"position_id": "P009", "fte": "1.0"})
    fc = forecast(client, fin)
    assert any("VAC-00001" in w for w in fc["warnings"])  # no target start date: not costed
    assert fc["headcount"][0] == 2


def test_external_commitment_is_spread_over_its_remaining_term(client, db, fin, year, staff):
    from tests.test_external import contractor, eng_body, go_active

    contractor(client, staff)
    body = eng_body()
    body["terms"]["end_date"] = f"{TODAY.year + 1}-12-31"
    client.post(f"{A}/external/engagements", headers=staff, json=body)
    go_active(client, staff, fin, db=db)
    fc = forecast(client, fin, horizon_months=24)
    months = (TODAY.year + 1 - TODAY.year) * 12 + 12 - TODAY.month + 1  # this month to the end date, inclusive
    ext = [Decimal(x) for x in fc["totals"]["external_cost"]]
    assert abs(sum(ext) - Decimal("10000")) <= Decimal("0.5") and ext[0] == ext[months - 1] and ext[months:] == [0] * (24 - months)


# ---- access ----
def test_budgets_are_for_finance_roles_only(client, db, fin, year):
    make_user(db, "slt@x.com", Role.SLT, ("BU1",))
    h = auth(client, "slt@x.com")
    assert client.get(f"{F}/budgets", headers=h).status_code == 403
    assert client.get(f"{F}/variance?year=FY-T&group_by=business_unit&currency=GBP", headers=h).status_code == 403
    assert client.post(f"{F}/years", headers=h, json={"label": "Z", "start_date": "2030-01-01"}).status_code == 403
    make_user(db, "hr2@x.com", Role.HR)
    hr = auth(client, "hr2@x.com")
    assert client.get(f"{F}/budgets", headers=hr).status_code == 200  # can read
    assert client.post(f"{F}/budgets", headers=hr, json={"year_label": "FY-T"}).status_code == 403  # cannot write


def test_dashboard_reports_budget_actual_and_forecast(client, db, fin, year, staff):
    ref = make_budget(client, fin, [line(amount="1000")])
    approve_budget(client, db, fin, ref)
    post_actuals(client, fin, [line(amount="900")])
    forecast(client, fin)
    d = client.get(f"{A}/dashboard/executive?as_at={TODAY.isoformat()}&currency=GBP", headers=fin).json()
    b = d["finance"]
    assert b["year"] == "FY-T" and b["budget_ref"] == ref and b["forecast_ref"] == "FC-00001"
    assert Decimal(b["ytd_budget"]) == Decimal("1000") and Decimal(b["ytd_actual"]) == Decimal("900")
    assert "budget_actual_forecast" not in d["unavailable"]
    p = b["projection"]
    assert p["available"] is True and p["basis_periods"] == [PERIOD]
    assert Decimal(p["monthly_run_rate"]) == Decimal("900")
    assert Decimal(p["projected_fy_end"]) == Decimal("900") + Decimal("900") * p["months_remaining"]
    assert p["full_year_budget"] == "1000.00"
    y = b["year_end_forecast"]
    assert y["forecast_ref"] == "FC-00001" and y["actuals_to_date"] == "900.00" and y["full_year_budget"] == "1000.00"
    assert y["months_remaining"] == 12 - TODAY.month
    assert Decimal(y["forecast_fy_end"]) == Decimal("900") + Decimal(y["forecast_remaining"])
    assert Decimal(y["forecast_variance"]) == Decimal(y["forecast_fy_end"]) - Decimal("1000")


# ---- imports ----
HEAD = "period,category,business_unit,division,department,legal_entity,country,cost_centre,slt_member_employee_id,exco_employee_id,currency_code,amount"


def upload(client, h, kind, csv_text):
    r = client.post(f"{A}/imports/{kind}/preview", headers=h, files={"file": ("f.csv", csv_text.encode(), "text/csv")})
    assert r.status_code == 201, r.text
    return r.json()


def test_actuals_import_previews_then_commits_and_never_overwrites(client, fin, year):
    row = f"{PERIOD},employee_cost,BU1,,,,,,,,GBP,1234.50,payroll-nov"
    job = upload(client, fin, "actuals", f"{HEAD},source\n{row}\n")
    assert job["error_count"] == 0
    assert client.post(f"{A}/imports/jobs/{job['job_id']}/commit", headers=fin).status_code == 200
    assert client.get(f"{F}/actuals?period={PERIOD}", headers=fin).json()[0]["amount"] == "1234.50"
    again = upload(client, fin, "actuals", f"{HEAD},source\n{row}\n")
    assert again["error_count"] == 1 and "never overwritten" in again["errors"][0]["message"]


def test_budget_lines_import_adds_to_a_draft_only(client, db, fin, year):
    ref = client.post(f"{F}/budgets", headers=fin, json={"year_label": "FY-T"}).json()["budget_ref"]
    job = upload(client, fin, "budget_lines", f"budget_ref,{HEAD}\n{ref},{PERIOD},employee_cost,BU1,,,,,,,,GBP,500\n")
    assert job["error_count"] == 0
    client.post(f"{A}/imports/jobs/{job['job_id']}/commit", headers=fin)
    assert client.get(f"{F}/budgets/{ref}", headers=fin).json()["lines"] == 1
    bad = upload(client, fin, "budget_lines", f"budget_ref,{HEAD}\nBUD-NOPE-v1,{PERIOD},employee_cost,BU1,,,,,,,,GBP,5\n")
    assert bad["error_count"] == 1
    dup = upload(client, fin, "budget_lines", f"budget_ref,{HEAD}\n{ref},{PERIOD},employee_cost,BU1,,,,,,,,GBP,9\n")
    assert dup["error_count"] == 1  # imports only add


def test_hr_cannot_import_finance_data(client, db, year):
    make_user(db, "hr3@x.com", Role.HR)
    r = client.post(f"{A}/imports/actuals/preview", headers=auth(client, "hr3@x.com"),
                    files={"file": ("f.csv", f"{HEAD},source\n".encode(), "text/csv")})
    assert r.status_code == 403


def test_an_editor_of_the_lines_cannot_approve_the_budget(client, db, fin, year):
    ref = client.post(f"{F}/budgets", headers=fin, json={"year_label": "FY-T"}).json()["budget_ref"]
    make_user(db, "editor@x.com", Role.FINANCE)
    make_user(db, "submitter@x.com", Role.FINANCE)
    assert client.put(f"{F}/budgets/{ref}/lines", headers=auth(client, "editor@x.com"), json={"lines": [line()]}).status_code == 200
    configure(client, db)
    rid = client.post(f"{F}/budgets/{ref}/submit", headers=auth(client, "submitter@x.com")).json()["approval_request_id"]
    r = client.post(f"{A}/approvals/requests/{rid}/decide", headers=auth(client, "editor@x.com"),
                    json={"decision": "approve", "comment": "ok"})
    assert r.status_code == 422 and "drafted" in r.text


def test_actuals_must_fall_inside_a_defined_financial_year(client, fin, year):
    r = client.post(f"{F}/actuals", headers=fin, json={"rows": [line(period="1999-01")]})
    assert r.status_code == 422 and "financial year" in r.text


def test_import_jobs_belong_to_their_uploader(client, db, fin, year):
    job = upload(client, fin, "actuals", f"{HEAD},source\n{PERIOD},employee_cost,BU1,,,,,,,,GBP,5,x\n")
    make_user(db, "fin-other@x.com", Role.FINANCE)
    other = auth(client, "fin-other@x.com")
    assert client.get(f"{A}/imports/jobs/{job['job_id']}", headers=other).status_code == 404
    assert client.post(f"{A}/imports/jobs/{job['job_id']}/commit", headers=other).status_code == 404


def test_unknown_currency_is_refused_so_it_cannot_poison_reports(client, fin, year):
    assert client.post(f"{F}/actuals", headers=fin, json={"rows": [line(currency_code="XXX")]}).status_code == 422


def test_cancelling_an_old_returned_budget_request_keeps_the_resubmitted_one(client, db, fin, year):
    ref = make_budget(client, fin, [line()])
    configure(client, db)
    old = client.post(f"{F}/budgets/{ref}/submit", headers=fin).json()["approval_request_id"]
    make_user(db, "ret@x.com", Role.FINANCE)
    client.post(f"{A}/approvals/requests/{old}/decide", headers=auth(client, "ret@x.com"), json={"decision": "return", "comment": "fix"})
    new = client.post(f"{F}/budgets/{ref}/submit", headers=fin).json()["approval_request_id"]
    client.post(f"{A}/approvals/requests/{old}/cancel", headers=fin, json={"comment": "x"})
    assert client.get(f"{F}/budgets/{ref}", headers=fin).json()["status"] == "pending_approval"
    assert approve_all(client, db, new)["status"] == "approved"


def _filtered_setup(client, db, fin):
    ref = make_budget(client, fin, [
        line(amount="1000", division="BU1-D", department="BU1-DEP"),
        line(amount="300", category="external_cost"),
        line(bu="BU2", amount="500", division="BU2-D")])
    approve_budget(client, db, fin, ref)
    post_actuals(client, fin, [line(amount="1100"), line(bu="BU2", amount="400")])


def _v(client, fin, qs):
    return client.get(f"{F}/variance?year=FY-T&currency=GBP&{qs}", headers=fin)


def test_variance_filters_accept_several_values_per_dimension(client, db, fin, year):
    _filtered_setup(client, db, fin)
    both = _v(client, fin, "group_by=business_unit&business_unit=BU1&business_unit=BU2").json()
    assert both["totals"]["budget"] == "1800.00" and both["filters"] == {"business_unit": ["BU1", "BU2"]}
    one = _v(client, fin, "group_by=business_unit&business_unit=BU1").json()
    assert [g["group"] for g in one["groups"]] == ["BU1"] and one["totals"]["budget"] == "1300.00"
    cats = _v(client, fin, "group_by=category&category=external_cost&business_unit=BU1&business_unit=BU2").json()
    assert cats["totals"]["budget"] == "300.00" and cats["totals"]["actual"] == "0.00"
    div = _v(client, fin, "group_by=division&division=BU1-D&division=BU2-D").json()
    assert {g["group"] for g in div["groups"]} == {"BU1-D", "BU2-D"} and div["totals"]["budget"] == "1500.00"


def test_variance_filter_with_unknown_code_is_refused_and_unfiltered_is_unchanged(client, db, fin, year):
    _filtered_setup(client, db, fin)
    assert _v(client, fin, "group_by=business_unit&business_unit=NOPE").status_code == 422
    d = _v(client, fin, "group_by=business_unit").json()
    assert d["totals"]["budget"] == "1800.00" and d["filters"] == {}


def test_forecast_is_left_out_when_filtering_by_a_dimension_it_does_not_carry(client, db, fin, year):
    _filtered_setup(client, db, fin)
    d = _v(client, fin, "group_by=business_unit&division=BU1-D").json()
    assert d["forecast_available"] is False and d["totals"]["forecast"] == "0.00"
    assert _v(client, fin, "group_by=business_unit&business_unit=BU1").json()["forecast_available"] is True


def test_forecast_is_reported_unavailable_when_grouping_by_a_dimension_it_does_not_carry(client, db, fin, year):
    _filtered_setup(client, db, fin)
    for dim in ("division", "department", "legal_entity", "country", "cost_centre"):
        assert _v(client, fin, f"group_by={dim}").json()["forecast_available"] is False, dim
    assert _v(client, fin, "group_by=category").json()["forecast_available"] is True
