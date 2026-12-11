"""Scenario engine (spec 16.4): baseline from live records, proposed changes applied in memory only.

Baseline = active employees (costed with the live cost engine at the run date, day-prorated in start/leave months)
plus approved/active external commitments (remaining contract value spread evenly to the end date, split by
allocation). Pending starters and open vacancies are not in the baseline (they are listed in the notes).
Changes take effect from the first day of their period. Nothing is written to live records: the only write is the
ScenarioResult row made by the caller.
"""
from __future__ import annotations

import copy
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Budget, BudgetLine, BusinessUnit, Country, Department, Division, Employee, EmployeeAssignment,
    EmployeeCapacity, EmployeeCompensation, EmploymentRecord, ExternalEngagement, ExternalInvoice, LegalEntity,
    Position,
)
from app.models.scenario import Scenario, ScenarioChange
from app.schemas.scenario import CHANGE_TYPES
from app.services import cost_calculation_service as calc
from app.services import external_service as ext
from app.services.effective_dating_service import get_as_at
from app.services.employee_service import DomainError
from app.services.finance_service import _add_months
from app.services.fx_conversion_service import Converter, FxError, convert, money

ZERO = Decimal(0)
COST_REPORT = "forecast"
MAX_WARNINGS = 500
BUDGET_REPORT = "budget_variance"
BUDGET_CATEGORIES = ("employee_cost", "external_cost")
NOTES = ["Baseline = employees on the register (future start dates count from their start date) and approved "
         "external commitments at the run date; recruitment starters awaiting commencement and open vacancies are "
         "not included.",
         "Changes apply from the first day of their month; costs use the live country/entity rules at the run date.",
         "Annualised impact = (scenario - baseline) full monthly run-rate of everyone and everything still in place "
         "at the end of the horizon x 12, excluding one-off costs.",
         "Budget variance compares employee + external cost with the approved budget; one-off exit costs are shown "
         "separately."]


class ScenarioError(DomainError):
    pass


@dataclass
class State:
    active: bool
    bu: str = ""
    division: str = ""
    department: str = ""
    country: str = ""
    entity: str = ""
    fte: Decimal = ZERO
    base: Decimal = ZERO     # annual full-time-equivalent salary (people)
    factor: Decimal = Decimal(1)  # external spend multiplier


@dataclass
class Item:
    key: str
    kind: str  # employee | hire | position | external
    ccy: str
    states: dict[int, State]
    emp_pk: Any = None
    start: date | None = None
    end: date | None = None
    position_id: str | None = None
    monthly_external: Decimal = ZERO  # reporting currency, external only
    one_off: dict[int, Decimal] = field(default_factory=dict)

    def state(self, k: int) -> State:
        return self.states[max(i for i in self.states if i <= k)]

    def apply(self, k: int, fn) -> None:
        """Change every state from month k onwards (later changes already recorded keep their own edits)."""
        if k not in self.states:
            self.states[k] = copy.copy(self.state(k))
        for i in [i for i in self.states if i >= k]:
            self.states[i] = fn(copy.copy(self.states[i]))


def months(start: str, n: int) -> list[date]:
    y, m = map(int, start.split("-"))
    return [_add_months(date(y, m, 1), i) for i in range(n)]


def label(d: date) -> str:
    return f"{d.year}-{d.month:02d}"


class Engine:
    def __init__(self, session: Session, sc: Scenario, as_at: date):
        self.s, self.sc, self.as_at = session, sc, as_at
        self.months = months(sc.start_period, sc.horizon_months)
        self.idx = {label(m): i for i, m in enumerate(self.months)}
        self.ctx = calc.CalcContext(session)
        self.lk = self.ctx.lk
        self.conv = Converter(session, sc.currency_code, as_at, COST_REPORT)
        self.warnings: list[str] = []
        self.items: list[Item] = []
        self._cost: dict[tuple, Decimal] = {}

    # ---------- baseline ----------
    def _month_end(self, k: int) -> date:
        return _add_months(self.months[k], 1) - timedelta(days=1)

    def load_baseline(self) -> None:
        first, last = self.months[0], self._month_end(len(self.months) - 1)
        rows = self.s.execute(select(EmploymentRecord, Employee).join(Employee, Employee.id == EmploymentRecord.employee_pk))
        for er, emp in rows:
            leave = er.actual_last_working_date or er.expected_leave_date
            ref = max(er.start_date, self.as_at)
            if er.start_date > last or (leave is not None and (leave < first or leave < ref)):
                continue
            comp = get_as_at(self.s, EmployeeCompensation, "employee_pk", emp.id, ref)
            cap = get_as_at(self.s, EmployeeCapacity, "employee_pk", emp.id, ref)
            asg = get_as_at(self.s, EmployeeAssignment, "employee_pk", emp.id, ref)
            if not (comp and cap and asg):
                self.warnings.append(f"{emp.employee_id}: no salary, FTE or assignment in force; not in baseline")
                continue
            st = State(True, self.lk.code(BusinessUnit, asg.business_unit_id), self.lk.code(Division, asg.division_id),
                       self.lk.code(Department, asg.department_id), self.lk.code(Country, asg.country_id),
                       self.lk.code(LegalEntity, asg.legal_entity_id), cap.fte, comp.base_salary)
            self.items.append(Item(emp.employee_id, "employee", comp.currency_code, {0: st}, emp.id, er.start_date,
                                   leave, asg.position_id))
        self._load_external()

    def _load_external(self) -> None:
        this_month = date(self.as_at.year, self.as_at.month, 1)
        for e in self.s.scalars(select(ExternalEngagement).where(ExternalEngagement.status.in_(("approved", "active")))):
            t = ext.terms_at(self.s, e, self.as_at)
            from_m = max(date(e.start_date.year, e.start_date.month, 1), this_month)
            if t is None or t.end_date < from_m:
                continue
            spent = sum((convert(self.s, i.amount, i.currency_code, t.currency_code, i.period, "external_cost")["amount"]
                         for i in self.s.scalars(select(ExternalInvoice).where(ExternalInvoice.engagement_pk == e.id))), ZERO)
            left = max(t.total_contract_value - spent, ZERO)
            n = (t.end_date.year - from_m.year) * 12 + t.end_date.month - from_m.month + 1
            allocs = ext.allocations_at(self.s, e, max(self.as_at, e.start_date)) or ext.allocations_at(self.s, e, e.start_date)
            if not allocs:
                self.warnings.append(f"{e.engagement_id}: no allocations; not in baseline")
                continue
            monthly = self.conv(left / n, t.currency_code)
            for a in allocs:
                st = State(True, self.lk.code(BusinessUnit, a.business_unit_id))
                self.items.append(Item(e.engagement_id, "external", t.currency_code, {0: st}, start=from_m,
                                       end=t.end_date, monthly_external=monthly * a.percent / 100))

    # ---------- changes ----------
    def _k(self, period: str) -> int:
        if period not in self.idx:
            raise ScenarioError(f"Period {period} is outside the scenario horizon")
        return self.idx[period]

    def _people(self, ids: list[str]) -> list[Item]:
        found = {i.key: i for i in self.items if i.kind == "employee"}
        missing = [x for x in ids if x not in found]
        if missing:
            raise ScenarioError(f"Not in the baseline workforce: {', '.join(missing[:10])}")
        return [found[x] for x in dict.fromkeys(ids)]

    def _code(self, model, code: str, what: str) -> str:
        if self.s.scalar(select(model.id).where(model.code == code)) is None:
            raise ScenarioError(f"Unknown {what} {code}")
        return code

    def _org(self, p) -> dict[str, str]:
        return {"bu": self._code(BusinessUnit, p.business_unit, "business unit"),
                "division": self._code(Division, p.division, "division"),
                "department": self._code(Department, p.department, "department")}

    def _new_people(self, kind: str, key: str, p, k: int, count: int) -> None:
        org = self._org(p)
        st = State(True, **org, country=self._code(Country, p.country, "country"),
                   entity=self._code(LegalEntity, p.legal_entity, "legal entity"), fte=p.fte, base=p.base_salary)
        for n in range(count):
            self.items.append(Item(f"{key}-{n + 1}", kind, p.currency_code, {0: State(False), k: copy.copy(st)}))

    def apply_change(self, ch: ScenarioChange) -> None:
        model = CHANGE_TYPES.get(ch.change_type)
        if model is None:
            raise ScenarioError(f"Unknown change type {ch.change_type}")
        p, k = model.model_validate(ch.params), self._k(ch.period)
        getattr(self, f"_c_{ch.change_type}")(p, k, ch)

    def _c_add_headcount(self, p, k, ch):
        self._new_people("hire", f"NEW{ch.seq}", p, k, p.count)

    def _c_create_positions(self, p, k, ch):
        self._new_people("position", f"POS{ch.seq}", p, k, p.count)

    def _c_remove_employees(self, p, k, ch):
        people = self._people(p.employee_ids)
        exit_cost = self.conv(p.exit_cost, p.exit_cost_currency) if p.exit_cost else ZERO  # resolve before mutating
        for it in people:
            it.apply(k, lambda s: (setattr(s, "active", False), s)[1])
            if exit_cost:
                it.one_off[k] = it.one_off.get(k, ZERO) + exit_cost

    def _c_remove_position(self, p, k, ch):
        holders = [i for i in self.items if i.kind == "employee" and i.position_id == p.position_id]
        if not holders:
            if self.s.scalar(select(Position.id).where(Position.position_id == p.position_id)) is None:
                raise ScenarioError(f"Unknown position {p.position_id}")
            self.warnings.append(f"Change {ch.seq}: position {p.position_id} is vacant; no cost impact")
        for it in holders:
            it.apply(k, lambda s: (setattr(s, "active", False), s)[1])

    def _c_salary_change(self, p, k, ch):
        for it in self._people(p.employee_ids):
            it.apply(k, lambda s: (setattr(s, "base", s.base * (1 + p.pct / 100)), s)[1])

    def _c_fte_change(self, p, k, ch):
        for it in self._people([p.employee_id]):
            it.apply(k, lambda s: (setattr(s, "fte", p.fte), s)[1])

    def _c_move_org(self, p, k, ch):
        org = self._org(p)
        for it in self._people(p.employee_ids):
            it.apply(k, lambda s: (s.__dict__.update(org), s)[1])

    def _c_change_allocation(self, p, k, ch):
        country = self._code(Country, p.country, "country")
        entity = self._code(LegalEntity, p.legal_entity, "legal entity")
        for it in self._people(p.employee_ids):
            it.apply(k, lambda s: (s.__dict__.update(country=country, entity=entity), s)[1])

    def _externals(self, eid: str) -> list[Item]:
        found = [i for i in self.items if i.kind == "external" and i.key == eid]
        if not found:
            raise ScenarioError(f"{eid} is not an approved or active external engagement in the baseline")
        return found

    def _c_reduce_contractor_spend(self, p, k, ch):
        for it in self._externals(p.engagement_id):
            it.apply(k, lambda s: (setattr(s, "factor", s.factor * (1 - p.pct / 100)), s)[1])

    def _c_replace_external(self, p, k, ch):
        externals = self._externals(p.engagement_id)
        self._new_people("hire", f"REP{ch.seq}", p, k, 1)  # validates codes before anything is changed
        for it in externals:
            it.apply(k, lambda s: (setattr(s, "factor", ZERO), s)[1])

    # ---------- evaluation ----------
    def _share(self, it: Item, k: int) -> Decimal:
        first, last = self.months[k], self._month_end(k)
        lo, hi = max(first, it.start or first), min(last, it.end or last)
        if hi < lo:
            return ZERO
        if it.kind == "external":
            return Decimal(1)
        return Decimal((hi - lo).days + 1) / Decimal((last - first).days + 1)

    def _monthly_people(self, it: Item, st: State) -> Decimal:
        key = (it.emp_pk, st.base, st.fte, it.ccy, st.country, st.entity)
        if key not in self._cost:
            lines, warns = calc.component_lines(self.s, self.ctx, it.emp_pk, st.base, st.fte, it.ccy, st.country,
                                                st.entity, self.as_at, "staff_cost")
            self.warnings += [f"{it.key}: {w}" for w in warns]
            self._cost[key] = self.conv(sum((l["actual_amount"] for l in lines), ZERO), it.ccy) / 12
        return self._cost[key]

    def evaluate(self) -> dict[str, Any]:
        n = len(self.months)
        out = [{"headcount": 0, "fte": ZERO, "employee_cost": ZERO, "external_cost": ZERO, "one_off": ZERO}
               for _ in range(n)]
        by_bu: dict[str, Decimal] = defaultdict(lambda: ZERO)
        run_rate = ZERO  # full monthly cost of everything still in place at the end of the horizon
        end = self._month_end(n - 1)
        for it in self.items:
            st = it.state(n - 1)
            if st.active and (it.start or end) <= end and (it.end is None or it.end >= end):
                amt = it.monthly_external * st.factor if it.kind == "external" else self._monthly_people(it, st)
                run_rate += amt
                by_bu[st.bu] += amt
            for k in range(n):
                st, share = it.state(k), self._share(it, k)
                o = out[k]
                o["one_off"] += it.one_off.get(k, ZERO)
                if not st.active or share == 0:
                    continue
                if it.kind == "external":
                    amt = it.monthly_external * st.factor
                    o["external_cost"] += amt
                else:
                    amt = self._monthly_people(it, st) * share
                    o["employee_cost"] += amt
                    o["headcount"] += 1
                    o["fte"] += st.fte
        for o in out:
            o["total"] = o["employee_cost"] + o["external_cost"] + o["one_off"]
        return {"periods": out, "by_bu": by_bu, "run_rate": run_rate}


def budget_by_period(session: Session, sc: Scenario, as_at: date, labels: list[str], warnings: list[str]) -> list[Decimal] | None:
    rows = session.scalars(select(BudgetLine).join(Budget, Budget.id == BudgetLine.budget_pk).where(
        Budget.status == "approved", BudgetLine.period.in_(labels), BudgetLine.category.in_(BUDGET_CATEGORIES))).all()
    if not rows:
        return None
    conv = Converter(session, sc.currency_code, as_at, BUDGET_REPORT)
    out = [ZERO] * len(labels)
    pos = {p: i for i, p in enumerate(labels)}
    try:
        for r in rows:
            out[pos[r.period]] += conv(r.amount, r.currency_code)
    except FxError as exc:
        warnings.append(f"Budget not compared: {exc}")
        return None
    return out


def _ser(o: dict[str, Any]) -> dict[str, Any]:
    return {k: (str(money(v)) if isinstance(v, Decimal) else v) for k, v in o.items()}


def compute(session: Session, sc: Scenario, changes: list[ScenarioChange], as_at: date) -> dict[str, Any]:
    base = Engine(session, sc, as_at)
    base.load_baseline()
    scen = base.fork()
    # Apply in effective order (month, then entry order), so a later month's change is never overwritten by an
    # earlier month's change that happened to be entered afterwards.
    for ch in sorted(changes, key=lambda c: (c.period, c.seq)):
        try:
            scen.apply_change(ch)
        except (ScenarioError, ValueError) as exc:
            scen.warnings.append(f"Change {ch.seq} ({ch.change_type}) not applied: {exc}")
    b, s = base.evaluate(), scen.evaluate()
    labels = [label(m) for m in base.months]
    warnings = base.warnings + scen.warnings
    budget = budget_by_period(session, sc, as_at, labels, warnings)
    periods = []
    recur = lambda o: o["employee_cost"] + o["external_cost"]  # noqa: E731
    for i, lab in enumerate(labels):
        bp, sp = b["periods"][i], s["periods"][i]
        periods.append({"period": lab, "baseline": _ser(bp), "scenario": _ser(sp),
                        "delta_total": str(money(sp["total"] - bp["total"])),
                        "budget": None if budget is None else str(money(budget[i])),
                        # budgets cover employee and external cost; one-off exit costs are reported separately
                        "budget_variance": None if budget is None else str(money(recur(sp)) - money(budget[i]))})
    b_tot = sum((money(o["total"]) for o in b["periods"]), ZERO)
    s_tot = sum((money(o["total"]) for o in s["periods"]), ZERO)
    s_recur = sum((money(recur(o)) for o in s["periods"]), ZERO)
    last_b, last_s = b["periods"][-1], s["periods"][-1]
    bus = sorted(set(b["by_bu"]) | set(s["by_bu"]))
    summary = {
        "baseline_total": str(money(b_tot)), "scenario_total": str(money(s_tot)),
        "period_impact": str(money(s_tot - b_tot)),
        "annualised_impact": str(money((s["run_rate"] - b["run_rate"]) * 12)),
        "one_off_total": str(sum((money(o["one_off"]) for o in s["periods"]), ZERO)),
        "baseline_headcount_end": last_b["headcount"], "scenario_headcount_end": last_s["headcount"],
        "baseline_fte_end": str(last_b["fte"]), "scenario_fte_end": str(last_s["fte"]),
        "budget_total": None if budget is None else str(money(sum(budget, ZERO))),
        "budget_variance": None if budget is None else str(s_recur - sum((money(x) for x in budget), ZERO)),
    }
    return {"scenario_ref": sc.scenario_ref, "version": sc.version, "currency": sc.currency_code,
            "baseline_as_at": as_at.isoformat(), "periods": periods, "summary": summary,
            "by_business_unit": [{"business_unit": bu, "baseline_annual": str(money(b["by_bu"][bu] * 12)),
                                  "scenario_annual": str(money(s["by_bu"][bu] * 12))} for bu in bus],
            "warnings": sorted(set(warnings))[:MAX_WARNINGS], "warning_count": len(set(warnings)), "notes": NOTES,
            "fx_notes": sorted(base.conv.notes | scen.conv.notes)}


def check_change(session: Session, sc: Scenario, ch: ScenarioChange, as_at: date) -> None:
    """Validate a proposed change against the current baseline before it is saved (raises ScenarioError)."""
    eng = Engine(session, sc, as_at)
    eng.load_baseline()
    eng.apply_change(ch)


def _fork(self: Engine) -> Engine:
    """A copy of a loaded baseline for applying changes: shares the cost cache and lookups, copies the items."""
    other = copy.copy(self)
    other.items = copy.deepcopy(self.items)
    other.warnings = []
    return other


Engine.fork = _fork  # type: ignore[attr-defined]
