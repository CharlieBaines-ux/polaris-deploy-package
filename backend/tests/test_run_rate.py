from decimal import Decimal

from app.services import finance_service as fin

YEAR = [f"2026-{m:02d}" for m in range(1, 13)]


def amounts(*first):
    return [Decimal(x) for x in first] + [Decimal(0)] * (12 - len(first))


def test_run_rate_is_the_average_of_the_latest_three_months_and_projects_the_rest_of_the_year():
    actual = amounts(100, 100, 100, 200, 200, 200)
    r = fin.run_rate_projection(YEAR, actual, [Decimal(200)] * 12, "2026-06")
    assert r["available"] is True
    assert r["basis_periods"] == ["2026-04", "2026-05", "2026-06"]
    assert r["monthly_run_rate"] == "200.00" and "annualised_run_rate" not in r  # to the year end, never a rolling 12 months
    assert r["year_end_period"] == "2026-12"
    assert r["months_remaining"] == 6
    assert r["projected_fy_end"] == "2100.00"  # 900 to date + 6 x 200
    assert r["full_year_budget"] == "2400.00"
    assert r["projected_variance"] == "-300.00" and r["projected_variance_pct"] == "-12.50"


def test_with_fewer_than_three_months_of_actuals_it_uses_those_it_has():
    r = fin.run_rate_projection(YEAR, amounts(100, 300), [Decimal(0)] * 12, "2026-02")
    assert r["basis_periods"] == ["2026-01", "2026-02"]
    assert r["monthly_run_rate"] == "200.00" and r["months_remaining"] == 10
    assert r["projected_fy_end"] == "2400.00"
    assert r["full_year_budget"] is None and r["projected_variance"] is None and r["projected_variance_pct"] is None


def test_months_not_yet_posted_are_projected_at_the_run_rate_not_assumed_zero():
    # actuals stop in April but we are reporting at June: May and June are still projected
    r = fin.run_rate_projection(YEAR, amounts(100, 100, 100, 100), [Decimal(0)] * 12, "2026-06")
    assert r["basis_periods"] == ["2026-02", "2026-03", "2026-04"]
    assert r["months_remaining"] == 8 and r["projected_fy_end"] == "1200.00"


def test_actuals_after_the_as_at_month_are_ignored():
    r = fin.run_rate_projection(YEAR, amounts(100, 100, 100, 900), [Decimal(0)] * 12, "2026-03")
    assert r["monthly_run_rate"] == "100.00" and r["projected_fy_end"] == "1200.00"


def test_no_actuals_means_no_projection_and_says_why():
    r = fin.run_rate_projection(YEAR, amounts(), [Decimal(100)] * 12, "2026-06")
    assert r["available"] is False and "actual" in r["reason"].lower()


def test_months_before_the_first_actual_do_not_dilute_the_run_rate():
    r = fin.run_rate_projection(YEAR, [Decimal(0)] * 10 + [Decimal(900), Decimal(0)], [Decimal(0)] * 12, "2026-11")
    assert r["basis_periods"] == ["2026-11"] and r["monthly_run_rate"] == "900.00"
    assert r["months_remaining"] == 1 and r["projected_fy_end"] == "1800.00"


def test_year_end_forecast_is_actuals_to_date_plus_the_forecast_for_the_remaining_months():
    actual = amounts(100, 100, 100, 100, 100, 100)
    forecast = [Decimal(0)] * 3 + [Decimal(150)] * 9  # forecast also covers months already actual: ignored
    r = fin.year_end_forecast(YEAR, actual, forecast, [Decimal(200)] * 12, "2026-06", "FC-00001")
    assert r["available"] is True and r["forecast_ref"] == "FC-00001"
    assert r["actuals_to_date"] == "600.00" and r["forecast_remaining"] == "900.00"
    assert r["forecast_fy_end"] == "1500.00" and r["full_year_budget"] == "2400.00"
    assert r["forecast_variance"] == "-900.00" and r["forecast_variance_pct"] == "-37.50"
    assert r["months_remaining"] == 6 and r["months_without_forecast"] == 0


def test_year_end_forecast_says_when_the_forecast_stops_short_of_year_end():
    forecast = [Decimal(0)] * 6 + [Decimal(100)] * 3 + [Decimal(0)] * 3
    r = fin.year_end_forecast(YEAR, amounts(50, 50, 50, 50, 50, 50), forecast, [Decimal(100)] * 12, "2026-06", "FC-1")
    assert r["months_without_forecast"] == 3 and r["forecast_fy_end"] == "600.00"


def test_year_end_forecast_unavailable_without_a_forecast_for_the_rest_of_the_year():
    r = fin.year_end_forecast(YEAR, amounts(50), [Decimal(0)] * 12, [Decimal(100)] * 12, "2026-06", None)
    assert r["available"] is False
    r = fin.year_end_forecast(YEAR, amounts(50), [Decimal(0)] * 12, [Decimal(100)] * 12, "2026-06", "FC-1")
    assert r["available"] is False and "forecast" in r["reason"].lower()


def test_year_end_forecast_without_a_budget_gives_no_variance():
    r = fin.year_end_forecast(YEAR, amounts(50), [Decimal(0)] * 6 + [Decimal(10)] * 6, [Decimal(0)] * 12, "2026-06", "FC-1")
    assert r["forecast_fy_end"] == "110.00" and r["forecast_variance"] is None


def group(name, actual, budget):
    z = [Decimal(0)] * 12
    return {"group": name, "actual": [str(x) for x in actual], "budget": [str(x) for x in budget], "forecast": [str(x) for x in z]}


def test_cost_table_has_a_row_per_category_and_a_total_with_budget_ytd_projection_and_variances():
    v = {"periods": YEAR, "groups": [
        group("employee_cost", amounts(100, 100, 100, 200, 200, 200), [Decimal(200)] * 12),
        group("external_cost", amounts(10, 10, 10, 10, 10, 10), [Decimal(0)] * 12)]}
    t = fin.cost_table(v, "2026-06")
    emp = next(r for r in t["rows"] if r["category"] == "employee_cost")
    assert emp["full_year_budget"] == "2400.00" and emp["ytd_budget"] == "1200.00" and emp["ytd_actual"] == "900.00"
    assert emp["ytd_variance"] == "-300.00" and emp["ytd_variance_pct"] == "-25.00"
    assert emp["monthly_run_rate"] == "200.00" and emp["projected_fy_cost"] == "2100.00"
    assert emp["projected_variance"] == "-300.00" and emp["projected_variance_pct"] == "-12.50"
    ext = next(r for r in t["rows"] if r["category"] == "external_cost")
    assert ext["projected_fy_cost"] == "120.00" and ext["projected_variance"] is None  # no budget for it
    tot = t["total"]
    assert tot["category"] == "total" and tot["full_year_budget"] == "2400.00" and tot["projected_fy_cost"] == "2220.00"
    assert tot["projected_variance"] == "-180.00"
    assert t["year_end_period"] == "2026-12"


def test_a_category_with_a_budget_but_no_actuals_projects_to_zero_spend():
    v = {"periods": YEAR, "groups": [group("employee_cost", amounts(), [Decimal(100)] * 12)]}
    row = fin.cost_table(v, "2026-06")["rows"][0]
    assert row["projected_fy_cost"] == "0.00" and row["projected_variance"] == "-1200.00" and row["monthly_run_rate"] == "0.00"


def test_months_with_no_actuals_yet_are_taken_from_the_forecast_not_dropped():
    # actuals stop in April but we are reporting at June: May and June come from the forecast
    forecast = [Decimal(0)] * 4 + [Decimal(150)] * 8
    r = fin.year_end_forecast(YEAR, amounts(100, 100, 100, 100), forecast, [Decimal(200)] * 12, "2026-06", "FC-1")
    assert r["actuals_to_date"] == "400.00" and r["forecast_remaining"] == "1200.00"
    assert r["forecast_fy_end"] == "1600.00" and r["months_remaining"] == 8 and r["months_without_forecast"] == 0
