import uuid
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.scope import as_scope
from app.models import (
    BusinessUnit, Contractor, CostCentre, Country, Department, Division, Employee, ExternalAllocation,
    ExternalEngagement, ExternalEngagementTerms, ExternalInvoice, ExternalProvider, LegalEntity, WorkLocation,
)
from app.models.external import INDIVIDUAL_TYPES
from app.schemas.external import (
    AllocationSet, ContractorInput, EngagementCreate, InvoiceInput, ProviderInput, TermsInput,
)
from app.services.effective_dating_service import as_at_clause, get_as_at, history
from app.services.effective_dating_service import add_version
from app.services.employee_service import DomainError, NotFound, _by_code, _eid, _employee_pk, _Lookup
from app.services.fx_conversion_service import FxError, convert, money

ZERO = Decimal(0)


def _get(session: Session, model, col, value, label):
    row = session.scalars(select(model).where(col == value)).first()
    if row is None:
        raise NotFound(label)
    return row


def get_engagement(session: Session, engagement_id: str) -> ExternalEngagement:
    return _get(session, ExternalEngagement, ExternalEngagement.engagement_id, engagement_id, engagement_id)


# ---------------- providers / contractors ----------------
def _provider_values(session: Session, d: ProviderInput) -> dict[str, Any]:
    vals = d.model_dump(exclude={"provider_id", "business_owner_employee_id", "slt_owner_employee_id",
                                 "legal_entity", "country"})
    vals["business_owner_pk"] = _employee_pk(session, d.business_owner_employee_id, "business owner")
    vals["slt_owner_pk"] = _employee_pk(session, d.slt_owner_employee_id, "SLT owner")
    vals["legal_entity_id"] = _by_code(session, LegalEntity, d.legal_entity, "legal entity").id if d.legal_entity else None
    vals["country_id"] = _by_code(session, Country, d.country, "country").id if d.country else None
    return vals


def create_provider(session: Session, d: ProviderInput) -> ExternalProvider:
    if session.scalar(select(ExternalProvider.id).where(ExternalProvider.provider_id == d.provider_id)):
        raise DomainError(f"Provider ID already exists: {d.provider_id}")
    p = ExternalProvider(provider_id=d.provider_id, **_provider_values(session, d))
    session.add(p)
    session.flush()
    return p


def provider_view(session: Session, p: ExternalProvider, include_money: bool) -> dict[str, Any]:
    lk = _Lookup(session)
    out = {"provider_id": p.provider_id, "name": p.name, "category": p.category,
           "business_owner": _eid(session, p.business_owner_pk), "slt_owner": _eid(session, p.slt_owner_pk),
           "legal_entity": lk.code(LegalEntity, p.legal_entity_id), "country": lk.code(Country, p.country_id),
           "currency_code": p.currency_code, "payment_terms": p.payment_terms, "contract_start": p.contract_start,
           "contract_end": p.contract_end, "renewal_date": p.renewal_date, "notice_period_days": p.notice_period_days,
           "msa_reference": p.msa_reference, "sow_reference": p.sow_reference, "risk_rating": p.risk_rating,
           "performance_score": p.performance_score, "is_active": p.is_active}
    if include_money:
        out |= {"annual_contract_value": _s(p.annual_contract_value), "total_commitment": _s(p.total_commitment)}
    return out


def create_contractor(session: Session, d: ContractorInput) -> Contractor:
    if session.scalar(select(Contractor.id).where(Contractor.contractor_id == d.contractor_id)):
        raise DomainError(f"Contractor ID already exists: {d.contractor_id}")
    prov = _get(session, ExternalProvider, ExternalProvider.provider_id, d.provider_id, "provider") if d.provider_id else None
    c = Contractor(contractor_id=d.contractor_id, name=d.name, worker_type=d.worker_type,
                   provider_pk=prov.id if prov else None)
    session.add(c)
    session.flush()
    return c


def _s(v) -> str | None:
    return str(v) if v is not None else None


# ---------------- engagements ----------------
def _terms_values(t: TermsInput) -> dict[str, Any]:
    tcv = t.total_contract_value if t.total_contract_value is not None else money(t.rate * (t.expected_units or ZERO))
    return {"rate_type": t.rate_type, "rate": t.rate, "currency_code": t.currency_code,
            "expected_units": t.expected_units, "total_contract_value": tcv, "end_date": t.end_date,
            "renewal_date": t.renewal_date, "po_reference": t.po_reference, "contract_reference": t.contract_reference}


def create_engagement(session: Session, d: EngagementCreate, actor_id: uuid.UUID) -> ExternalEngagement:
    if session.scalar(select(ExternalEngagement.id).where(ExternalEngagement.engagement_id == d.engagement_id)):
        raise DomainError(f"Engagement ID already exists: {d.engagement_id}")
    contractor = _get(session, Contractor, Contractor.contractor_id, d.contractor_id, "contractor") if d.contractor_id else None
    provider = _get(session, ExternalProvider, ExternalProvider.provider_id, d.provider_id, "provider") if d.provider_id else None
    entity = _by_code(session, LegalEntity, d.legal_entity, "legal entity")
    country = _by_code(session, Country, d.country, "country")
    if entity.country_id != country.id:
        raise DomainError("Legal entity is not in that country")
    eng = ExternalEngagement(
        engagement_id=d.engagement_id, engagement_type=d.engagement_type,
        contractor_pk=contractor.id if contractor else None, provider_pk=provider.id if provider else None,
        hiring_manager_pk=_employee_pk(session, d.hiring_manager_employee_id, "hiring manager"),
        slt_owner_pk=_employee_pk(session, d.slt_owner_employee_id, "SLT owner"),
        legal_entity_id=entity.id, country_id=country.id,
        work_location_id=_by_code(session, WorkLocation, d.work_location, "work location").id if d.work_location else None,
        start_date=d.start_date, notice_period_days=d.notice_period_days, created_by=actor_id,
        classification_scheme=d.classification_scheme, classification_outcome=d.classification_outcome,
        classification_assessed_on=d.classification_assessed_on)
    session.add(eng)
    session.flush()
    session.add(ExternalEngagementTerms(engagement_pk=eng.id, effective_from=d.start_date, **_terms_values(d.terms)))
    session.flush()
    return eng


def terms_at(session: Session, eng: ExternalEngagement, as_at: date) -> ExternalEngagementTerms | None:
    t = get_as_at(session, ExternalEngagementTerms, "engagement_pk", eng.id, as_at)
    if t is None:  # before start / after the last version: fall back to latest so views never lose terms
        rows = history(session, ExternalEngagementTerms, "engagement_pk", eng.id)
        t = rows[-1] if rows else None
    return t


def latest_terms(session: Session, eng: ExternalEngagement) -> ExternalEngagementTerms:
    """Newest version INCLUDING future-dated ones: commitment checks must see what is already booked."""
    return history(session, ExternalEngagementTerms, "engagement_pk", eng.id)[-1]


def needs_reapproval(session: Session, eng: ExternalEngagement) -> bool:
    """True when booked commitment exceeds what was approved. If it can't be proven (no FX), assume yes."""
    if eng.approved_tcv is None or eng.status not in ("approved", "active"):
        return False
    t = latest_terms(session, eng)
    cur = t.total_contract_value
    if t.currency_code != eng.approved_currency:
        try:
            cur = convert(session, cur, t.currency_code, eng.approved_currency, date.today(), "external_cost")["amount"]
        except FxError:
            return True
    return cur > eng.approved_tcv


def change_terms(session: Session, eng: ExternalEngagement, effective_from: date, t: TermsInput, reason: str,
                 actor_id=None):
    if eng.status in ("ended", "terminated"):
        raise DomainError(f"Cannot change terms of a {eng.status} engagement")
    from app.services.approval_workflow_service import void_pending

    if actor_id is not None:  # an approval in flight can't cover terms it never saw
        void_pending(session, "external_engagement", eng.engagement_id, actor_id, f"terms changed: {reason}")
    if t.end_date <= eng.start_date:
        raise DomainError("end_date must be after start_date")
    return add_version(session, ExternalEngagementTerms, "engagement_pk", eng.id, _terms_values(t),
                       effective_from, reason)


def allocations_at(session: Session, eng: ExternalEngagement, as_at: date) -> list[ExternalAllocation]:
    return list(session.scalars(select(ExternalAllocation).where(
        ExternalAllocation.engagement_pk == eng.id, as_at_clause(ExternalAllocation, as_at))))


def set_allocations(session: Session, eng: ExternalEngagement, d: AllocationSet) -> list[ExternalAllocation]:
    if sum((l.percent for l in d.lines), ZERO) != Decimal(100):
        raise DomainError(f"Allocation must total exactly 100% (got {sum((l.percent for l in d.lines), ZERO)}%)")
    keys = [(l.business_unit, l.division, l.department, l.legal_entity, l.country, l.cost_centre) for l in d.lines]
    if len(set(keys)) != len(keys):
        raise DomainError("Duplicate allocation lines; merge them into one line")
    existing = list(session.scalars(select(ExternalAllocation).where(
        ExternalAllocation.engagement_pk == eng.id, ExternalAllocation.effective_to.is_(None))))
    if any(a.effective_from >= d.effective_from for a in existing):
        raise DomainError("effective_from must be after the current allocation's start")
    rows = []
    for l in d.lines:
        bu = _by_code(session, BusinessUnit, l.business_unit, "business unit")
        div = _by_code(session, Division, l.division, "division")
        dep = _by_code(session, Department, l.department, "department")
        if div.business_unit_id != bu.id or dep.division_id != div.id:
            raise DomainError("Division/department do not belong to the stated hierarchy")
        ent = _by_code(session, LegalEntity, l.legal_entity, "legal entity")
        cty = _by_code(session, Country, l.country, "country")
        if ent.country_id != cty.id:
            raise DomainError("Allocation legal entity is not in the stated country")
        rows.append(ExternalAllocation(
            engagement_pk=eng.id, effective_from=d.effective_from, business_unit_id=bu.id, division_id=div.id,
            department_id=dep.id, legal_entity_id=ent.id, country_id=cty.id,
            cost_centre_id=_by_code(session, CostCentre, l.cost_centre, "cost centre").id,
            slt_member_pk=_employee_pk(session, l.slt_member_employee_id, "SLT member"),
            exco_pk=_employee_pk(session, l.exco_employee_id, "ExCo member"), percent=l.percent))
    for a in existing:
        a.effective_to = d.effective_from
    session.add_all(rows)
    session.flush()
    return rows


def commencement_blockers(session: Session, eng: ExternalEngagement, today: date) -> list[str]:
    out = []
    if eng.status != "approved":
        out.append(f"status is '{eng.status}', must be 'approved'")
    t = terms_at(session, eng, today)
    if not (t and t.po_reference):
        out.append("purchase order reference missing")
    if not (t and t.contract_reference):
        out.append("contract reference missing")
    allocs = allocations_at(session, eng, max(today, eng.start_date))
    if sum((a.percent for a in allocs), ZERO) != Decimal(100):
        out.append("allocations must total 100%")
    if eng.engagement_type in INDIVIDUAL_TYPES and eng.classification_outcome in (None, "undetermined"):
        out.append("IR35/local classification assessment outstanding")
    if needs_reapproval(session, eng):
        out.append("commitment exceeds the approved value; re-approval required")
    return out


def activate(session: Session, eng: ExternalEngagement, today: date) -> None:
    blockers = commencement_blockers(session, eng, today)
    if blockers:
        raise DomainError("Cannot commence: " + "; ".join(blockers))
    eng.status = "active"


def end(session: Session, eng: ExternalEngagement, outcome: str) -> None:
    if eng.status not in ("active", "approved"):
        raise DomainError(f"Cannot end an engagement in status '{eng.status}'")
    eng.status = outcome


def add_invoice(session: Session, eng: ExternalEngagement, d: InvoiceInput) -> ExternalInvoice:
    if eng.status not in ("active", "ended", "terminated"):
        raise DomainError("Expenditure can only be recorded once the engagement has commenced")
    if needs_reapproval(session, eng):
        raise DomainError("Spend is frozen: the commitment exceeds the approved value and needs re-approval")
    if session.scalar(select(ExternalInvoice.id).where(ExternalInvoice.engagement_pk == eng.id,
                                                      ExternalInvoice.invoice_ref == d.invoice_ref)):
        raise DomainError(f"Invoice already recorded: {d.invoice_ref}")
    inv = ExternalInvoice(engagement_pk=eng.id, invoice_ref=d.invoice_ref, period=d.period.replace(day=1),
                          amount=d.amount, currency_code=d.currency_code, units=d.units, status=d.status)
    session.add(inv)
    session.flush()
    return inv


# ---------------- views ----------------
def engagement_view(session: Session, eng: ExternalEngagement, as_at: date, include_money: bool,
                    scope=None) -> dict[str, Any]:
    """``scope``: a scoped caller sees only the allocation lines inside their scope (not the other divisions or
    business units the engagement is split across); the total is still reported."""
    lk = _Lookup(session)
    t = terms_at(session, eng, as_at)
    allocs = allocations_at(session, eng, max(as_at, eng.start_date))
    all_allocs = allocs
    if scope is not None:
        sc = as_scope(scope)
        allocs = [a for a in allocs if (a.business_unit_id, a.division_id, a.legal_entity_id) in sc]
    invoices = list(session.scalars(select(ExternalInvoice).where(ExternalInvoice.engagement_pk == eng.id)))
    units = sum((i.units or ZERO for i in invoices), ZERO)
    contractor = session.get(Contractor, eng.contractor_pk) if eng.contractor_pk else None
    provider = session.get(ExternalProvider, eng.provider_pk) if eng.provider_pk else None
    out: dict[str, Any] = {
        "engagement_id": eng.engagement_id, "engagement_type": eng.engagement_type, "status": eng.status,
        "contractor": {"contractor_id": contractor.contractor_id, "name": contractor.name} if contractor else None,
        "provider": {"provider_id": provider.provider_id, "name": provider.name} if provider else None,
        "hiring_manager": _eid(session, eng.hiring_manager_pk), "slt_owner": _eid(session, eng.slt_owner_pk),
        "legal_entity": lk.code(LegalEntity, eng.legal_entity_id), "country": lk.code(Country, eng.country_id),
        "start_date": eng.start_date, "end_date": t.end_date if t else None,
        "renewal_date": t.renewal_date if t else None, "notice_period_days": eng.notice_period_days,
        "po_reference": t.po_reference if t else None, "contract_reference": t.contract_reference if t else None,
        "classification": {"scheme": eng.classification_scheme, "outcome": eng.classification_outcome,
                           "assessed_on": eng.classification_assessed_on},
        "allocations": [{"business_unit": lk.code(BusinessUnit, a.business_unit_id), "division": lk.code(Division, a.division_id),
                         "department": lk.code(Department, a.department_id), "cost_centre": lk.code(CostCentre, a.cost_centre_id),
                         "legal_entity": lk.code(LegalEntity, a.legal_entity_id), "country": lk.code(Country, a.country_id),
                         "percent": str(a.percent)} for a in allocs],
        "allocation_total": str(sum((a.percent for a in all_allocs), ZERO)),
        "allocations_hidden": len(all_allocs) - len(allocs),
        "units_billed": str(units),
        "utilisation": _s(round(units / t.expected_units, 4)) if t and t.expected_units else None,
        "commencement_blockers": commencement_blockers(session, eng, as_at) if eng.status in ("draft", "pending_approval", "approved") else [],
    }
    if include_money and t:
        out |= {"rate_type": t.rate_type, "rate": str(t.rate), "currency_code": t.currency_code,
                "total_contract_value": str(t.total_contract_value), "approved_tcv": _s(eng.approved_tcv),
                "invoices": [{"invoice_ref": i.invoice_ref, "period": i.period, "amount": str(i.amount),
                              "currency_code": i.currency_code, "status": i.status} for i in invoices]}
    return out


def in_scope(session: Session, eng: ExternalEngagement, scope_bu_ids, as_at: date) -> bool:
    scope = as_scope(scope_bu_ids)
    return any((a.business_unit_id, a.division_id, a.legal_entity_id) in scope
               for a in allocations_at(session, eng, max(as_at, eng.start_date)))


def list_engagements(session: Session, as_at: date, *, status: str | None, scoped: bool, scope_bu_ids,
                     include_money: bool) -> list[dict[str, Any]]:
    stmt = select(ExternalEngagement).order_by(ExternalEngagement.engagement_id)
    if status:
        stmt = stmt.where(ExternalEngagement.status == status)
    rows = []
    for e in session.scalars(stmt):
        if scoped and not in_scope(session, e, scope_bu_ids, as_at):
            continue
        rows.append(engagement_view(session, e, as_at, include_money, as_scope(scope_bu_ids) if scoped else None))
    return rows


_GROUPS = {"business_unit": (BusinessUnit, "business_unit_id"), "division": (Division, "division_id"),
           "department": (Department, "department_id"), "country": (Country, "country_id"),
           "legal_entity": (LegalEntity, "legal_entity_id"), "cost_centre": (CostCentre, "cost_centre_id")}


def summary(session: Session, as_at: date, group_by: str, currency: str, report_type: str,
            statuses: tuple[str, ...] = ("approved", "active", "ended", "terminated")) -> dict[str, Any]:
    """Commitment (contract value) and spend (invoices to date), converted and split by allocation."""
    lk = _Lookup(session)
    buckets: dict[str, dict[str, Decimal]] = defaultdict(lambda: {"commitment": ZERO, "spend": ZERO, "engagements": ZERO})
    for e in session.scalars(select(ExternalEngagement).where(
            ExternalEngagement.status.in_(statuses))):
        t = terms_at(session, e, as_at)
        commit = convert(session, t.total_contract_value, t.currency_code, currency, as_at, report_type)["amount"]
        spend = ZERO
        for i in session.scalars(select(ExternalInvoice).where(ExternalInvoice.engagement_pk == e.id,
                                                              ExternalInvoice.period <= as_at)):
            spend += convert(session, i.amount, i.currency_code, currency, i.period, report_type)["amount"]
        if group_by == "engagement_type":
            splits = [(e.engagement_type, Decimal(100))]
        elif group_by == "provider":
            prov_pk = e.provider_pk or (session.get(Contractor, e.contractor_pk).provider_pk if e.contractor_pk else None)
            prov = session.get(ExternalProvider, prov_pk) if prov_pk else None
            splits = [(prov.provider_id if prov else "(no provider)", Decimal(100))]
        else:
            model, col = _GROUPS[group_by]
            allocs = allocations_at(session, e, max(as_at, e.start_date))
            splits = [(lk.code(model, getattr(a, col)), a.percent) for a in allocs] or [("(unallocated)", Decimal(100))]
        merged: dict[str, Decimal] = defaultdict(lambda: ZERO)
        for name, pct in splits:
            merged[name] += pct
        for name, pct in merged.items():
            b = buckets[name]
            b["commitment"] += commit * pct / 100
            b["spend"] += spend * pct / 100
            b["engagements"] += 1
    rows = [{"group": k, "commitment": str(money(v["commitment"])), "spend": str(money(v["spend"])),
             "remaining": str(money(v["commitment"] - v["spend"])), "engagements": int(v["engagements"])}
            for k, v in sorted(buckets.items())]
    return {"as_at": as_at.isoformat(), "reporting_currency": currency, "group_by": group_by, "groups": rows,
            "total_commitment": str(sum((Decimal(r["commitment"]) for r in rows), ZERO)),
            "total_spend": str(sum((Decimal(r["spend"]) for r in rows), ZERO))}


def alerts(session: Session, as_at: date, scoped: bool, scope_bu_ids) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def add(kind, severity, ref, msg, when=None):
        out.append({"type": kind, "severity": severity, "reference": ref, "message": msg, "date": when})

    def expiry(kind, ref, label, when):
        if when is None:
            return
        days = (when - as_at).days
        if days < 0:
            add(kind + "_overdue", "high", ref, f"{label} passed {-days} days ago", when)
        elif days <= 90:
            add(kind, "high" if days <= 30 else "medium" if days <= 60 else "low", ref,
                f"{label} in {days} days", when)

    for e in session.scalars(select(ExternalEngagement).where(ExternalEngagement.status.in_(("approved", "active")))):
        if scoped and not in_scope(session, e, scope_bu_ids, as_at):
            continue
        t = terms_at(session, e, as_at)
        ref = e.engagement_id
        if e.status == "active":
            expiry("engagement_expiry", ref, "Engagement ends", t.end_date)
            expiry("engagement_renewal", ref, "Renewal decision due", t.renewal_date)
            if e.hiring_manager_pk is None or e.slt_owner_pk is None:
                add("missing_owner", "medium", ref, "Engagement has no hiring manager or SLT owner")
            if e.engagement_type in INDIVIDUAL_TYPES and e.classification_outcome in (None, "undetermined"):
                add("classification_outstanding", "high", ref, "Classification assessment outstanding on an active engagement")
            allocs = allocations_at(session, e, as_at)
            if sum((a.percent for a in allocs), ZERO) != Decimal(100):
                add("allocation_incomplete", "high", ref, "Allocations do not total 100%")
            _spend_alert(session, e, t, as_at, add)
        if needs_reapproval(session, e):
            add("reapproval_required", "high", ref, "Commitment exceeds the approved value")
        if e.approved_by is None and e.status in ("approved", "active"):
            add("no_current_approval", "high", ref, "Engagement has no current approval")
    if not scoped:
        for p in session.scalars(select(ExternalProvider).where(ExternalProvider.is_active.is_(True))):
            expiry("provider_contract_expiry", p.provider_id, "Provider contract ends", p.contract_end)
            expiry("provider_renewal", p.provider_id, "Provider renewal due", p.renewal_date)
            if p.business_owner_pk is None:
                add("missing_owner", "medium", p.provider_id, "Provider has no business owner")
            if p.risk_rating == "high":
                add("supplier_risk", "high", p.provider_id, "Provider is rated high risk")
    return sorted(out, key=lambda a: ({"high": 0, "medium": 1, "low": 2}[a["severity"]], a["reference"]))


def _spend_alert(session, e, t, as_at, add):
    spend = ZERO
    for i in session.scalars(select(ExternalInvoice).where(ExternalInvoice.engagement_pk == e.id)):
        try:
            spend += convert(session, i.amount, i.currency_code, t.currency_code, i.period, "external_cost")["amount"]
        except FxError:
            add("spend_unverifiable", "medium", e.engagement_id, "Spend vs commitment cannot be checked (no FX rate/policy)")
            return
    ratio = spend / t.total_contract_value
    if ratio > 1:
        add("spend_over_commitment", "high", e.engagement_id, f"Spend is {ratio:.0%} of the contract value")
    elif ratio >= Decimal("0.9"):
        add("spend_near_commitment", "medium", e.engagement_id, f"Spend is {ratio:.0%} of the contract value")
