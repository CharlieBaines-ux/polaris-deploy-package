"""Finance monthly payroll cost file: validation and load (create-only, never overwrites a month)."""
import re
from decimal import Decimal, InvalidOperation
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import record_audit
from app.models import Employee, PayrollCostRecord

ON_TOP = ("employer_social_security", "employer_pension", "bonus", "benefits", "other_allowances",
          "other_employment_costs")
COLUMNS = ["employee_id", "period", "currency_code", "base_pay", *ON_TOP, "total_cost", "source"]
MONEY_FIELDS = ("base_pay", *ON_TOP)
MAX_AMOUNT = Decimal("999999999999.99")  # fits Numeric(14, 2)
_PERIOD = re.compile(r"^(\d{4})-(\d{2})(?:-01)?$")


def parse_period(text: str | None) -> date | None:
    """'YYYY-MM' or 'YYYY-MM-01' (the first of a month) -> that date; anything else -> None."""
    m = _PERIOD.match((text or "").strip())
    if not m:
        return None
    try:
        return date(int(m[1]), int(m[2]), 1)
    except ValueError:
        return None


def _amount(raw: str | None, *, required: bool) -> Decimal | None:
    raw = (raw or "").strip()
    if not raw:
        return None if required else Decimal("0")
    if "," in raw:  # commas only as thousands separators; "4166,67" (decimal comma) must not become 416667
        if not re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", raw):
            raise ValueError("must use a dot for decimals (commas only as thousands separators)")
        raw = raw.replace(",", "")
    try:
        d = Decimal(raw)
    except InvalidOperation:
        raise ValueError("must be a number") from None
    if not d.is_finite() or d < 0:
        raise ValueError("must be zero or more")
    if d > MAX_AMOUNT or -d.as_tuple().exponent > 2:
        raise ValueError("must have at most 2 decimal places and fit the allowed size")
    return d


def parse_row(r: dict[str, Any]) -> tuple[dict[str, Any], list[tuple[str, str]]]:
    """Returns (normalised values, [(field, message)])."""
    errs: list[tuple[str, str]] = []
    out: dict[str, Any] = {}
    eid = (r.get("employee_id") or "").strip()
    if not eid or len(eid) > 50:
        errs.append(("employee_id", "employee_id is required (max 50 characters)"))
    out["employee_id"] = eid
    period = parse_period(r.get("period"))
    if period is None:
        errs.append(("period", "period must be a month: YYYY-MM or the first day of a month (YYYY-MM-01)"))
    out["period"] = period
    ccy = (r.get("currency_code") or "").strip()
    if not re.fullmatch(r"[A-Z]{3}", ccy):
        errs.append(("currency_code", "currency_code must be a 3-letter upper-case code"))
    out["currency_code"] = ccy
    for f in MONEY_FIELDS:
        try:
            v = _amount(r.get(f), required=f == "base_pay")
            if v is None:
                errs.append((f, f"{f} is required"))
            out[f] = v
        except ValueError as exc:
            errs.append((f, f"{f} {exc}"))
    total = sum((out[f] for f in MONEY_FIELDS if isinstance(out.get(f), Decimal)), Decimal(0))
    out["computed_total"] = total
    try:
        given = _amount(r.get("total_cost"), required=True)
        if given is not None and not any(f == "base_pay" or f in ON_TOP for f, _ in errs) and given != total:
            errs.append(("total_cost", f"total_cost {given} does not equal base_pay plus on-top costs ({total})"))
    except ValueError as exc:
        errs.append(("total_cost", f"total_cost {exc}"))
    src = (r.get("source") or "").strip()
    out["source"] = src[:100] or "finance-file"
    return out, errs


def validate(session: Session, rows: list[dict]) -> list[dict]:
    errors: list[dict] = []
    parsed: list[tuple[int, dict]] = []
    for i, r in enumerate(rows, start=2):  # row 1 is the header
        vals, errs = parse_row(r)
        errors += [{"row": i, "field": f, "message": m} for f, m in errs]
        if not errs:
            parsed.append((i, vals))
    seen: set[tuple[str, date]] = set()
    for i, v in parsed:
        key = (v["employee_id"], v["period"])
        if key in seen:
            errors.append({"row": i, "field": "employee_id",
                           "message": f"Duplicate {v['employee_id']} for {v['period']:%Y-%m} in file"})
        seen.add(key)
    if seen:
        periods = {k[1] for k in seen}
        existing = set(session.execute(select(PayrollCostRecord.employee_id, PayrollCostRecord.period)
                                       .where(PayrollCostRecord.period.in_(periods))).all())
        for i, v in parsed:
            if (v["employee_id"], v["period"]) in existing:
                errors.append({"row": i, "field": "employee_id",
                               "message": f"{v['employee_id']} already has a cost record for {v['period']:%Y-%m}; "
                                          "months are never overwritten"})
    return errors


def warnings(session: Session, rows: list[dict]) -> list[dict]:
    """Irregularities that do not block the load; the full cross-check is the reconciliation report."""
    out: list[dict] = []
    ids = {r["employee_id"].strip() for r in rows if r.get("employee_id")}
    known = set(session.scalars(select(Employee.employee_id).where(Employee.employee_id.in_(ids)))) if ids else set()
    for i, r in enumerate(rows, start=2):
        eid = (r.get("employee_id") or "").strip()
        if eid and eid not in known:
            out.append({"row": i, "field": "employee_id",
                        "message": f"{eid} is not in the HR register; it will be loaded and flagged in reconciliation"})
    return out


def apply(session: Session, rows: list[dict], actor: dict) -> int:
    periods: set[str] = set()
    for r in rows:
        v, errs = parse_row(r)
        periods.add(v["period"].isoformat() if v["period"] else "")
        if errs:  # validated at preview and again at commit
            raise ValueError(f"Invalid payroll row for {v['employee_id']}: {errs[0][1]}")
        session.add(PayrollCostRecord(
            employee_id=v["employee_id"], period=v["period"], currency_code=v["currency_code"],
            **{f: v[f] for f in MONEY_FIELDS}, total_cost=v["computed_total"], source=v["source"],
            uploaded_by=actor["actor_id"]))
    # Amounts are pay data: the audit trail records counts and periods only.
    record_audit(session, **actor, action="payroll_import", object_type="payroll_cost", object_id="batch",
                 after={"rows": len(rows), "periods": sorted(periods)},
                 source="import")
    return len(rows)
