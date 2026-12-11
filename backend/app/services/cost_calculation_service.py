"""Fully loaded employee cost.

Convention: ``employee_compensation.base_salary`` is the ANNUAL FULL-TIME-EQUIVALENT salary.
Per component:  FTE-basis amount (assumption)  and  actual amount (= FTE-basis x FTE where pro-rated).
Percentage rules apply to the ACTUAL salary (base x FTE), with cap/threshold applied to that figure.
Every line carries its source, rule version and an explanation; totals are sums of rounded lines.
"""
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Employee, EmployeeAssignment, EmployeeCapacity, EmployeeCompensation
from app.models.cost import COMPONENTS, STATUTORY, CostRule, EmployeeCostComponent
from app.services.effective_dating_service import get_as_at
from app.services.employee_service import DomainError, _Lookup
from app.services.fx_conversion_service import convert, money, resolve_policy

from app.models import Country, LegalEntity


def find_rule(session: Session, country: str, entity: str, component: str, as_at: date,
              cache: dict | None = None) -> CostRule | None:
    ck = (country, entity, component, as_at)
    if cache is not None and ck in cache:
        return cache[ck]
    found = None
    for key in (f"{country}/{entity}|{component}", f"{country}|{component}"):  # entity override wins
        rule = get_as_at(session, CostRule, "rule_key", key, as_at)
        if rule:
            found = rule
            break
    if cache is not None:
        cache[ck] = found
    return found


class CalcContext:
    """Per-request caches for bulk runs (dashboards, summaries). Results are identical to uncached runs."""

    def __init__(self, session: Session):
        self.lk = _Lookup(session)
        self.rules: dict = {}
        # Keys that have at least one employee-level component row (any date): a superset, so skipping the rest is safe.
        self.component_keys = frozenset(session.scalars(select(EmployeeCostComponent.component_key).distinct()))


def _fx(session, amount: Decimal, frm: str, to: str, as_at: date, report_type: str, notes: list[str]) -> Decimal:
    if frm == to:
        return amount
    c = convert(session, amount, frm, to, as_at, report_type)
    notes.append(f"converted {frm}->{to} at {c['fx']['rate']} ({c['fx']['rate_type']}, {c['fx']['rate_date']})")
    return c["amount"]


def _rule_line(session, rule: CostRule, actual_base: Decimal, fte: Decimal, ccy: str, as_at: date,
               report_type: str) -> tuple[Decimal, Decimal, bool, list[str]]:
    notes = [f"rule {rule.rule_key} v{rule.rule_version} ({rule.method})"]
    if rule.method == "percent_of_base":
        earn = actual_base
        if rule.cap is not None:
            earn = min(earn, rule.cap)
            notes.append(f"earnings capped at {rule.cap}")
        if rule.threshold is not None:
            earn = max(earn - rule.threshold, Decimal(0))
            notes.append(f"threshold {rule.threshold} deducted")
        actual = money(earn * (rule.rate or Decimal(0)))
        notes.append(f"{rule.rate} x {money(earn)} on actual salary")
        return money(actual / fte), actual, True, notes
    amt = _fx(session, rule.fixed_amount or Decimal(0), rule.currency_code or ccy, ccy, as_at, report_type, notes)
    actual = money(amt * fte) if rule.fte_prorated else money(amt)
    notes.append("fixed annual amount" + (", pro-rated by FTE" if rule.fte_prorated else ", not pro-rated"))
    return money(amt), actual, rule.fte_prorated, notes


def component_lines(session: Session, ctx: "CalcContext", employee_pk, base_salary: Decimal, fte: Decimal, ccy: str,
                    country: str, entity: str, as_at: date, report_type: str = "staff_cost") -> tuple[list[dict[str, Any]], list[str]]:
    """Cost lines for a salary/FTE/country/entity. ``employee_pk`` None = a hypothetical hire (rules only).

    Shared by live costing and scenario modelling, so a scenario uses exactly the live rules.
    """
    base_actual = money(base_salary * fte)
    lines: list[dict[str, Any]] = [{
        "component": "base_salary", "fte_amount": money(base_salary), "actual_amount": base_actual,
        "source": "compensation", "fte_prorated": True, "rule_version": None, "validated": True,
        "explanation": [f"annual FTE-equivalent salary {money(base_salary)} x FTE {fte}"]}]
    warnings: list[str] = []

    for name in COMPONENTS:
        ckey = f"{employee_pk}|{name}"
        ec = get_as_at(session, EmployeeCostComponent, "component_key", ckey, as_at) if employee_pk is not None and ckey in ctx.component_keys else None
        if ec:
            notes = ["employee-level override" if ec.is_override else "employee-level amount"]
            amt = _fx(session, ec.amount, ec.currency_code, ccy, as_at, report_type, notes)
            actual = money(amt * fte) if ec.fte_prorated else money(amt)
            line = {"fte_amount": money(amt), "actual_amount": actual, "source": "override" if ec.is_override else "employee",
                    "fte_prorated": ec.fte_prorated, "rule_version": None, "validated": True}
        elif (rule := find_rule(session, country, entity, name, as_at, ctx.rules)):
            fte_amt, actual, prorated, notes = _rule_line(session, rule, base_actual, fte, ccy, as_at, report_type)
            line = {"fte_amount": fte_amt, "actual_amount": actual, "source": "rule", "fte_prorated": prorated,
                    "rule_version": rule.rule_version, "validated": rule.validated_by is not None}
            if not line["validated"]:
                warnings.append(f"{name}: rule {rule.rule_key} v{rule.rule_version} is not Finance-validated")
        else:
            line = {"fte_amount": Decimal("0.00"), "actual_amount": Decimal("0.00"), "source": "none",
                    "fte_prorated": True, "rule_version": None, "validated": False}
            notes = ["no value or rule in force"]
            if name in STATUTORY:
                warnings.append(f"{name}: no rule for {country}/{entity} on {as_at}; cost understated")
        lines.append({"component": name, **line, "explanation": notes})

    return lines, warnings


def calculate(session: Session, emp: Employee, as_at: date, reporting_currency: str | None = None,
              report_type: str = "staff_cost", ctx: "CalcContext | None" = None) -> dict[str, Any]:
    ctx = ctx or CalcContext(session)
    comp = get_as_at(session, EmployeeCompensation, "employee_pk", emp.id, as_at)
    cap = get_as_at(session, EmployeeCapacity, "employee_pk", emp.id, as_at)
    asg = get_as_at(session, EmployeeAssignment, "employee_pk", emp.id, as_at)
    if not (comp and cap and asg):
        raise DomainError("No compensation, FTE or assignment in force on that date")
    lk = ctx.lk
    country, entity = lk.code(Country, asg.country_id), lk.code(LegalEntity, asg.legal_entity_id)
    ccy, fte = comp.currency_code, cap.fte
    lines, warnings = component_lines(session, ctx, emp.id, comp.base_salary, fte, ccy, country, entity, as_at,
                                      report_type)

    total_fte = sum((l["fte_amount"] for l in lines), Decimal(0))
    total_actual = sum((l["actual_amount"] for l in lines), Decimal(0))
    out: dict[str, Any] = {
        "employee_id": emp.employee_id, "as_at": as_at.isoformat(), "fte": str(fte),
        "payroll_currency": ccy, "country": country, "legal_entity": entity,
        "lines": lines, "total_fte_cost": total_fte, "total_actual_cost": total_actual,
        "warnings": warnings, "reporting_currency": ccy, "fx": None,
    }
    if reporting_currency and reporting_currency != ccy:
        pol = resolve_policy(session, report_type)
        from app.services.fx_conversion_service import get_rate

        r = get_rate(session, ccy, reporting_currency, as_at, pol.rate_type, pol.max_age_days)
        for l in lines:  # convert line by line so converted lines still sum to the converted total
            l["fte_amount_reporting"] = money(l["fte_amount"] * r.rate)
            l["actual_amount_reporting"] = money(l["actual_amount"] * r.rate)
        out.update(reporting_currency=reporting_currency, fx=r.describe(),
                   total_fte_cost_reporting=sum((l["fte_amount_reporting"] for l in lines), Decimal(0)),
                   total_actual_cost_reporting=sum((l["actual_amount_reporting"] for l in lines), Decimal(0)))
    return out


def jsonable(calc: dict[str, Any]) -> dict[str, Any]:
    def conv(v):
        if isinstance(v, Decimal):
            return str(v)
        if isinstance(v, dict):
            return {k: conv(x) for k, x in v.items()}
        if isinstance(v, list):
            return [conv(x) for x in v]
        return v
    return conv(calc)
