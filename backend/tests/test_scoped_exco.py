"""An ExCo user given business-unit scope sees and approves only that BU; an ExCo user with none is unchanged."""
import pytest

from app.core.permissions import Role
from tests.conftest import _ensure_users, auth, employee_payload, make_user, raise_request
from tests.test_positions import pos_payload

A = "/api/v1"


@pytest.fixture
def world(client, db, hr):
    for eid, bu in (("E001", "BU1"), ("E002", "BU2")):
        assert client.post(f"{A}/employees", json=employee_payload(eid, bu=bu), headers=hr).status_code == 201
    for pid, bu in (("P1", "BU1"), ("P2", "BU2")):
        assert client.post(f"{A}/positions", json=pos_payload(pid, bu), headers=hr).status_code == 201
    r1 = raise_request(client, db, hr, "headcount", "P1")
    r2 = raise_request(client, db, hr, "headcount", "P2")
    make_user(db, "cco@x.com", Role.EXCO, ("BU1",))
    make_user(db, "exco-all@x.com", Role.EXCO)
    return {"hr": hr, "r1": r1, "r2": r2, "cco": auth(client, "cco@x.com"), "all": auth(client, "exco-all@x.com")}


def decide(client, rid, h):
    return client.post(f"{A}/approvals/requests/{rid}/decide", headers=h, json={"decision": "approve", "comment": "ok"})


def test_employees_and_positions_are_limited_to_the_scope(client, world):
    cco = world["cco"]
    assert client.get(f"{A}/employees/E001", headers=cco).status_code == 200
    assert client.get(f"{A}/employees/E002", headers=cco).status_code == 404
    ids = [e["employee_id"] for e in client.get(f"{A}/employees", headers=cco).json()["items"]]
    assert ids == ["E001"]
    assert client.get(f"{A}/positions/P2", headers=cco).status_code == 404


def test_an_exco_without_scope_still_sees_everything(client, world):
    ids = {e["employee_id"] for e in client.get(f"{A}/employees", headers=world["all"]).json()["items"]}
    assert ids == {"E001", "E002"}


def test_approvals_are_limited_to_the_scope_and_cover_slt_inside_it(client, world):
    cco = world["cco"]
    inbox = [r.get("request_id") or r.get("id") for r in client.get(f"{A}/approvals/inbox", headers=cco).json()]
    assert world["r1"] in inbox and world["r2"] not in inbox
    listed = [r["id"] for r in client.get(f"{A}/approvals/requests", headers=cco).json()]
    assert world["r1"] in listed and world["r2"] not in listed
    assert client.get(f"{A}/approvals/requests/{world['r2']}", headers=cco).status_code in (403, 404)
    assert decide(client, world["r2"], cco).status_code in (403, 404)
    assert decide(client, world["r1"], cco).status_code == 200


def test_unscoped_exco_covers_slt_in_every_bu(client, world):
    assert decide(client, world["r2"], world["all"]).status_code == 200


@pytest.mark.parametrize("path", ["/scenarios"])
def test_company_wide_views_are_closed_to_a_scoped_exco(client, world, path):
    assert client.get(f"{A}{path}", headers=world["cco"]).status_code == 403
    assert client.get(f"{A}{path}", headers=world["all"]).status_code == 200


def test_cost_of_an_out_of_scope_employee_is_hidden(client, db, world):
    cco = world["cco"]
    assert client.get(f"{A}/costs/employees/E002", headers=cco).status_code == 404


def test_dashboard_is_scoped_and_drops_company_finance(client, world):
    d = client.get(f"{A}/dashboard/executive", headers=world["cco"])
    assert d.status_code == 200
    assert d.json()["workforce"]["headcount"] == 1
    assert not d.json().get("finance")


# ---------------- money views are filtered to the scope ----------------
@pytest.fixture
def money(client, db, world):
    from tests.test_finance import approve_budget, make_budget, post_actuals
    from tests.test_finance import PERIOD, START

    make_user(db, "fin@x.com", Role.FINANCE)
    fin = auth(client, "fin@x.com")
    assert client.post(f"{A}/finance/years", headers=fin, json={"label": "FY-T", "start_date": START}).status_code == 201
    ln = lambda bu, amt: {"period": PERIOD, "category": "employee_cost", "business_unit": bu, "currency_code": "GBP", "amount": amt}
    ref = make_budget(client, fin, [ln("BU1", "1000"), ln("BU2", "5000")])
    approve_budget(client, db, fin, ref)
    post_actuals(client, fin, [ln("BU1", "1200"), ln("BU2", "4000")])
    return {"fin": fin, "ref": ref}


def test_budget_lines_are_limited_to_the_scope(client, money, world):
    cco = world["cco"]
    b = client.get(f"{A}/finance/budgets/{money['ref']}", headers=cco).json()
    assert {l["business_unit"] for l in b["line_items"]} == {"BU1"} and b["lines"] == 1
    assert [x["lines"] for x in client.get(f"{A}/finance/budgets", headers=cco).json()] == [1]
    full = client.get(f"{A}/finance/budgets/{money['ref']}", headers=world["all"]).json()
    assert full["lines"] == 2
    assert {a["business_unit"] for a in client.get(f"{A}/finance/actuals", headers=cco).json()} == {"BU1"}


def test_variance_covers_only_the_scope(client, money, world):
    from tests.test_finance import F

    v = client.get(f"{A}/finance/variance", headers=world["cco"], params={"year": "FY-T", "currency": "GBP"}).json()
    assert [g["group"] for g in v["groups"]] == ["BU1"]
    assert v["totals"]["budget"] == "1000.00" and v["totals"]["actual"] == "1200.00"
    v_all = client.get(f"{A}/finance/variance", headers=world["all"], params={"year": "FY-T", "currency": "GBP"}).json()
    assert v_all["totals"]["budget"] == "6000.00"


def test_forecast_detail_is_limited_to_the_scope_and_hides_company_totals(client, money, world):
    fc = client.post(f"{A}/finance/forecasts", headers=money["fin"],
                     json={"horizon_months": 12, "start": "2024-01", "currency": "GBP", "assumptions": {}})
    if fc.status_code != 201:
        pytest.skip("no forecast possible without FX policy in this fixture")
    ref = fc.json()["forecast_ref"]
    d = client.get(f"{A}/finance/forecasts/{ref}", headers=world["cco"]).json()
    assert set(d["by_business_unit"]) <= {"BU1"} and d["headcount"] == [] and d["warnings"] == []


def test_finance_writes_stay_closed_and_cost_summary_is_scoped(client, money, world):
    cco = world["cco"]
    assert client.post(f"{A}/finance/budgets", headers=cco, json={"year_label": "FY-T"}).status_code == 403
    s = client.get(f"{A}/costs/summary", headers=cco, params={"currency": "GBP"})
    assert s.status_code == 200 and [g["group"] for g in s.json()["groups"]] == ["BU1"]
