"""HR <-> Finance reconciliation for one month, matched on employee id.

HR side  = the register plus the cost engine (salary x FTE, employee-level amounts, validated country rules).
Finance  = the monthly payroll cost file. Nothing is assumed: a component with no HR basis is reported as such,
never treated as a match or a variance. Differences are flagged beyond a tolerance the user chooses (default: only
penny rounding), because Finance and HR have not agreed an acceptable threshold.
"""
from calendar import monthrange
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Employee, EmploymentRecord, PayrollCostRecord
from app.services import cost_calculation_service as calc
from app.services.employee_service import DomainError, NotFound
from app.services.fx_conversion_service import HUB, FxError, get_rate, money

ROUNDING = Decimal("0.01")
SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}
# finance column -> cost-engine component
FIELD_TO_COMPONENT = {
    "base_pay": "base_salary", "employer_social_security": "employer_social_security",
    "employer_pension": "employer_pension", "bonus": "target_bonus", "benefits": "benefits_total",
    "other_allowances": "other_allowances", "other_employment_costs": "other_employment_costs",
}


def month_bounds(period: date) -> tuple[date, date]:
    return period, date(period.year, period.month, monthrange(period.year, period.month)[1])


def _issue(severity: str, code: str, eid: str | None, message: str, *, field: str | None = None,
           hr: Decimal | str | None = None, fin: Decimal | str | None = None, currency: str | None = None) -> dict:
    variance = None
    if isinstance(hr, Decimal) and isinstance(fin, Decimal):
        variance = str(money(fin - hr))
    return {"severity": severity, "code": code, "employee_id": eid or "", "field": field, "currency": currency,
            "hr_value": None if hr is None else str(hr), "finance_value": None if fin is None else str(fin),
            "variance": variance, "message": message}


def _flag(hr: Decimal, fin: Decimal, tolerance_pct: Decimal) -> bool:
    return abs(fin - hr) > max(ROUNDING, abs(hr) * tolerance_pct / 100)


def reconcile(session: Session, period: date, tolerance_pct: Decimal = Decimal(0)) -> dict[str, Any]:
    start, end = month_bounds(period)
    fin_rows = {r.employee_id: r for r in session.scalars(
        select(PayrollCostRecord).where(PayrollCostRecord.period == start))}
    people = {e.employee_id: (e, rec) for e, rec in session.execute(
        select(Employee, EmploymentRecord).join(EmploymentRecord, EmploymentRecord.employee_pk == Employee.id))}
    ctx = calc.CalcContext(session)
    issues: list[dict] = []
    matched = hr_only = 0
    hr_total: dict[str, Decimal] = defaultdict(Decimal)
    fin_total: dict[str, Decimal] = defaultdict(Decimal)
    currencies: set[str] = {r.currency_code for r in fin_rows.values()}

    for eid, (emp, rec) in sorted(people.items()):
        row = fin_rows.get(eid)
        employed = rec.start_date <= end and (rec.actual_last_working_date is None or rec.actual_last_working_date >= start)
        if row is None:
            if employed:
                hr_only += 1
                issues.append(_issue("error", "missing_in_finance", eid,
                                     f"On the HR register for {start:%Y-%m} but no Finance cost record"))
            continue
        if rec.start_date > end:
            issues.append(_issue("error", "paid_before_start", eid,
                                 f"Finance has a cost for {start:%Y-%m} but HR start date is {rec.start_date}"))
            continue
        if rec.actual_last_working_date and rec.actual_last_working_date < start:
            issues.append(_issue("error", "paid_after_leaving", eid,
                                 f"Finance has a cost for {start:%Y-%m} but HR last working day was "
                                 f"{rec.actual_last_working_date}"))
            continue
        matched += 1
        partial = rec.start_date > start or (rec.actual_last_working_date is not None and rec.actual_last_working_date < end)
        if partial:  # no proration rule has been agreed, so a part-month is never compared as a full month
            issues.append(_issue("info", "partial_month", eid,
                                 "Joined or left during this month; amounts not compared because no proration rule is defined"))
            currencies.add(row.currency_code)
            continue
        _compare(session, ctx, emp, rec, row, start, tolerance_pct, issues, hr_total, fin_total, currencies)

    for eid in sorted(set(fin_rows) - set(people)):
        issues.append(_issue("error", "unknown_employee", eid,
                             "Finance cost record has an employee id that is not on the HR register"))
    finance_only = len(set(fin_rows) - set(people))
    issues.sort(key=lambda i: (SEVERITY_ORDER[i["severity"]], i["code"], i["employee_id"], i["field"] or ""))
    counts: dict[str, int] = defaultdict(int)
    for i in issues:
        counts[i["severity"]] += 1
    return {
        "period": f"{start:%Y-%m}", "tolerance_pct": str(tolerance_pct), "fx_gaps": _fx_gaps(session, currencies, end),
        "summary": {"matched": matched, "hr_only": hr_only, "finance_only": finance_only,
                    "finance_records": len(fin_rows), "errors": counts["error"], "warnings": counts["warning"],
                    "info": counts["info"],
                    "hr_total": {c: str(v) for c, v in sorted(hr_total.items())},
                    "finance_total": {c: str(v) for c, v in sorted(fin_total.items())}},
        "issues": issues,
    }


def _compare(session, ctx, emp, rec, row, start, tol, issues, hr_total, fin_total, currencies) -> None:
    eid = emp.employee_id
    try:
        c = calc.calculate(session, emp, max(start, rec.start_date), None, "staff_cost", ctx)
    except (DomainError, NotFound):
        issues.append(_issue("warning", "no_hr_cost_basis", eid,
                             "HR has no salary, FTE or assignment in force this month; nothing to compare"))
        return
    ccy = c["payroll_currency"]
    currencies.add(ccy)
    if row.currency_code != ccy:
        issues.append(_issue("error", "currency_mismatch", eid,
                             f"Finance currency {row.currency_code} differs from HR payroll currency {ccy}; "
                             "amounts not compared", currency=row.currency_code))
        return
    fin_total[ccy] += row.total_cost
    hr_total[ccy] += sum((money(l["actual_amount"] / 12) for l in c["lines"]), Decimal(0))
    lines = {l["component"]: l for l in c["lines"]}
    no_basis: list[str] = []
    for fld, comp in FIELD_TO_COMPONENT.items():
        fin_amt: Decimal = getattr(row, fld)
        line = lines[comp]
        if line["source"] == "none":
            if fin_amt > 0:
                no_basis.append(fld)
            continue
        hr_amt = money(line["actual_amount"] / 12)
        if _flag(hr_amt, fin_amt, tol):
            code = "base_pay_variance" if fld == "base_pay" else "component_variance"
            issues.append(_issue("warning", code, eid,
                                 f"{fld}: Finance {fin_amt} vs HR {hr_amt} {ccy} (HR = annual {line['actual_amount']} / 12)",
                                 field=fld, hr=hr_amt, fin=fin_amt, currency=ccy))
    if no_basis:
        issues.append(_issue("info", "no_hr_basis", eid,
                             f"Finance has costs with no HR amount or rule to compare against: {', '.join(no_basis)}",
                             currency=ccy))


def _fx_gaps(session: Session, currencies: set[str], month_end: date) -> list[str]:
    gaps = []
    for ccy in sorted(currencies - {HUB}):
        try:
            get_rate(session, ccy, HUB, month_end, "monthly_average", 31)
        except FxError:
            gaps.append(ccy)
    return gaps
