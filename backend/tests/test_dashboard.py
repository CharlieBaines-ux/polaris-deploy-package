from decimal import Decimal

import pytest

from app.core.permissions import Role
from tests.conftest import approve_via_workflow, auth, employee_payload, make_user
from tests.test_positions import pos_payload

URL = "/api/v1/dashboard/executive"
AS_AT = "as_at=2024-06-30&period_from=2024-01-01"


@pytest.fixture
def staffed(client, db, hr):
    """E001 (BU1, 1.0 FTE), E002 (BU1, 0.5 FTE, starts in period), E003 (BU2)."""
    client.post("/api/v1/employees", json=employee_payload("E001", start="2023-06-01"), headers=hr)
    client.post("/api/v1/employees", json=employee_payload("E002", start="2024-03-01", fte="0.5"), headers=hr)
    client.post("/api/v1/employees", json=employee_payload("E003", bu="BU2", start="2023-01-01"), headers=hr)
    return hr


def get(client, h, query=AS_AT):
    r = client.get(f"{URL}?{query}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def test_headcount_and_fte(client, staffed):
    w = get(client, staffed)["workforce"]
    assert w["headcount"] == 3 and Decimal(w["fte"]) == Decimal("2.5")
    assert {g["group"]: g["headcount"] for g in w["by_business_unit"]} == {"BU1": 2, "BU2": 1}


def test_org_filters_narrow_every_block(client, staffed):
    d = get(client, staffed, AS_AT + "&business_unit=BU1")
    assert d["workforce"]["headcount"] == 2 and Decimal(d["workforce"]["fte"]) == Decimal("1.5")
    assert d["filters"]["business_unit"] == "BU1"
    assert get(client, staffed, AS_AT + "&country=GB")["workforce"]["headcount"] == 3
    assert get(client, staffed, AS_AT + "&cost_centre=CC1&department=BU2-DEP")["workforce"]["headcount"] == 1


def test_unknown_filter_value_is_422(client, staffed):
    assert client.get(f"{URL}?{AS_AT}&business_unit=NOPE", headers=staffed).status_code == 422


def test_as_at_before_starts(client, staffed):
    assert get(client, staffed, "as_at=2023-02-01&period_from=2023-01-01")["workforce"]["headcount"] == 1


def test_starters_and_leavers_in_period(client, staffed):
    client.post("/api/v1/employees/E003/lifecycle/leave", json={"actual_last_working_date": "2024-04-30"},
                headers=staffed)
    m = get(client, staffed)["movements"]
    assert (m["starters"], m["leavers"]) == (1, 1)
    assert m["on_notice"] is None  # lifecycle status is a snapshot: not reported for past dates


def test_on_notice_reported_for_today(client, staffed):
    client.post("/api/v1/employees/E001/lifecycle/notice", json={"expected_leave_date": "2099-09-30"}, headers=staffed)
    assert get(client, staffed, "")["movements"]["on_notice"] == 1


def test_unknown_slt_matches_nobody_not_422(client, staffed):
    d = get(client, staffed, AS_AT + "&slt=NOPE")
    assert d["workforce"]["headcount"] == 0


def test_period_is_capped(client, staffed):
    assert client.get(f"{URL}?as_at=2024-06-30&period_from=2000-01-01", headers=staffed).status_code == 422


def test_cost_native_currency_and_fx_status_when_no_policy(client, staffed):
    c = get(client, staffed)["cost"]
    assert Decimal(c["base_salary_by_currency"]["GBP"]) == Decimal("125000.00")  # 50k + 25k + 50k
    assert Decimal(c["fully_loaded_by_currency"]["GBP"]) >= Decimal("125000.00")
    assert c["reporting"] is None and "FX policy" in c["fx_status"]  # never assumed, never silently dropped


def test_cost_reporting_currency_validated(client, staffed):
    assert client.get(f"{URL}?{AS_AT}&currency=XXX", headers=staffed).status_code == 422


def test_positions_block(client, db, staffed):
    client.post("/api/v1/positions", json=pos_payload("P001", fte="1.0"), headers=staffed)
    client.post("/api/v1/positions", json=pos_payload("P002", bu="BU2"), headers=staffed)
    approve_via_workflow(client, db, staffed, "headcount", "P001")
    approve_via_workflow(client, db, staffed, "headcount", "P002")
    from tests.conftest import direct_occupy
    direct_occupy(client, "P001", "E001", "2024-02-01")
    p = get(client, staffed)["positions"]
    assert (p["approved_positions"], p["vacant_positions"], p["over_occupied"]) == (2, 1, 0)
    assert Decimal(p["approved_fte"]) == 2 and Decimal(p["occupied_fte"]) == 1 and Decimal(p["vacant_fte"]) == 1
    only = get(client, staffed, AS_AT + "&business_unit=BU2")["positions"]
    assert only["approved_positions"] == 1 and only["vacant_positions"] == 1


def test_unbuilt_measures_are_declared_not_invented(client, staffed):
    u = get(client, staffed)["unavailable"]
    assert u == {}


@pytest.mark.usefixtures("slt_without_pay")
def test_slt_sees_only_scope_and_no_money(client, db, staffed):
    make_user(db, "slt@x.com", Role.SLT, ("BU1",))
    d = get(client, auth(client, "slt@x.com"))
    assert d["workforce"]["headcount"] == 2
    assert "cost" not in d
    assert get(client, auth(client, "slt@x.com"), AS_AT + "&business_unit=BU2")["workforce"]["headcount"] == 0


def test_finance_sees_cost_and_admin_denied(client, db, staffed):
    make_user(db, "fin@x.com", Role.FINANCE)
    make_user(db, "adm@x.com", Role.ADMIN)
    assert "cost" in get(client, auth(client, "fin@x.com"))
    assert client.get(f"{URL}?{AS_AT}", headers=auth(client, "adm@x.com")).status_code == 403
    assert client.get(f"{URL}?{AS_AT}").status_code == 401


def test_external_block_declares_filter_limits(client, db, staffed):
    make_user(db, "fin2@x.com", Role.FINANCE)
    h = auth(client, "fin2@x.com")
    ext = get(client, h)["external"]
    assert ext["available"] and ext["active_engagements"] == 0 and ext["org_filter_applied"] is False
    multi = get(client, h, AS_AT + "&business_unit=BU1&country=GB")["external"]
    assert multi["available"] is False  # never silently ignore a filter


def test_overdue_and_expiring_contracts_are_counted(client, db, staffed):
    from tests.test_external import A, contractor, eng_body, go_active, provider

    make_user(db, "fin3@x.com", Role.FINANCE)
    fin = auth(client, "fin3@x.com")
    contractor(client, staffed)
    client.post(f"{A}/external/engagements", headers=staffed, json=eng_body())
    go_active(client, staffed, fin, db=db)
    provider(client, staffed, contract_end="2024-07-10")
    x = get(client, fin, "as_at=2024-12-15&period_from=2024-01-01")["external"]
    assert x["active_engagements"] == 1 and x["expiring_soon"] >= 1 and x["overdue"] == 1
    assert x["upcoming"][0]["type"].endswith("_overdue")  # overdue first


def test_breakdowns_by_every_org_dimension_sum_to_the_headcount(client, staffed):
    w = get(client, staffed)["workforce"]
    for key in ("business_unit", "division", "department", "country", "legal_entity", "grade"):
        rows = w["breakdowns"][key]
        assert sum(r["headcount"] for r in rows) == 3, key
        assert sum(Decimal(r["fte"]) for r in rows) == Decimal("2.5"), key
    assert {g["group"]: g["headcount"] for g in w["breakdowns"]["division"]} == {"BU1-D": 2, "BU2-D": 1}
    assert w["breakdowns"]["business_unit"] == w["by_business_unit"]


def test_breakdowns_follow_the_filters_and_scope(client, db, staffed):
    w = get(client, staffed, AS_AT + "&business_unit=BU1")["workforce"]
    assert {g["group"] for g in w["breakdowns"]["division"]} == {"BU1-D"}
    make_user(db, "slt@x.com", Role.SLT, ("BU2",))
    w2 = get(client, auth(client, "slt@x.com"))["workforce"]
    assert {g["group"] for g in w2["breakdowns"]["department"]} == {"BU2-DEP"}
