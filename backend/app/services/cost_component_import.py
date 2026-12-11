"""HR cost-component file: annual on-top costs per employee id -> employee-level cost components.

Amounts are annual ACTUAL amounts for the person (already reflecting their FTE), so they are stored as not
pro-rated. Statutory components are stored as overrides of the country rule, which is why Finance
(cost:override) loads this file. Create-only: an employee who already has components is refused.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import record_audit
from app.models import Employee, EmployeeCompensation
from app.models.cost import STATUTORY, EmployeeCostComponent
from app.services import employee_service as emp_svc
from app.services.effective_dating_service import add_version, get_as_at

FIELDS = {  # file column -> cost-engine component
    "employer_social_security_annual": "employer_social_security", "employer_pension_annual": "employer_pension",
    "target_bonus_annual": "target_bonus", "benefits_total_annual": "benefits_total",
    "other_allowances_annual": "other_allowances", "other_employment_costs_annual": "other_employment_costs",
}
COLUMNS = ["employee_id", "salary_currency", "cost_effective_date", *FIELDS]
MAX_AMOUNT = Decimal("999999999999.99")
REASON = "HR cost file import"


def _amount(raw: str | None) -> Decimal | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    d = Decimal(raw)  # InvalidOperation handled by caller
    if not d.is_finite() or d < 0 or d > MAX_AMOUNT or -d.as_tuple().exponent > 2:
        raise InvalidOperation
    return d


def _row(session: Session, r: dict, emp_cache: dict) -> tuple[dict | None, list[tuple[str, str]]]:
    errs: list[tuple[str, str]] = []
    eid = (r.get("employee_id") or "").strip()
    emp = emp_cache.get(eid)
    if emp is None and eid:
        emp = session.scalar(select(Employee).where(Employee.employee_id == eid))
        emp_cache[eid] = emp
    if emp is None:
        return None, [("employee_id", f"{eid or '(blank)'} is not on the HR register")]
    try:
        eff = date.fromisoformat((r.get("cost_effective_date") or "").strip())
    except ValueError:
        errs.append(("cost_effective_date", "cost_effective_date must be a date (YYYY-MM-DD)"))
        eff = None
    ccy = (r.get("salary_currency") or "").strip()
    start = emp_svc._employment(session, emp).start_date
    comp = get_as_at(session, EmployeeCompensation, "employee_pk", emp.id, max(eff or start, start))
    if comp is not None and comp.currency_code != ccy:
        errs.append(("salary_currency", f"{ccy or '(blank)'} differs from the HR payroll currency {comp.currency_code}"))
    amounts: dict[str, Decimal] = {}
    for col, comp_name in FIELDS.items():
        try:
            v = _amount(r.get(col))
        except InvalidOperation:
            errs.append((col, f"{col} must be zero or more with at most 2 decimal places"))
            continue
        if v is not None:
            amounts[comp_name] = v
    if session.scalar(select(EmployeeCostComponent.id).where(EmployeeCostComponent.employee_pk == emp.id).limit(1)):
        errs.append(("employee_id", f"{eid} already has cost components; imports create only"))
    return {"emp": emp, "effective_from": max(eff, start) if eff else None, "currency": ccy, "amounts": amounts}, errs


def validate(session: Session, rows: list[dict]) -> list[dict]:
    errors, seen, cache = [], set(), {}
    for i, r in enumerate(rows, start=2):
        _, errs = _row(session, r, cache)
        errors += [{"row": i, "field": f, "message": m} for f, m in errs]
        eid = (r.get("employee_id") or "").strip()
        if eid in seen:
            errors.append({"row": i, "field": "employee_id", "message": f"Duplicate {eid} in file"})
        seen.add(eid)
    return errors


def apply(session: Session, rows: list[dict], actor: dict) -> int:
    cache: dict = {}
    n = 0
    for r in rows:
        v, errs = _row(session, r, cache)
        if errs or v is None:
            raise ValueError(f"Invalid cost row for {r.get('employee_id')}")
        for comp_name, amt in v["amounts"].items():
            add_version(session, EmployeeCostComponent, "component_key", f"{v['emp'].id}|{comp_name}",
                        {"employee_pk": v["emp"].id, "component": comp_name, "amount": amt,
                         "currency_code": v["currency"], "fte_prorated": False,
                         "is_override": comp_name in STATUTORY, "set_by": actor["actor_id"]},
                        v["effective_from"], REASON)
            n += 1
    # Amounts are pay data: the audit trail records counts only.
    record_audit(session, **actor, action="hr_cost_import", object_type="employee_cost", object_id="batch",
                 after={"employees": len(rows), "components": n}, source="import")
    return len(rows)
