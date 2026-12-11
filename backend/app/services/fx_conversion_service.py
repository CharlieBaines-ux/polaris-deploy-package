from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.cost import FxPolicy, FxRate
from app.services.employee_service import DomainError

TWO_DP = Decimal("0.01")
HUB = "USD"


def money(x: Decimal) -> Decimal:
    return x.quantize(TWO_DP, rounding=ROUND_HALF_UP)


class FxError(DomainError):
    pass


@dataclass(frozen=True)
class Rate:
    rate: Decimal
    rate_date: date
    rate_type: str
    path: str  # how it was derived, e.g. "GBP/USD", "1/(USD/GBP)", "GBP/USD x USD/EUR"

    def describe(self) -> dict:
        return {"rate": format(self.rate.normalize(), "f"), "rate_date": self.rate_date.isoformat(),
                "rate_type": self.rate_type, "path": self.path}

    def note(self, frm: str, to: str) -> str:
        return fx_note(self.describe(), frm, to)


def fx_note(d: dict, frm: str, to: str) -> str:
    """One readable line for reports, e.g. 'GBP→USD 1.27 (monthly_average of 2026-11-01, GBP/USD)'."""
    return f"{frm}→{to} {d['rate']} ({d['rate_type']} of {d['rate_date']}, {d['path']})"


def resolve_policy(session: Session, report_type: str) -> FxPolicy:
    pol = session.scalars(select(FxPolicy).where(FxPolicy.report_type == report_type)).first()
    if pol is None:
        raise FxError(f"No FX policy configured for report type '{report_type}'. "
                      "Finance must set one; a rate type is never assumed.")
    return pol


def _pair(session: Session, base: str, quote: str, rate_type: str, as_at: date):
    """Latest stored rate on or before as_at, direct else inverse. Returns (rate, date, path) or None."""
    def latest(b, q):
        return session.scalars(select(FxRate).where(
            FxRate.base_currency == b, FxRate.quote_currency == q, FxRate.rate_type == rate_type,
            FxRate.rate_date <= as_at).order_by(FxRate.rate_date.desc())).first()

    row, inv = latest(base, quote), latest(quote, base)
    if row and (not inv or row.rate_date >= inv.rate_date):  # fresher wins; direct on a tie
        return row.rate, row.rate_date, f"{base}/{quote}"
    if inv:
        return Decimal(1) / inv.rate, inv.rate_date, f"1/({quote}/{base})"
    return None


def get_rate(session: Session, frm: str, to: str, as_at: date, rate_type: str,
             max_age_days: int | None = None) -> Rate:
    if frm == to:
        return Rate(Decimal(1), as_at, rate_type, "identity")
    hit = _pair(session, frm, to, rate_type, as_at)
    if hit:
        rate, rdate, path = hit
    else:  # triangulate through the hub currency
        a, b = _pair(session, frm, HUB, rate_type, as_at), _pair(session, HUB, to, rate_type, as_at)
        if frm == HUB or to == HUB or not a or not b:
            raise FxError(f"No {rate_type} FX rate {frm}->{to} on or before {as_at}")
        rate, rdate, path = a[0] * b[0], min(a[1], b[1]), f"{a[2]} x {b[2]}"
    if max_age_days is not None and (as_at - rdate).days > max_age_days:
        raise FxError(f"FX rate {frm}->{to} is {(as_at - rdate).days} days old "
                      f"(policy maximum {max_age_days})")
    return Rate(rate, rdate, rate_type, path)


class Converter:
    """Per-request converter: the policy and each currency pair's rate are resolved once, amounts still rounded per line."""

    def __init__(self, session: Session, to: str, as_at: date, report_type: str):
        self.s, self.to, self.as_at, self.report = session, to, as_at, report_type
        self._rates: dict[str, Rate] = {}
        self._policy: FxPolicy | None = None
        self.notes: set[str] = set()

    def __call__(self, amount: Decimal, frm: str) -> Decimal:
        if frm == self.to:
            return money(amount)
        if frm not in self._rates:
            self._policy = self._policy or resolve_policy(self.s, self.report)
            self._rates[frm] = get_rate(self.s, frm, self.to, self.as_at, self._policy.rate_type, self._policy.max_age_days)
            self.notes.add(self._rates[frm].note(frm, self.to))
        return money(amount * self._rates[frm].rate)


def convert(session: Session, amount: Decimal, frm: str, to: str, as_at: date, report_type: str) -> dict:
    """Convert and return the amount with the exact rate used so the figure is reproducible."""
    if frm == to:
        return {"amount": money(amount), "currency": to, "fx": None}
    pol = resolve_policy(session, report_type)
    r = get_rate(session, frm, to, as_at, pol.rate_type, pol.max_age_days)
    return {"amount": money(amount * r.rate), "currency": to, "fx": r.describe()}
