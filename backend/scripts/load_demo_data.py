"""Load the 2000-employee TEST file into a DEV database through the real services.

Usage: SWP_DATABASE_URL=sqlite:///./dev.db SWP_JWT_SECRET=... python scripts/load_demo_data.py <employees.csv> [fx_rates.csv]
Works with the fictional files in demo-data/ (made by demo-data/generate_demo_data.py).
Dev only. FX: loads fx_rates.csv when given, otherwise invents illustrative rates. Reporting lines: uses the
manager/SLT/ExCo columns when the file has them (managers must come before their reports).
Writes dev logins with random passwords to backend/dev-credentials.txt. Never point this at a production database.
"""
import csv
import re
import secrets
import sys
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.audit import record_audit  # noqa: E402
from app.core.database import get_engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models import (  # noqa: E402
    BusinessUnit, CostCentre, Country, Department, Division, Employee, EmployeeAssignment, EmployeeBonusActual,
    EmployeeCompensation, EmployeeCostComponent, FxPolicy, FxRate, LegalEntity, Position, PositionBaseline,
    PositionOccupant, User, WorkLocation,
)
from app.schemas.employee import AssignmentInput, CompensationInput, EmployeeCreate  # noqa: E402
from app.services import employee_service as emp_svc  # noqa: E402

TODAY = date.today()
COUNTRY = {"Canada": "CA", "Germany": "DE", "Ireland": "IE", "Lithuania": "LT", "Netherlands": "NL", "Spain": "ES",
           "United Kingdom": "GB", "United States": "US", "France": "FR", "Poland": "PL", "Singapore": "SG"}
COMPONENTS = {"employer_social_security_annual": ("employer_social_security", True),
              "employer_pension_annual": ("employer_pension", True), "target_bonus_annual": ("target_bonus", False),
              "benefits_total_annual": ("benefits_total", False), "other_allowances_annual": ("other_allowances", False),
              "other_employment_costs_annual": ("other_employment_costs", False)}


def slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-").upper()


def d(s: str) -> date:
    return date.fromisoformat(s)


def load_reference(s: Session, rows: list[dict]) -> None:
    cur = {r["employing_country"]: r["salary_currency"] for r in rows}
    for r in rows:  # a code column in the file wins over the built-in map
        if r.get("employing_country_code"):
            COUNTRY[r["employing_country"]] = r["employing_country_code"]
    for name in cur:
        s.add(Country(code=COUNTRY[name], name=name, currency_code=cur[name]))
    s.flush()
    cty = {c.code: c for c in s.scalars(select(Country))}
    seen: set = set()

    def once(key, make):
        if key not in seen:
            seen.add(key)
            s.add(make())
            s.flush()

    for r in rows:
        c = cty[COUNTRY[r["employing_country"]]]
        once(("bu", r["business_unit_id"]), lambda: BusinessUnit(code=r["business_unit_id"], name=r["business_unit"]))
        bu = s.scalars(select(BusinessUnit).where(BusinessUnit.code == r["business_unit_id"])).one()
        once(("div", r["division_id"]), lambda: Division(code=r["division_id"], name=r["division"], business_unit_id=bu.id))
        div = s.scalars(select(Division).where(Division.code == r["division_id"])).one()
        once(("dep", r["department_id"]), lambda: Department(code=r["department_id"], name=r["department"], division_id=div.id))
        once(("ent", r["entity_id"]), lambda: LegalEntity(code=r["entity_id"], name=r["entity_name"], country_id=c.id))
        once(("loc", slug(r["work_location"])), lambda: WorkLocation(code=slug(r["work_location"]), name=r["work_location"], country_id=c.id))
        once(("cc", r["cost_centre"]), lambda: CostCentre(code=r["cost_centre"], name=r["cost_centre"]))
    s.flush()


def main(path: str, fx_path: str | None = None) -> None:
    rows = list(csv.DictReader(open(path, encoding="utf-8-sig")))
    skipped: list[str] = []
    s = Session(get_engine())
    if s.scalar(select(Employee.id).limit(1)):
        sys.exit("Database already contains employees; refusing to load into it.")
    load_reference(s, rows)

    created: dict[str, tuple[Employee, dict]] = {}
    for r in rows:
        if r["actual_last_working_date"] and r["actual_last_working_date"] < r["start_date"]:
            skipped.append(f"{r['employee_id']}: last working date {r['actual_last_working_date']} precedes start {r['start_date']}")
            continue
        body = EmployeeCreate(
            employee_id=r["employee_id"], start_date=d(r["start_date"]), continuous_service_date=d(r["continuous_service_date"]),
            contract_type="permanent" if r["contract_type"] == "Permanent" else "fixed_term",
            working_pattern="full_time" if r["work_pattern"] == "Full-time" else "part_time", fte=Decimal(r["fte"]),
            assignment=AssignmentInput(
                business_unit=r["business_unit_id"], division=r["division_id"], department=r["department_id"],
                legal_entity=r["entity_id"], country=COUNTRY[r["employing_country"]], work_location=slug(r["work_location"]),
                cost_centre=r["cost_centre"], job_title=r["job_title"], grade=r["grade"], position_id=r["position_id"],
                manager_employee_id=r.get("manager_employee_id") or None,
                slt_member_employee_id=r.get("slt_member_employee_id") or None,
                exco_employee_id=r.get("exco_employee_id") or None),
            compensation=CompensationInput(base_salary=Decimal(r["base_salary_annual"]), currency_code=r["salary_currency"]))
        emp = emp_svc.create_employee(s, body)
        eff = max(d(r["salary_effective_date"]), d(r["start_date"]))
        comp = s.scalars(select(EmployeeCompensation).where(EmployeeCompensation.employee_pk == emp.id)).one()
        comp.effective_from = eff  # the file's salary effective date (never before start)
        created[r["employee_id"]] = (emp, r)

    for eid, (emp, r) in created.items():
        eff = max(d(r["cost_effective_date"]), d(r["start_date"]))
        for col, (name, override) in COMPONENTS.items():
            amt = Decimal(r[col])
            if amt:
                s.add(EmployeeCostComponent(
                    component_key=f"{emp.id}|{name}", employee_pk=emp.id, component=name, amount=amt,
                    currency_code=r["salary_currency"], fte_prorated=True, is_override=override, effective_from=eff,
                    change_reason="Loaded from source test file"))
        s.add(EmployeeBonusActual(employee_pk=emp.id, period=date(TODAY.year, TODAY.month, 1),
                                  amount=Decimal(r["actual_bonus_paid_ytd"]), currency_code=r["salary_currency"]))
        fte = Decimal(r["fte"])
        pos = Position(position_id=r["position_id"], status="approved", approval_date=d(r["start_date"]))
        s.add(pos)
        s.flush()
        a = s.scalars(select(EmployeeAssignment).where(EmployeeAssignment.employee_pk == emp.id)).one()
        s.add(PositionBaseline(
            position_pk=pos.id, effective_from=d(r["start_date"]), business_unit_id=a.business_unit_id,
            division_id=a.division_id, department_id=a.department_id, legal_entity_id=a.legal_entity_id,
            country_id=a.country_id, work_location_id=a.work_location_id, cost_centre_id=a.cost_centre_id,
            job_title=r["job_title"], grade=r["grade"], approved_fte=fte, currency_code=r["salary_currency"],
            approved_cost=(Decimal(r["total_employment_cost_annual"]) * fte).quantize(Decimal("0.01"))))
        s.add(PositionOccupant(position_pk=pos.id, employee_pk=emp.id, effective_from=d(r["start_date"]), fte=fte))
    s.flush()

    for eid, (emp, r) in created.items():  # lifecycle last: leaving closes assignment, FTE, pay and the seat
        if r["lifecycle_status"] == "Notice":
            emp_svc.set_notice(s, emp, d(r["expected_leave_date"]))
        elif r["lifecycle_status"] == "Leaver":
            emp_svc.set_leaver(s, emp, d(r["actual_last_working_date"]))

    # Illustrative FX so USD reporting works in the demo. NOT real rates.
    if fx_path:
        for f in csv.DictReader(open(fx_path, encoding="utf-8-sig")):
            s.add(FxRate(base_currency=f["base_currency"], quote_currency=f["quote_currency"], rate_date=d(f["rate_date"]),
                         rate_type=f["rate_type"], rate=Decimal(f["rate"]), source=f["source"]))
    else:
        for ccy, rate in (("EUR", "1.08"), ("GBP", "1.27"), ("CAD", "0.73")):
            s.add(FxRate(base_currency=ccy, quote_currency="USD", rate_date=date(TODAY.year, TODAY.month, 1),
                         rate_type="monthly_average", rate=Decimal(rate), source="DEMO-ILLUSTRATIVE-NOT-REAL"))
    s.add(FxPolicy(report_type="staff_cost", rate_type="monthly_average", max_age_days=60))

    creds = []
    for email, role in (("admin@demo.local", "admin"), ("hr@demo.local", "hr"), ("finance@demo.local", "finance")):
        pw = secrets.token_urlsafe(14)
        s.add(User(email=email, password_hash=hash_password(pw), role=role))
        creds.append(f"{role:8} {email}  {pw}")
    record_audit(s, action="demo_load", object_type="dataset", object_id=Path(path).name, source="loader",
                 after={"employees": len(created), "skipped": len(skipped)})
    s.commit()
    Path(__file__).resolve().parents[1].joinpath("dev-credentials.txt").write_text(
        "DEV ONLY - local test logins\n" + "\n".join(creds) + "\n")
    print(f"Loaded {len(created)} employees, {len(skipped)} skipped")
    for x in skipped:
        print("  skipped:", x)
    print(Counter(r["lifecycle_status"] for r in rows))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
