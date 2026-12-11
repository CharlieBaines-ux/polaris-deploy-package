"""Monthly workforce cost forecast, 12-24 months (spec 16.2).

Built only from records the system already holds: active employees (carried forward at today's annual cost until
their expected/actual leave date), pending starters (approved offer package), approved vacancies (position approved
cost and the vacancy's target start date), and external commitments still to be spent. Nothing is estimated for
items lacking a basis: they are listed in `warnings`. Amounts are converted at today's rate (constant-rate view).
"""
import re
import uuid
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    BusinessUnit, Candidate, Employee, EmployeeAssignment, EmploymentRecord, ExternalEngagement, ExternalInvoice,
    ForecastPeriod, ForecastVersion, OfferRequest, Position, PositionBaseline, Starter, Vacancy,
)
from app.services import cost_calculation_service as calc
from app.services import external_service as ext
from app.services import offer_service as offers
from app.services import recruitment_service as rec
from app.services.effective_dating_service import get_as_at
from app.services.employee_service import DomainError, NotFound, _Lookup
from app.services.finance_service import _add_months
from app.services.fx_conversion_service import convert, fx_note, money

ZERO = Decimal(0)
REPORT = "forecast"
MIN_MONTHS, MAX_MONTHS = 12, 24
ASSUMPTIONS = {"salary_increase_pct", "salary_increase_from"}


def _periods(start: str, n: int) -> list[date]:
    y, m = map(int, start.split("-"))
    return [_add_months(date(y, m, 1), i) for i in range(n)]


def _label(d: date) -> str:
    return f"{d.year}-{d.month:02d}"


def _parse_assumptions(a: dict[str, Any]) -> tuple[Decimal, str | None]:
    if set(a) - ASSUMPTIONS:
        raise DomainError(f"Unknown assumption(s): {', '.join(sorted(set(a) - ASSUMPTIONS))}")
    try:
        pct = Decimal(str(a.get("salary_increase_pct", 0)))
    except ArithmeticError:
        raise DomainError("salary_increase_pct must be a number") from None
    if not pct.is_finite():
        raise DomainError("salary_increase_pct must be a number")
    frm = a.get("salary_increase_from")
    if frm is not None and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", str(frm)):
        raise DomainError("salary_increase_from must be YYYY-MM")
    if pct != 0 and not frm:
        raise DomainError("salary_increase_from (YYYY-MM) is required with salary_increase_pct")
    if pct <= Decimal(-100):
        raise DomainError("salary_increase_pct must be above -100")
    return pct, frm


class _Run:
    def __init__(self, session: Session, months: list[date], currency: str, today: date, pct: Decimal, frm: str | None):
        self.s, self.months, self.ccy, self.today = session, months, currency, today
        self.ctx = calc.CalcContext(session)
        self.rows: dict[tuple[str, uuid.UUID, str, str], Decimal] = defaultdict(lambda: ZERO)
        self.headcount = [0] * len(months)
        self.planned = [0] * len(months)
        self.warnings: list[str] = []
        self.notes: set[str] = set()
        self.pct, self.frm = pct, frm

    def conv(self, amount: Decimal, frm: str, report: str = REPORT) -> Decimal:
        c = convert(self.s, amount, frm, self.ccy, self.today, report)
        if c["fx"]:
            self.notes.add(fx_note(c["fx"], frm, self.ccy))
        return c["amount"]

    def last(self, i: int) -> date:
        return _add_months(self.months[i], 1) - timedelta(days=1)

    def share(self, i: int, start: date | None, end: date | None) -> Decimal:
        """Fraction of month i the person is on payroll, by calendar days (start/leave months are partial)."""
        first, last = self.months[i], self.last(i)
        lo, hi = max(first, start or first), min(last, end or last)
        if hi < lo:
            return ZERO
        return Decimal((hi - lo).days + 1) / Decimal((last - first).days + 1)

    def add(self, i: int, bu: uuid.UUID, category: str, source: str, amount: Decimal) -> None:
        if source in ("active", "starter", "vacancy") and self.frm and _label(self.months[i]) >= self.frm:
            amount = amount * (1 + self.pct / 100)
        self.rows[(_label(self.months[i]), bu, category, source)] += amount


def _employees(run: _Run) -> None:
    s = run.s
    first, end = run.months[0], run.last(len(run.months) - 1)
    recs = s.execute(select(EmploymentRecord, Employee).join(Employee, Employee.id == EmploymentRecord.employee_pk))
    for er, emp in recs:
        leave = er.actual_last_working_date or er.expected_leave_date
        if er.start_date > end or (leave is not None and leave < first):
            continue
        ref = max(er.start_date, run.today)
        try:
            if leave is not None and leave < ref:
                continue
            c = calc.calculate(s, emp, ref, None, "staff_cost", run.ctx)
            asg = get_as_at(s, EmployeeAssignment, "employee_pk", emp.id, ref)
            if asg is None:
                raise DomainError("no assignment")
        except DomainError:
            run.warnings.append(f"{emp.employee_id}: no cost basis on {ref}; not forecast")
            continue
        monthly = run.conv(c["total_actual_cost"], c["payroll_currency"]) / 12
        for i, m in enumerate(run.months):
            share = run.share(i, er.start_date, leave)
            if share > 0:
                run.headcount[i] += 1
                run.add(i, asg.business_unit_id, "employee_cost", "active", monthly * share)


def _starters(run: _Run) -> None:
    s = run.s
    for st in s.scalars(select(Starter).where(Starter.status == "pending")):
        offer = s.get(OfferRequest, st.offer_pk)
        v = offers.current_version(s, offer, st.offer_version)
        annual = Decimal(v.computed["annual_fully_loaded_cost"])
        monthly = run.conv(annual, v.currency_code) / 12
        bu = rec.position_bu(s, st.position_pk, st.expected_start_date)
        for i in range(len(run.months)):
            share = run.share(i, st.expected_start_date, None)
            if share > 0:
                run.planned[i] += 1
                run.add(i, bu, "employee_cost", "starter", monthly * share)


def _vacancies(run: _Run) -> None:
    s = run.s
    for v in s.scalars(select(Vacancy).where(Vacancy.status == "open")):
        if s.scalar(select(func.count()).select_from(Starter).join(Candidate, Candidate.id == Starter.candidate_pk)
                    .where(Candidate.vacancy_pk == v.id, Starter.status == "pending")):
            run.warnings.append(f"{v.vacancy_ref}: has a pending starter; costed as the starter only (the starter's FTE is known at commencement, so any further FTE on this vacancy is not costed)")
            continue
        if v.target_start_date is None:
            run.warnings.append(f"{v.vacancy_ref}: no target start date; not costed")
            continue
        pos = s.get(Position, v.position_pk)
        base = get_as_at(s, PositionBaseline, "position_pk", pos.id, max(run.today, v.target_start_date)) or get_as_at(
            s, PositionBaseline, "position_pk", pos.id, run.today)
        if base is None or base.approved_cost is None:
            run.warnings.append(f"{v.vacancy_ref}: position {pos.position_id} has no approved cost; not costed")
            continue
        remaining = rec.remaining_fte(s, v)
        monthly = run.conv(base.approved_cost * remaining / base.approved_fte, base.currency_code) / 12
        for i in range(len(run.months)):
            share = run.share(i, v.target_start_date, None)
            if share > 0:
                run.planned[i] += 1
                run.add(i, base.business_unit_id, "employee_cost", "vacancy", monthly * share)


def _external(run: _Run) -> None:
    s = run.s
    this_month = date(run.today.year, run.today.month, 1)
    for e in s.scalars(select(ExternalEngagement).where(ExternalEngagement.status.in_(("approved", "active")))):
        t = ext.terms_at(s, e, run.today)
        from_m = max(date(e.start_date.year, e.start_date.month, 1), this_month)
        if t is None or t.end_date < from_m:
            continue
        spent = sum((convert(s, i.amount, i.currency_code, t.currency_code, i.period, "external_cost")["amount"]
                     for i in s.scalars(select(ExternalInvoice).where(ExternalInvoice.engagement_pk == e.id))), ZERO)
        left = max(t.total_contract_value - spent, ZERO)
        n = (t.end_date.year - from_m.year) * 12 + t.end_date.month - from_m.month + 1
        monthly = run.conv(left, t.currency_code) / n
        allocs = ext.allocations_at(s, e, max(run.today, e.start_date)) or ext.allocations_at(s, e, e.start_date)
        if not allocs:
            run.warnings.append(f"{e.engagement_id}: no allocations; not forecast")
            continue
        for i, m in enumerate(run.months):
            if from_m <= m <= t.end_date:
                for a in allocs:
                    run.add(i, a.business_unit_id, "external_cost", "external", monthly * a.percent / 100)


def generate(session: Session, start: str, horizon: int, currency: str, assumptions: dict[str, Any], actor: uuid.UUID,
             today: date | None = None) -> ForecastVersion:
    if not MIN_MONTHS <= horizon <= MAX_MONTHS:
        raise DomainError(f"The forecast horizon must be {MIN_MONTHS} to {MAX_MONTHS} months")
    pct, frm = _parse_assumptions(assumptions)
    run = _Run(session, _periods(start, horizon), currency, today or date.today(), pct, frm)
    for step in (_employees, _starters, _vacancies, _external):
        step(run)
    n = (session.scalar(select(func.count()).select_from(ForecastVersion)) or 0) + 1
    fc = ForecastVersion(forecast_ref=f"FC-{n:05d}", start_period=start, horizon_months=horizon, currency_code=currency,
                         assumptions=assumptions, warnings=sorted(run.warnings), headcount=run.headcount,
                         planned_headcount=run.planned, fx_notes=sorted(run.notes), created_by=actor)
    session.add(fc)
    session.flush()
    session.add_all([ForecastPeriod(forecast_pk=fc.id, period=p, business_unit_id=bu, category=c, source=src,
                                    amount=money(a)) for (p, bu, c, src), a in run.rows.items()])
    session.flush()
    return fc


def get_forecast(session: Session, ref: str) -> ForecastVersion:
    fc = session.scalars(select(ForecastVersion).where(ForecastVersion.forecast_ref == ref)).first()
    if fc is None:
        raise NotFound(ref)
    return fc


def view(session: Session, fc: ForecastVersion, detail: bool = True, scope=None) -> dict[str, Any]:
    periods = [_label(d) for d in _periods(fc.start_period, fc.horizon_months)]
    idx = {p: i for i, p in enumerate(periods)}
    cats: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO] * len(periods))
    srcs: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO] * len(periods))
    bus: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO] * len(periods))
    lk = _Lookup(session)
    for r in session.scalars(select(ForecastPeriod).where(ForecastPeriod.forecast_pk == fc.id)):
        if scope is not None and r.business_unit_id not in scope:
            continue
        i = idx[r.period]
        cats[r.category][i] += r.amount
        srcs[r.source][i] += r.amount
        bus[lk.code(BusinessUnit, r.business_unit_id)][i] += r.amount
    # Assumptions and FX notes describe the whole company's run, so a scoped caller does not get them.
    out = {"forecast_ref": fc.forecast_ref, "start_period": fc.start_period, "horizon_months": fc.horizon_months,
           "currency": fc.currency_code, "assumptions": {} if scope is not None else fc.assumptions,
           "created_at": fc.created_at}
    if detail:
        fmt = lambda d: {k: [str(money(x)) for x in v] for k, v in sorted(d.items())}  # noqa: E731
        # Headcount series and warnings are company-wide (they name individual employees), so a scoped user gets none.
        out |= {"periods": periods, "headcount": [] if scope is not None else fc.headcount,
                "planned_headcount": [] if scope is not None else fc.planned_headcount,
                "totals": fmt(cats), "components": fmt(srcs), "by_business_unit": fmt(bus),
                "warnings": [] if scope is not None else fc.warnings,
                "fx_notes": [] if scope is not None else fc.fx_notes}
    return out
