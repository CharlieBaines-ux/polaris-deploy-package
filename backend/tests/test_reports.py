"""Reporting (spec 17.3): one catalogue, access-aware, with CSV/XLSX/PDF exports of exactly what the screen shows."""
import csv
import io
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from app.core.permissions import Role
from tests.conftest import approve_via_workflow, auth, direct_occupy, employee_payload, make_user
from tests.test_positions import pos_payload

A = "/api/v1"
R = f"{A}/reports"


@pytest.fixture
def staffed(client, db, hr):
    for body in (employee_payload("E001", start="2023-06-01"), employee_payload("E002", start="2023-03-01", fte="0.5"),
                 employee_payload("E003", bu="BU2", start="2023-01-01")):
        assert client.post(f"{A}/employees", json=body, headers=hr).status_code == 201
    return hr


def run(client, h, key, query=""):
    r = client.get(f"{R}/{key}?{query}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.usefixtures("slt_without_pay")
def test_catalogue_lists_only_reports_the_caller_may_run(client, db, staffed):
    keys = {r["key"] for r in client.get(R, headers=staffed).json()}
    assert {"employee_listing", "organisation", "headcount_fte", "staff_cost", "cost_breakdown", "currency", "position",
            "recruitment", "offer_approval", "starter_leaver", "external_workforce", "budget", "forecast",
            "slt_scorecard"} <= keys
    make_user(db, "slt@x.com", Role.SLT, ("BU1",))
    slt = {r["key"] for r in client.get(R, headers=auth(client, "slt@x.com")).json()}
    assert "employee_listing" in slt and "staff_cost" not in slt and "budget" not in slt
    make_user(db, "adm@x.com", Role.ADMIN)
    assert client.get(R, headers=auth(client, "adm@x.com")).status_code == 403


def test_employee_listing_filters_and_has_no_pay_columns(client, staffed):
    t = run(client, staffed, "employee_listing", "business_unit=BU1")
    assert [r["employee_id"] for r in t["rows"]] == ["E001", "E002"]
    assert not {"salary", "base_salary"} & {c["key"] for c in t["columns"]}
    assert run(client, staffed, "employee_listing", "country=GB")["total"] == 3


def test_headcount_fte_by_dimension_with_drill_down(client, staffed):
    t = run(client, staffed, "headcount_fte", "group_by=business_unit")
    assert {r["group"]: (r["headcount"], Decimal(r["fte"])) for r in t["rows"]} == {
        "BU1": (2, Decimal("1.5")), "BU2": (1, Decimal("1.0"))}
    bu1 = next(r for r in t["rows"] if r["group"] == "BU1")
    assert bu1["drill"] == {"report": "employee_listing", "params": {"business_unit": "BU1"}}
    assert run(client, staffed, "headcount_fte", "group_by=grade")["rows"][0]["drill"] is None


def test_organisation_report_joins_positions_when_allowed(client, db, staffed):
    client.post(f"{A}/positions", json=pos_payload("P001", fte="1.0"), headers=staffed)
    approve_via_workflow(client, db, staffed, "headcount", "P001")
    direct_occupy(client, "P001", "E001", "2024-02-01")
    t = run(client, staffed, "organisation", "business_unit=BU1")
    (row,) = t["rows"]
    assert row["headcount"] == 2
    assert [Decimal(row[k]) for k in ("fte", "approved_fte", "vacant_fte")] == [Decimal("1.5"), Decimal("1.0"), Decimal("0")]


def test_scoped_user_report_is_limited_to_own_unit(client, db, staffed):
    make_user(db, "slt@x.com", Role.SLT, ("BU1",))
    t = run(client, auth(client, "slt@x.com"), "employee_listing")
    assert [r["employee_id"] for r in t["rows"]] == ["E001", "E002"]


@pytest.mark.usefixtures("slt_without_pay")
def test_pay_reports_need_compensation_view(client, db, staffed):
    make_user(db, "slt@x.com", Role.SLT, ("BU1",))
    assert client.get(f"{R}/staff_cost", headers=auth(client, "slt@x.com")).status_code == 403
    make_user(db, "mgr@x.com", Role.SLT, ("BU1",))
    assert client.get(f"{R}/budget", headers=auth(client, "mgr@x.com")).status_code == 403


@pytest.mark.usefixtures("slt_without_pay")
def test_position_report_hides_pay_without_compensation_view(client, db, staffed):
    client.post(f"{A}/positions", json=pos_payload("P001"), headers=staffed)
    approve_via_workflow(client, db, staffed, "headcount", "P001")
    make_user(db, "slt@x.com", Role.SLT, ("BU1",))
    cols = {c["key"] for c in run(client, auth(client, "slt@x.com"), "position")["columns"]}
    assert "approved_fte" in cols and not {"approved_cost", "salary_min", "salary_max"} & cols
    assert "approved_cost" in {c["key"] for c in run(client, staffed, "position")["columns"]}


def test_unknown_report_and_unknown_parameter(client, staffed):
    assert client.get(f"{R}/nope", headers=staffed).status_code == 404
    assert client.get(f"{R}/employee_listing?bogus=1", headers=staffed).status_code == 422
    assert client.get(f"{R}/headcount_fte?group_by=bogus", headers=staffed).status_code == 422
    assert client.get(f"{R}/employee_listing?business_unit=NOPE", headers=staffed).status_code == 200  # empty, not oracle


def test_staff_cost_report_reports_missing_fx_policy_not_zero(client, staffed):
    r = client.get(f"{R}/staff_cost?currency=USD", headers=staffed)
    assert r.status_code == 422 and "FX" in r.text


def test_csv_export_matches_screen_and_neutralises_formulas(client, db, staffed):
    body = employee_payload("E004", start="2023-01-01")
    body["assignment"]["job_title"] = "=CMD|x"
    assert client.post(f"{A}/employees", json=body, headers=staffed).status_code == 201
    r = client.get(f"{R}/employee_listing/export?format=csv", headers=staffed)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"] and ".csv" in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert rows[0][0] == "Employee ID" and len(rows) == 1 + run(client, staffed, "employee_listing")["total"]
    titles = [x[1] for x in rows]
    assert "'=CMD|x" in titles and "=CMD|x" not in titles


def test_xlsx_and_pdf_exports(client, staffed):
    x = client.get(f"{R}/headcount_fte/export?format=xlsx&group_by=business_unit", headers=staffed)
    ws = load_workbook(io.BytesIO(x.content)).active
    assert [c.value for c in ws[1]] == ["Business unit", "Headcount", "FTE"]
    assert {ws.cell(2, 1).value, ws.cell(3, 1).value} == {"BU1", "BU2"}
    assert isinstance(ws.cell(2, 2).value, (int, float, Decimal))
    p = client.get(f"{R}/headcount_fte/export?format=pdf&group_by=business_unit", headers=staffed)
    assert p.status_code == 200 and p.content.startswith(b"%PDF-") and p.content.rstrip().endswith(b"%%EOF")
    assert b"BU1" in p.content


def test_export_needs_export_permission_and_is_audited(client, db, staffed):
    make_user(db, "slt@x.com", Role.SLT, ("BU1",))
    slt = auth(client, "slt@x.com")
    assert client.get(f"{R}/employee_listing/export?format=csv", headers=slt).status_code == 403
    assert client.get(f"{R}/employee_listing/export?format=exe", headers=staffed).status_code == 422
    assert client.get(f"{R}/employee_listing/export?format=csv", headers=staffed).status_code == 200
    from sqlalchemy import select
    from app.models import AuditEvent
    ev = db.scalars(select(AuditEvent).where(AuditEvent.action == "export", AuditEvent.object_id == "employee_listing")).all()
    assert len(ev) == 1 and ev[0].after["format"] == "csv" and "rows" in ev[0].after


def test_starter_leaver_report(client, db, staffed):
    client.post(f"{A}/employees/E001/lifecycle/notice", json={"expected_leave_date": "2099-09-30"}, headers=staffed)
    client.post(f"{A}/employees/E003/lifecycle/leave", json={"actual_last_working_date": "2024-04-30"}, headers=staffed)
    t = run(client, staffed, "starter_leaver", "as_at=2024-06-30&period_from=2024-01-01")
    kinds = {(r["kind"], r["reference"]) for r in t["rows"]}
    assert ("leaver", "E003") in kinds and ("expected_leaver", "E001") in kinds


def test_budget_and_forecast_reports(client, db, staffed):
    from tests.test_finance import approve_budget, line, make_budget, post_actuals
    from datetime import date
    make_user(db, "fin@x.com", Role.FINANCE)
    fin = auth(client, "fin@x.com")
    client.post(f"{A}/finance/years", headers=fin, json={"label": "FY-T", "start_date": date(date.today().year, 1, 1).isoformat()})
    ref = make_budget(client, fin, [line(amount="1000"), line(bu="BU2", amount="500")])
    approve_budget(client, db, fin, ref)
    post_actuals(client, fin, [line(amount="1100")])
    t = run(client, fin, "budget", "year=FY-T&group_by=business_unit&currency=GBP")
    bu1 = next(r for r in t["rows"] if r["group"] == "BU1")
    assert (bu1["budget"], bu1["actual"], bu1["variance"]) == ("1000.00", "1100.00", "100.00")
    assert bu1["drill"] is None or bu1["drill"]["report"] == "employee_listing"
    assert t["total_row"]["budget"] == "1500.00"


def test_cost_reports_in_a_reporting_currency(client, db, staffed):
    make_user(db, "fin@x.com", Role.FINANCE)
    fin = auth(client, "fin@x.com")
    client.put(f"{A}/fx/policies/staff_cost", headers=fin, json={"rate_type": "monthly_average", "max_age_days": 400})
    client.post(f"{A}/fx/rates", headers=fin, json={"base_currency": "GBP", "quote_currency": "USD", "rate_date": "2024-06-01",
                                                    "rate_type": "monthly_average", "rate": "1.25", "source": "t"})
    q = "currency=USD&as_at=2024-06-30"
    sc = run(client, fin, "staff_cost", q)
    by = {r["group"]: Decimal(r["total_actual_cost"]) for r in sc["rows"]}
    assert by["BU1"] >= Decimal("75000") * Decimal("1.25")  # base salary is only part of the cost
    assert sc["rows"][0]["drill"]["params"] == {"business_unit": "BU1"}
    bd = run(client, fin, "cost_breakdown", q)
    comp = {r["component"]: Decimal(r["total"]) for r in bd["rows"]}
    assert comp["base salary"] == Decimal("125000") * Decimal("1.25")
    assert sum(comp.values()) == Decimal(bd["total_row"]["total"])
    cur = run(client, fin, "currency", q)
    (row,) = cur["rows"]
    assert row["currency"] == "GBP" and row["rate"] == "1.25" and row["headcount"] == 3
    assert Decimal(row["reporting"]) == Decimal(row["native"]) * Decimal("1.25")


def test_period_is_capped(client, staffed):
    assert client.get(f"{R}/starter_leaver?as_at=2024-06-30&period_from=2000-01-01", headers=staffed).status_code == 422


def test_formula_text_in_number_or_date_columns_is_neutralised_in_exports():
    from app.services import report_export as exp
    t = {"title": "t", "notes": [], "total": 1, "truncated": False,
         "columns": [{"key": "a", "label": "=A", "type": "number"}, {"key": "d", "label": "D", "type": "date"}],
         "rows": [{"a": "=1+1", "d": "=HYPERLINK(1)"}, {"a": "-5.00", "d": "2024-01-31"}]}
    rows = list(csv.reader(io.StringIO(exp.to_csv(t))))
    assert rows[0][0] == "'=A" and rows[1] == ["'=1+1", "'=HYPERLINK(1)"] and rows[2] == ["-5.00", "2024-01-31"]
    ws = load_workbook(io.BytesIO(exp.to_xlsx(t))).active
    assert ws.cell(2, 1).value == "'=1+1" and float(ws.cell(3, 1).value) == -5.0


def test_pdf_cells_with_newlines_stay_on_one_line():
    from app.services import report_export as exp
    t = {"title": "t−x", "notes": [], "total": 1, "truncated": False,
         "columns": [{"key": "a", "label": "A", "type": "text"}], "rows": [{"a": "line1\nline2\r\nline3"}]}
    pdf = exp.to_pdf(t)
    assert b"line1 line2 line3" in pdf and pdf.startswith(b"%PDF-")


def test_scoped_exco_report_is_limited_to_assigned_units(client, db, staffed):
    make_user(db, "cco@x.com", Role.EXCO, ("BU2",))
    h = auth(client, "cco@x.com")
    assert [r["employee_id"] for r in run(client, h, "employee_listing")["rows"]] == ["E003"]
    assert client.get(f"{R}/employee_listing/export?format=csv", headers=h).status_code == 200


def test_employee_listing_fetches_one_page_not_everyone(client, staffed, monkeypatch):
    """The listing asks the database for at most MAX_ROWS people and still reports the true total."""
    from app.api.v1 import report_builders as rb
    from app.services import employee_service as emp_svc

    asked = []
    real = emp_svc.list_views

    def spy(*a, **kw):
        asked.append(kw["limit"])
        return real(*a, **kw)

    monkeypatch.setattr(rb, "MAX_ROWS", 2)
    monkeypatch.setattr(emp_svc, "list_views", spy)
    t = run(client, staffed, "employee_listing")
    assert t["total"] == 3 and len(t["rows"]) == 2 and t["truncated"] is True
    assert asked == [2]


def test_employee_listing_filters_in_the_query(client, staffed):
    t = run(client, staffed, "employee_listing", "business_unit=BU2")
    assert [r["employee_id"] for r in t["rows"]] == ["E003"] and t["total"] == 1
    assert run(client, staffed, "employee_listing", "business_unit=NOPE")["total"] == 0
