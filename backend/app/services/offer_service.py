import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    ApprovalDecision, ApprovalRequest, ApprovalStep, BusinessUnit, Country, LegalEntity, OfferRequest, OfferVersion,
    Position, PositionBaseline,
)
from app.schemas.offer import OfferCreate, OfferTerms
from app.services.cost_calculation_service import _rule_line, find_rule
from app.services.effective_dating_service import get_as_at, history
from app.services.employee_service import DomainError, NotFound, _employee_pk, _Lookup
from app.services.fx_conversion_service import FxError, convert, money

ZERO = Decimal(0)
TERM_FIELDS = ("proposed_salary", "final_salary", "currency_code", "bonus_target", "commission", "benefits_cost", "allowances",
               "sign_on_bonus", "equity_value", "contract_type", "start_date", "justification")


def get_offer(session: Session, offer_ref: str, lock: bool = False) -> OfferRequest:
    stmt = select(OfferRequest).where(OfferRequest.offer_ref == offer_ref)
    o = session.scalars(stmt.with_for_update() if lock else stmt).first()  # lock: serialises revise vs issue
    if o is None:
        raise NotFound(offer_ref)
    return o


def _baseline_for(session: Session, pos: Position, on: date) -> PositionBaseline:
    base = get_as_at(session, PositionBaseline, "position_pk", pos.id, on)
    if base is None:
        rows = history(session, PositionBaseline, "position_pk", pos.id)
        base = rows[-1] if rows else None
    if base is None:
        raise DomainError("Position has no baseline")
    return base


def _vacancy_range(session: Session, offer: OfferRequest | None):
    """The proposed range of the vacancy this offer was raised under (informational), if any."""
    if offer is None:
        return None
    from app.models import Candidate, Vacancy

    v = session.scalars(select(Vacancy).join(Candidate, Candidate.vacancy_pk == Vacancy.id)
                        .where(Candidate.offer_pk == offer.id)).first()
    if v is None or v.proposed_salary_min is None:
        return None
    return v.proposed_salary_min, v.proposed_salary_max


def compute(session: Session, pos: Position, t: OfferTerms, offer: OfferRequest | None = None) -> dict[str, Any]:
    """Fully loaded annual cost, variance and routing flags. Same rules as the employee cost engine."""
    base = _baseline_for(session, pos, t.start_date)
    if t.currency_code != base.currency_code:
        raise DomainError(f"Offer currency must match the position currency ({base.currency_code})")
    lk = _Lookup(session)
    country, entity = lk.code(Country, base.country_id), lk.code(LegalEntity, base.legal_entity_id)
    fte, warnings = base.approved_fte, []
    salary = t.final_salary if t.final_salary is not None else t.proposed_salary
    base_actual = money(salary * fte)
    lines: dict[str, Decimal] = {"base_salary": base_actual}
    for comp in ("employer_social_security", "employer_pension", "other_employment_costs"):
        rule = find_rule(session, country, entity, comp, t.start_date)
        if rule is None:
            if comp != "other_employment_costs":
                warnings.append(f"no {comp} rule for {country}/{entity}; cost understated")
            continue
        lines[comp] = _rule_line(session, rule, base_actual, fte, t.currency_code, t.start_date, "offer_cost")[1]
        if rule.validated_by is None:
            warnings.append(f"{comp} rule is not Finance-validated")
    lines["target_bonus"] = money(t.bonus_target * fte)
    lines["commission"] = money(t.commission * fte)
    lines["benefits_total"] = money(t.benefits_cost * fte)
    lines["other_allowances"] = money(t.allowances * fte)
    annual = sum(lines.values(), ZERO)
    one_off = money(t.sign_on_bonus + t.equity_value)
    usd = None
    try:
        usd = str(convert(session, annual, t.currency_code, "USD", t.start_date, "offer_cost")["amount"])
    except FxError as exc:
        warnings.append(f"USD cost unavailable: {exc}")
    approved = base.approved_cost
    vr = _vacancy_range(session, offer)
    return {
        "lines": {k: str(v) for k, v in lines.items()}, "annual_fully_loaded_cost": str(annual),
        "one_off_cost": str(one_off), "first_year_cost": str(annual + one_off), "annual_cost_usd": usd,
        "position_approved_cost": str(approved) if approved is not None else None,
        "variance_vs_approved": str(annual - approved) if approved is not None else None,
        "salary_range": [str(base.salary_min) if base.salary_min is not None else None,
                         str(base.salary_max) if base.salary_max is not None else None],
        "salary_above_range": base.salary_max is not None and salary > base.salary_max,
        "vacancy_salary_range": [str(money(vr[0])), str(money(vr[1]))] if vr else None,
        "salary_above_vacancy_range": bool(vr and salary > vr[1]),  # informational: never routes or blocks
        "salary_below_range": base.salary_min is not None and salary < base.salary_min,
        "over_total_cost": approved is not None and annual > approved,
        "non_standard_pay": (t.sign_on_bonus > 0 or t.commission > 0 or t.equity_value > 0),
        "effective_salary": str(salary), "fte": str(fte), "warnings": warnings,
    }


def _store_terms(session: Session, offer: OfferRequest, t: OfferTerms, version: int, actor: uuid.UUID,
                 pos: Position) -> OfferVersion:
    v = OfferVersion(offer_pk=offer.id, version=version, created_by=actor, computed=compute(session, pos, t, offer),
                     **{f: getattr(t, f) for f in TERM_FIELDS})
    session.add(v)
    session.flush()
    return v


def create_offer(session: Session, d: OfferCreate, actor: uuid.UUID) -> OfferRequest:
    pos = session.scalars(select(Position).where(Position.position_id == d.position_id)).first()
    if pos is None:
        raise DomainError(f"Unknown position: {d.position_id}")
    if pos.status != "approved":
        raise DomainError(f"Position is '{pos.status}': offers can only be made against an approved position")
    compute(session, pos, d)  # validate (currency, baseline) before anything is written
    n = (session.scalar(select(func.count()).select_from(OfferRequest)) or 0) + 1
    offer = OfferRequest(offer_ref=f"OFR-{n:05d}", position_pk=pos.id, candidate_ref=d.candidate_ref,
                         candidate_name=d.candidate_name, created_by=actor,
                         hiring_manager_pk=_employee_pk(session, d.hiring_manager_employee_id, "hiring manager"),
                         slt_owner_pk=_employee_pk(session, d.slt_owner_employee_id, "SLT owner"))
    session.add(offer)
    session.flush()
    _store_terms(session, offer, d, 1, actor, pos)
    return offer


def current_version(session: Session, offer: OfferRequest, version: int | None = None) -> OfferVersion:
    return session.scalars(select(OfferVersion).where(
        OfferVersion.offer_pk == offer.id, OfferVersion.version == (version or offer.current_version))).one()


def refresh_computed(session: Session, offer: OfferRequest, v: OfferVersion) -> dict[str, Any]:
    """Re-derive cost and range flags against the position baseline as it is now (used at submit for routing)."""
    v.computed = compute(session, session.get(Position, offer.position_pk),
                         OfferTerms(**{f: getattr(v, f) for f in TERM_FIELDS}), offer)
    return v.computed


def _same_terms(v: OfferVersion, t: OfferTerms) -> bool:
    return all(getattr(v, f) == getattr(t, f) for f in TERM_FIELDS)


def revise(session: Session, offer: OfferRequest, t: OfferTerms, reason: str, actor, now: datetime | None = None
           ) -> OfferVersion:
    """Any change to terms creates a NEW version and voids prior approval (reapproval)."""
    if offer.status in ("issued", "accepted", "declined", "withdrawn"):
        raise DomainError(f"Cannot change an offer that is {offer.status}; withdraw it and raise a new one")
    cur = current_version(session, offer)
    if _same_terms(cur, t):
        raise DomainError("No change to the offer terms")
    pos = session.get(Position, offer.position_pk)
    if pos.status != "approved":
        raise DomainError("The position is no longer approved")
    if offer.status == "pending_approval":
        _void_pending_request(session, offer, actor, reason)
    new = _store_terms(session, offer, t, cur.version + 1, actor, pos)
    offer.current_version, offer.approved_version, offer.status = new.version, None, "draft"
    return new


def _void_pending_request(session: Session, offer: OfferRequest, actor, reason: str) -> None:
    from app.services.approval_workflow_service import void_pending

    void_pending(session, "offer", offer.offer_ref, actor, f"offer terms changed: {reason}")


def issue(session: Session, offer: OfferRequest, actor: uuid.UUID | None = None) -> None:
    if offer.status != "authorised":
        raise DomainError(f"Offer is '{offer.status}': it cannot be issued before all approvals are complete")
    if offer.approved_version != offer.current_version:
        raise DomainError("The current terms differ from the approved version; reapproval is required")
    if actor is not None and actor == offer.created_by:
        raise DomainError("The person who raised the offer cannot issue it; another authorised user must")
    pos = session.get(Position, offer.position_pk)
    if pos.status != "approved":
        raise DomainError("The position is no longer approved")
    # The position baseline may have changed since authorisation: re-test the exception rules.
    cur = current_version(session, offer)
    now = compute(session, pos, OfferTerms(**{f: getattr(cur, f) for f in TERM_FIELDS}))
    for flag in ("salary_above_range", "over_total_cost"):
        if now[flag] and not cur.computed[flag]:
            raise DomainError(f"Position baseline changed since approval ({flag}); the offer needs re-approval")
    offer.status, offer.issued_at = "issued", datetime.now(UTC)


def version_out(v: OfferVersion) -> dict[str, Any]:
    return {"version": v.version, **{f: (str(getattr(v, f)) if isinstance(getattr(v, f), Decimal) else getattr(v, f))
                                     for f in TERM_FIELDS}, "computed": v.computed, "created_at": v.created_at}


MONEY_FREE = ("version", "contract_type", "start_date", "currency_code", "created_at")


def offer_view(session: Session, offer: OfferRequest, include_money: bool = True) -> dict[str, Any]:
    pos = session.get(Position, offer.position_pk)
    lk = _Lookup(session)
    cur = current_version(session, offer)
    base = _baseline_for(session, pos, cur.start_date)
    return {"offer_ref": offer.offer_ref, "status": offer.status, "position_id": pos.position_id,
            "candidate_ref": offer.candidate_ref, "candidate_name": offer.candidate_name,
            "business_unit": lk.code(BusinessUnit, base.business_unit_id), "job_title": base.job_title,
            "grade": base.grade, "current_version": offer.current_version, "approved_version": offer.approved_version,
            "issued_at": offer.issued_at,
            "terms": version_out(cur) if include_money else {k: v for k, v in version_out(cur).items() if k in MONEY_FREE}}


def versions_out(session: Session, offer: OfferRequest, include_money: bool = True) -> list[dict[str, Any]]:
    return [version_out(v) if include_money else {k: x for k, x in version_out(v).items() if k in MONEY_FREE}
            for v in session.scalars(select(OfferVersion).where(OfferVersion.offer_pk == offer.id)
                                                    .order_by(OfferVersion.version))]
