"""SLT scorecards (spec 17.2): one business unit's organisation, scoped and money-gated like the dashboard."""
from datetime import date
from decimal import Decimal

import pytest

from app.core.permissions import Role
from tests.conftest import approve_via_workflow, auth, direct_occupy, employee_payload, make_user
from tests.test_finance import PERIOD, approve_budget, line, make_budget, post_actuals
from tests.test_positions import pos_payload

URL = "/api/v1/scorecards/slt"


@pytest.fixture
def staffed(client, db, hr):
    """BU1: E001 (1.0 FTE) and E002 (0.5 FTE); BU2: E003."""
    for body in (employee_payload("E001", start="2023-06-01"), employee_payload("E002", start="2023-03-01", fte="0.5"),
                 employee_payload("E003", bu="BU2", start="2023-01-01")):
        assert client.post("/api/v1/employees", json=body, headers=hr).status_code == 201
    return hr


def card(client, h, bu="BU1", query=""):
    r = client.get(f"{URL}?business_unit={bu}{query}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def test_units_list_follows_scope(client, db, staffed):
    assert [u["code"] for u in client.get(f"{URL}/units", headers=staffed).json()["units"]] == ["BU1", "BU2"]
    make_user(db, "slt@x.com", Role.SLT, ("BU1",))
    slt = auth(client, "slt@x.com")
    assert [u["code"] for u in client.get(f"{URL}/units", headers=slt).json()["units"]] == ["BU1"]


def test_headcount_and_fte_against_approved_positions(client, db, staffed):
    client.post("/api/v1/positions", json=pos_payload("P001", fte="1.0"), headers=staffed)
    client.post("/api/v1/positions", json=pos_payload("P002", bu="BU2"), headers=staffed)
    approve_via_workflow(client, db, staffed, "headcount", "P001")
    approve_via_workflow(client, db, staffed, "headcount", "P002")
    direct_occupy(client, "P001", "E001", "2024-02-01")
    w = card(client, staffed)["workforce"]
    assert w["headcount"] == 2 and Decimal(w["fte"]) == Decimal("1.5")
    assert Decimal(w["approved_fte"]) == Decimal("1.0") and Decimal(w["fte_vs_approved"]) == Decimal("0.5")
    assert Decimal(card(client, staffed, "BU2")["workforce"]["approved_fte"]) == Decimal("1.0")


def test_expected_leavers_are_listed_for_the_unit_only(client, staffed):
    client.post("/api/v1/employees/E001/lifecycle/notice", json={"expected_leave_date": "2099-09-30"}, headers=staffed)
    client.post("/api/v1/employees/E003/lifecycle/notice", json={"expected_leave_date": "2099-10-31"}, headers=staffed)
    m = card(client, staffed)["movements"]
    assert m["expected_leavers"] == [{"employee_id": "E001", "expected_leave_date": "2099-09-30"}]
    assert m["expected_leavers_total"] == 1


@pytest.mark.usefixtures("slt_without_pay")
def test_slt_is_limited_to_own_unit_and_sees_no_money(client, db, staffed):
    make_user(db, "slt@x.com", Role.SLT, ("BU1",))
    slt = auth(client, "slt@x.com")
    d = card(client, slt, query="&division=BU1-D")
    assert d["workforce"]["headcount"] == 2 and d["division"]["code"] == "BU1-D"
    assert "cost" not in d and "budget" not in d and d["external"]["money"] is None
    assert client.get(f"{URL}?business_unit=BU2&division=BU2-D", headers=slt).status_code == 404
    # an SLT member manages a division: the whole business unit's scorecard is not theirs
    assert client.get(f"{URL}?business_unit=BU1", headers=slt).status_code == 404


def test_unknown_unit_is_404_like_out_of_scope(client, staffed):
    assert client.get(f"{URL}?business_unit=NOPE", headers=staffed).status_code == 404
    assert client.get(URL, headers=staffed).status_code == 422  # business_unit is required


def test_admin_has_no_access(client, db, staffed):
    make_user(db, "adm@x.com", Role.ADMIN)
    assert client.get(f"{URL}?business_unit=BU1", headers=auth(client, "adm@x.com")).status_code == 403
    assert client.get(f"{URL}/units", headers=auth(client, "adm@x.com")).status_code == 403


def test_cost_is_for_the_unit_only(client, staffed):
    c = card(client, staffed, query="&currency=GBP")["cost"]
    assert Decimal(c["base_salary_by_currency"]["GBP"]) == Decimal("75000.00")  # 50k + 25k (0.5 FTE)


def test_budget_block_shows_year_to_date_and_key_variances_for_the_unit(client, db, staffed):
    make_user(db, "fin@x.com", Role.FINANCE)
    fin = auth(client, "fin@x.com")
    assert client.post("/api/v1/finance/years", headers=fin,
                       json={"label": "FY-T", "start_date": date(date.today().year, 1, 1).isoformat()}).status_code == 201
    ref = make_budget(client, fin, [line(amount="1000"), line(amount="300", category="external_cost"),
                                    line(bu="BU2", amount="500")])
    approve_budget(client, db, fin, ref)
    post_actuals(client, fin, [line(amount="1100"), line(bu="BU2", amount="400")])
    b = card(client, fin, query="&currency=GBP")["budget"]
    assert b["available"] is True and b["budget_ref"] == ref
    assert (b["ytd_budget"], b["ytd_actual"], b["ytd_variance"]) == ("1300.00", "1100.00", "-200.00")
    assert b["full_year_budget"] == "1300.00"
    p = b["projection"]  # the unit's own actuals only (BU2's 400 is not in it)
    assert p["available"] is True and p["monthly_run_rate"] == "1100.00"
    assert p["full_year_budget"] == "1300.00"
    assert [k["category"] for k in b["key_variances"]] == ["external_cost", "employee_cost"]  # largest first
    emp = next(k for k in b["key_variances"] if k["category"] == "employee_cost")
    assert (emp["ytd_budget"], emp["ytd_actual"], emp["variance"], emp["variance_pct"]) == ("1000.00", "1100.00", "100.00", "10.00")
    assert PERIOD in b["periods_to_date"]


def test_budget_block_declares_a_missing_financial_year(client, staffed):
    b = card(client, staffed)["budget"]
    assert b["available"] is False and "financial year" in b["reason"]


def test_fx_note_is_readable():
    from app.services.fx_conversion_service import fx_note
    d = {"rate": "1.27", "rate_type": "monthly_average", "rate_date": "2026-11-01", "path": "GBP/USD"}
    assert fx_note(d, "GBP", "USD") == "GBP→USD 1.27 (monthly_average of 2026-11-01, GBP/USD)"


def test_viewer_without_position_access_gets_no_position_or_recruitment_blocks(client, db, staffed):
    from app.services import scorecard_service as svc
    from app.models import BusinessUnit
    from sqlalchemy import select
    bu = db.scalars(select(BusinessUnit).where(BusinessUnit.code == "BU1")).one()
    d = svc.slt_scorecard(db, bu=bu, as_at=date.today(), period_from=date(date.today().year, 1, 1), currency="GBP",
                          can_see_money=False, can_see_budget=False, can_see_positions=False, can_see_external=False)
    assert d["workforce"]["approved_fte"] is None and "recruitment" not in d and "external" not in d
