"""Seed DEMO records at every stage of the hiring flow, through the real API so every rule and approval applies.

Stages created (positions DEMO-01 .. DEMO-10, people "Demo ..."):
  01-02 role approval pending (02 half approved)   03 approved: vacancy opened by itself  04 vacancy open, no offer yet
  05 offer awaiting approval                       06 offer approved, not issued     07 offer issued
  08 offer accepted, starter without ID            09 starter with ID               10 starter commenced (new employee)
  plus a notice (leaver) and a draft movement on existing employees.

Usage (a SCRATCH copy of the database unless you mean it; it adds demo logins and records):
  SWP_DATABASE_URL=sqlite:///./scratch.db SWP_JWT_SECRET=... SWP_DEMO_PASSWORD=<12+ chars> python scripts/seed_hiring_demo.py
Logins it creates (all demo-*@example.com, the password you gave): demo-hr-requester (HR), and approvers
demo-hr1/2, demo-finance1/2, demo-exco1/2, demo-slt1..4. Sign in as demo-hr-requester to see the whole flow; as
demo-slt1 / demo-hr1 to see items waiting for a decision. Refuses to run twice.
"""
import logging
import os
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.database import get_engine  # noqa: E402
from app.core.permissions import Role  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models import (  # noqa: E402
    BusinessUnit, CostCentre, Country, Department, Division, Employee, LegalEntity, Position, User,
    UserScopeAssignment, WorkLocation,
)
from app.services import approval_workflow_service as wf  # noqa: E402

A = "/api/v1"
TODAY = date.today()
PASSWORD = os.environ.get("SWP_DEMO_PASSWORD", "")
EMAIL = "demo-{}@example.com"


def fail(msg: str) -> None:
    sys.exit(msg)


def ok(r, *codes):
    if r.status_code not in (codes or (200, 201)):
        fail(f"{r.request.method} {r.request.url.path} -> {r.status_code} {r.text[:300]}")
    return r.json()


def setup_users(s: Session, bu: BusinessUnit) -> None:
    divs = s.scalars(select(Division).where(Division.business_unit_id == bu.id)).all()
    plan = [("hr-requester", Role.HR), ("admin", Role.ADMIN), ("hr1", Role.HR), ("hr2", Role.HR), ("finance1", Role.FINANCE),
            ("finance2", Role.FINANCE), ("exco1", Role.EXCO), ("exco2", Role.EXCO)] + [(f"slt{n}", Role.SLT) for n in (1, 2, 3, 4)]
    for name, role in plan:
        u = User(email=EMAIL.format(name), password_hash=hash_password(PASSWORD), role=role.value)
        s.add(u)
        s.flush()
        if role == Role.EXCO:
            s.add(UserScopeAssignment(user_id=u.id, business_unit_id=bu.id))
        if role == Role.SLT:
            for d in divs:
                s.add(UserScopeAssignment(user_id=u.id, business_unit_id=bu.id, division_id=d.id))
    s.commit()


def login(c: TestClient, name: str) -> dict:
    r = c.post(f"{A}/auth/login", data={"username": EMAIL.format(name), "password": PASSWORD})
    return {"Authorization": f"Bearer {ok(r)['access_token']}"}


def who(role: str, n: int, c: TestClient) -> dict:
    if role == "manager":  # managers have no login: the division's SLT covers that step
        role, n = "slt", n + 2
    return login(c, f"{role}{n}")


def decide(c: TestClient, rid: str, steps: int | None = None) -> dict:
    """Approve with a different approver per step; stop after `steps` decisions (None = to the end)."""
    used: dict[str, int] = {}
    done = 0
    while steps is None or done < steps:
        req = ok(c.get(f"{A}/approvals/requests/{rid}", headers=login(c, "admin")))
        if req["status"] != "pending":
            return req
        role = req["current_step"]["role"]
        used[role] = used.get(role, 0) + 1
        ok(c.post(f"{A}/approvals/requests/{rid}/decide", headers=who(role, used[role], c),
                  json={"decision": "approve", "comment": "Demo approval"}))
        done += 1
    return ok(c.get(f"{A}/approvals/requests/{rid}", headers=login(c, "admin")))


def main() -> None:
    logging.disable(logging.INFO)
    if len(PASSWORD) < 12:
        fail("Set SWP_DEMO_PASSWORD (12+ characters): it becomes the password of the demo logins.")
    s = Session(get_engine())
    if s.scalar(select(Position.id).where(Position.position_id == "DEMO-01")):
        fail("Demo hiring data is already present; nothing to do.")
    bu = s.scalars(select(BusinessUnit).join(Division, Division.business_unit_id == BusinessUnit.id)
                   .join(Department, Department.division_id == Division.id).order_by(BusinessUnit.code)).first()
    if bu is None:
        fail("No business unit with a division and department: load the reference data first.")
    div = s.scalars(select(Division).join(Department, Department.division_id == Division.id)
                    .where(Division.business_unit_id == bu.id).order_by(Division.code)).first()
    dep = s.scalars(select(Department).where(Department.division_id == div.id).order_by(Department.code)).first()
    ent = s.scalars(select(LegalEntity).order_by(LegalEntity.code)).first()
    ctry = s.get(Country, ent.country_id)
    loc = s.scalars(select(WorkLocation).where(WorkLocation.country_id == ctry.id)).first()
    cc = s.scalars(select(CostCentre).order_by(CostCentre.code)).first()
    ccy = ctry.currency_code
    people = s.scalars(select(Employee.employee_id).order_by(Employee.employee_id).limit(2)).all()

    c = TestClient(create_app())
    setup_users(s, bu)
    if not wf.has_active_policy(s, "headcount"):
        ok(c.post(f"{A}/approvals/policies/install-defaults", headers=login(c, "admin")))
    hr = login(c, "hr-requester")

    def position(n: int, title: str) -> str:
        pid = f"DEMO-{n:02d}"
        ok(c.post(f"{A}/positions", headers=hr, json={
            "position_id": pid, "effective_from": str(TODAY - timedelta(days=30)),
            "baseline": {"assignment": {"business_unit": bu.code, "division": div.code, "department": dep.code,
                                        "legal_entity": ent.code, "country": ctry.code, "work_location": loc.code,
                                        "cost_centre": cc.code, "job_title": title, "grade": "G5"},
                         "approved_fte": "1.0", "salary_min": "40000", "salary_max": "70000", "currency_code": ccy,
                         "approved_cost": "90000"}}))
        return pid

    def raise_headcount(pid: str) -> str:
        return ok(c.post(f"{A}/approvals/requests", headers=hr, json={"request_type": "headcount", "subject_id": pid}))["id"]

    def approved(n: int, title: str) -> str:
        pid = position(n, title)
        decide(c, raise_headcount(pid))
        return pid

    def vacancy(pid: str) -> str:
        ref = ok(c.post(f"{A}/recruitment/vacancies", headers=hr, json={
            "position_id": pid, "fte": "1.0", "target_start_date": str(TODAY + timedelta(days=45)),
            "proposed_salary_min": "45000", "proposed_salary_max": "65000"}))["vacancy_ref"]
        return ref

    def offer(vref: str, name: str, salary: str) -> str:
        return ok(c.post(f"{A}/recruitment/vacancies/{vref}/offer", headers=hr, json={
            "candidate_name": name, "proposed_salary": salary, "currency_code": ccy, "contract_type": "permanent",
            "start_date": str(TODAY + timedelta(days=45)), "bonus_target": "3000", "benefits_cost": "2000"}))["offer_ref"]

    def submit(oref: str) -> str:
        return ok(c.post(f"{A}/offers/{oref}/submit", headers=hr))["approval_request_id"]

    def offer_at(n: int, title: str, name: str, upto: str) -> tuple[str, str]:
        """Take one candidate's offer as far as `upto`: submitted | authorised | issued | accepted."""
        pid = approved(n, title)
        oref = offer(vacancy(pid), name, "58000")
        rid = submit(oref)
        if upto == "submitted":
            decide(c, rid, 1)
            return pid, oref
        decide(c, rid)
        if upto == "authorised":
            return pid, oref
        ok(c.post(f"{A}/offers/{oref}/issue", headers=login(c, "hr1")))  # a different HR from the one who raised it
        if upto == "issued":
            return pid, oref
        ok(c.post(f"{A}/offers/{oref}/accept", headers=login(c, "hr1"), json={"acceptance_ref": f"DEMO-LETTER-{n:02d}"}))
        return pid, oref

    # 1-2 role approval
    raise_headcount(position(1, "Demo: Data Analyst"))
    decide(c, raise_headcount(position(2, "Demo: Finance Business Partner")), 1)
    # 3 approved, no vacancy
    approved(3, "Demo: HR Business Partner")
    # 4 vacancy open, no offer yet
    vacancy(approved(4, "Demo: Operations Analyst"))
    # 5-8 offers at each stage
    offer_at(5, "Demo: Product Analyst", "Demo Riley Chen", "submitted")
    offer_at(6, "Demo: Reward Analyst", "Demo Taylor Brooks", "authorised")
    offer_at(7, "Demo: Talent Partner", "Demo Jordan Ellis", "issued")
    offer_at(8, "Demo: Workforce Planner", "Demo Casey Nolan", "accepted")
    # 9 starter with an Employee ID, 10 commenced
    offer_at(9, "Demo: People Analyst", "Demo Drew Hart", "accepted")
    offer_at(10, "Demo: Payroll Specialist", "Demo Avery Stone", "accepted")
    starters = {x["candidate_name"]: x["starter_ref"] for x in ok(c.get(f"{A}/starters", headers=hr))}
    ok(c.post(f"{A}/starters/{starters['Demo Drew Hart']}/employee-id", headers=hr, json={"employee_id": "DEMO-E009"}))
    ok(c.post(f"{A}/starters/{starters['Demo Avery Stone']}/employee-id", headers=hr, json={"employee_id": "DEMO-E010"}))
    ok(c.post(f"{A}/starters/{starters['Demo Avery Stone']}/commence", headers=hr,
              json={"actual_start_date": str(TODAY), "fte": "1.0", "working_pattern": "full_time"}))
    # leaver on notice and a draft movement, on existing employees
    if len(people) == 2:
        ok(c.post(f"{A}/employees/{people[0]}/lifecycle/notice", headers=hr, json={"expected_leave_date": str(TODAY + timedelta(days=60))}))
        ok(c.post(f"{A}/movements", headers=hr, json={"employee_id": people[1], "kind": "capacity", "reason": "Demo: move to four days",
                                                      "effective_from": str(TODAY + timedelta(days=30)), "change": {"fte": "0.8"}}))
    print("Demo hiring data created. Sign in as demo-hr-requester@example.com (flow) or demo-slt1@example.com (approver).")


if __name__ == "__main__":
    main()
