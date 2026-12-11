"""Recruitment: vacancies against approved positions, candidates, accepted offers, starters.

No numbering scheme for Employee IDs is invented: HR assigns the ID explicitly (unique), then commencement
creates the employee, occupies the approved position and loads the approved package.
"""
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    Candidate, CandidateStageEvent, Employee, EmployeeCostComponent, OfferRequest, Position, PositionBaseline,
    RecruitmentCost, Starter, Vacancy, BusinessUnit,
)
from app.schemas.employee import AssignmentInput, CompensationInput, EmployeeCreate
from app.schemas.offer import OfferCreate, OfferTerms
from app.services.fx_conversion_service import money
from app.schemas.recruitment import CandidateCreate, CostCreate, SalaryRange, VacancyCreate
from app.services import employee_service as emp_svc
from app.services import offer_service as offer_svc
from app.services import position_service as pos_svc
from app.services.effective_dating_service import add_version, get_as_at
from app.services.employee_service import DomainError, NotFound, _eid, _employee_pk

ZERO = Decimal(0)
NEXT_STAGE = {"shortlist": ("interview", "rejected", "withdrawn"), "interview": ("preferred", "rejected", "withdrawn"),
              "preferred": ("rejected", "withdrawn")}
OFFER_STAGE = {"draft": "offer_approval", "pending_approval": "offer_approval", "authorised": "offer_authorised",
               "issued": "offer_issued", "accepted": "accepted", "declined": "declined", "withdrawn": "preferred"}
OFFER_COMPONENTS = (("bonus_target", "target_bonus"), ("benefits_cost", "benefits_total"),
                    ("allowances", "other_allowances"))  # commission, sign-on and equity have no cost component


def _ref(session: Session, model, prefix: str) -> str:
    n = (session.scalar(select(func.count()).select_from(model)) or 0) + 1
    return f"{prefix}-{n:05d}"


def _get(session: Session, model, col, ref: str):
    row = session.scalars(select(model).where(col == ref)).first()
    if row is None:
        raise NotFound(ref)
    return row


def get_vacancy(session: Session, ref: str) -> Vacancy:
    return _get(session, Vacancy, Vacancy.vacancy_ref, ref)


def get_candidate(session: Session, ref: str) -> Candidate:
    return _get(session, Candidate, Candidate.candidate_ref, ref)


def get_starter(session: Session, ref: str) -> Starter:
    return _get(session, Starter, Starter.starter_ref, ref)


def _baseline_on(session: Session, pos_pk: uuid.UUID, on: date | None):
    base = get_as_at(session, PositionBaseline, "position_pk", pos_pk, on or date.today())
    if base is None:  # a baseline that starts later still carries the organisation
        base = session.scalars(select(PositionBaseline).where(PositionBaseline.position_pk == pos_pk)
                               .order_by(PositionBaseline.effective_from)).first()
    return base


def position_bu(session: Session, pos_pk: uuid.UUID, on: date | None = None):
    base = _baseline_on(session, pos_pk, on)
    return base.business_unit_id if base else None


def position_unit(session: Session, pos_pk: uuid.UUID, on: date | None = None):
    """(business unit, division, legal entity) ids of the position, the triple a ``Scope`` is checked against."""
    base = _baseline_on(session, pos_pk, on)
    return (base.business_unit_id, base.division_id, base.legal_entity_id) if base else None


def _bu_code(session: Session, pos_pk: uuid.UUID) -> str | None:
    bu_id = position_bu(session, pos_pk)
    bu = session.get(BusinessUnit, bu_id) if bu_id else None
    return bu.code if bu else None


# ---------------- vacancies ----------------
def remaining_fte(session: Session, v: Vacancy) -> Decimal:
    """Requested FTE less what has actually started against this vacancy."""
    started = session.scalars(select(Starter.fte).join(Candidate, Candidate.id == Starter.candidate_pk).where(
        Candidate.vacancy_pk == v.id, Starter.status == "active"))
    return v.fte - sum((f or ZERO for f in started), ZERO)


def open_vacancies_fte(session: Session, pos_pk: uuid.UUID) -> Decimal:
    return sum((remaining_fte(session, v) for v in session.scalars(
        select(Vacancy).where(Vacancy.position_pk == pos_pk, Vacancy.status == "open"))), ZERO)


def _auto_vacancy(session: Session, pos_pk: uuid.UUID) -> Vacancy | None:
    """The system-opened vacancy on a position, while nobody has worked on it yet (no candidates)."""
    v = session.scalars(select(Vacancy).where(Vacancy.position_pk == pos_pk, Vacancy.status == "open",
                                              Vacancy.auto_opened.is_(True))).first()
    if v is None or session.scalar(select(Candidate.id).where(Candidate.vacancy_pk == v.id).limit(1)):
        return None
    return v


def auto_open(session: Session, pos: Position, actor: uuid.UUID, today: date | None = None) -> Vacancy | None:
    """When a new role is approved, open a vacancy for its vacant FTE so it appears in recruitment at once.
    Recruitment still has to be initiated before candidates are added."""
    today = today or date.today()
    base = get_as_at(session, PositionBaseline, "position_pk", pos.id, today)
    if base is None:
        return None
    free = base.approved_fte - pos_svc.occupied_fte(session, pos, today) - open_vacancies_fte(session, pos.id)
    if free <= ZERO:
        return None
    v = Vacancy(vacancy_ref=_ref(session, Vacancy, "VAC"), position_pk=pos.id, fte=free, opened_on=today,
                created_by=actor, auto_opened=True)
    session.add(v)
    session.flush()
    return v


def trim_auto(session: Session, pos: Position, on: date) -> None:
    """Keep a system-opened, untouched vacancy no larger than the FTE still vacant; close it when none is left."""
    v = _auto_vacancy(session, pos.id)
    base = get_as_at(session, PositionBaseline, "position_pk", pos.id, on)
    if v is None or base is None:
        return
    others = open_vacancies_fte(session, pos.id) - v.fte
    free = base.approved_fte - pos_svc.occupied_fte(session, pos, on) - others
    if free <= ZERO:
        v.status, v.closed_reason = "cancelled", "Seat filled without recruitment"
    elif v.fte > free:
        v.fte = free


def open_vacancy(session: Session, d: VacancyCreate, actor: uuid.UUID, today: date | None = None,
                 available_on: date | None = None, replacement_for: uuid.UUID | None = None) -> Vacancy:
    today = today or date.today()
    avail = available_on or today  # a leaver's seat is only vacant after their last day
    pos = pos_svc.get_position(session, d.position_id)
    auto = _auto_vacancy(session, pos.id)  # the first manual open takes this over instead of adding a second one
    if pos.status != "approved":
        raise DomainError(f"Position is '{pos.status}': vacancies can only be opened against an approved position")
    base = get_as_at(session, PositionBaseline, "position_pk", pos.id, avail)
    if base is None:
        raise DomainError("Position has no approved baseline in force on that date")
    available = base.approved_fte - pos_svc.occupied_fte(session, pos, avail) - open_vacancies_fte(session, pos.id)
    if auto is not None:
        available += auto.fte
    if d.fte > available:
        raise DomainError(f"Only {max(available, ZERO)} FTE is vacant on this position (after other open vacancies); "
                          f"requested {d.fte}")
    v = auto or Vacancy(vacancy_ref=_ref(session, Vacancy, "VAC"), position_pk=pos.id, fte=d.fte, opened_on=today, created_by=actor)
    fields = dict(fte=d.fte, opened_on=today,
                target_start_date=d.target_start_date, agency=d.agency,
                proposed_salary_min=d.proposed_salary_min, proposed_salary_max=d.proposed_salary_max, created_by=actor, replacement_for_pk=replacement_for,
                hiring_manager_pk=_employee_pk(session, d.hiring_manager_employee_id, "hiring manager"),
                slt_owner_pk=_employee_pk(session, d.slt_owner_employee_id, "SLT owner"), auto_opened=False)
    for k, val in fields.items():
        setattr(v, k, val)
    session.add(v)
    session.flush()
    return v


def set_salary_range(session: Session, v: Vacancy, d: SalaryRange) -> None:
    _open(v)
    v.proposed_salary_min, v.proposed_salary_max = d.proposed_salary_min, d.proposed_salary_max


def _open(v: Vacancy) -> None:
    if v.status != "open":
        raise DomainError(f"Vacancy is {v.status}")


def initiate(session: Session, v: Vacancy, today: date | None = None) -> None:
    _open(v)
    if v.initiated_on:
        raise DomainError("Recruitment has already been initiated")
    v.initiated_on = today or date.today()


def cancel_vacancy(session: Session, v: Vacancy, reason: str) -> None:
    _open(v)
    live = session.scalars(select(OfferRequest.offer_ref).join(Candidate, Candidate.offer_pk == OfferRequest.id).where(
        Candidate.vacancy_pk == v.id, OfferRequest.status.in_(("draft", "pending_approval", "authorised", "issued"))))
    if (refs := list(live)):
        raise DomainError(f"Withdraw the live offer(s) first: {', '.join(refs)}")
    if session.scalar(select(func.count()).select_from(Starter).join(
            Candidate, Candidate.id == Starter.candidate_pk).where(Candidate.vacancy_pk == v.id,
                                                                    Starter.status == "pending")):
        raise DomainError("A starter is pending on this vacancy; cancel the starter first")
    v.status, v.closed_reason = "cancelled", reason


def add_cost(session: Session, v: Vacancy, d: CostCreate, actor: uuid.UUID) -> RecruitmentCost:
    c = RecruitmentCost(vacancy_pk=v.id, created_by=actor, **d.model_dump())
    session.add(c)
    session.flush()
    return c


# ---------------- candidates ----------------
def _event(session: Session, c: Candidate, to: str, actor: uuid.UUID, reason: str | None = None) -> None:
    session.add(CandidateStageEvent(candidate_pk=c.id, from_stage=c.stage, to_stage=to, reason=reason, actor_id=actor))
    c.stage = to


def add_candidate(session: Session, v: Vacancy, d: CandidateCreate, actor: uuid.UUID) -> Candidate:
    _open(v)
    if not v.initiated_on:
        raise DomainError("Initiate recruitment before adding candidates")
    c = Candidate(candidate_ref=_ref(session, Candidate, "CAN"), vacancy_pk=v.id, name=d.name, source=d.source,
                  stage="shortlist", created_by=actor)
    session.add(c)
    session.flush()
    session.add(CandidateStageEvent(candidate_pk=c.id, from_stage=None, to_stage="shortlist", actor_id=actor))
    return c


def advance(session: Session, c: Candidate, stage: str, reason: str | None, actor: uuid.UUID) -> Candidate:
    if c.offer_pk is not None:
        raise DomainError("This candidate has an offer; manage the offer (withdraw it first to change the stage)")
    if stage not in NEXT_STAGE.get(c.stage, ()):
        raise DomainError(f"A candidate at '{c.stage}' cannot move to '{stage}'")
    _event(session, c, stage, actor, reason)
    return c


def effective_stage(session: Session, c: Candidate) -> str:
    if c.stage == "started" or c.offer_pk is None:
        return c.stage
    return OFFER_STAGE[session.get(OfferRequest, c.offer_pk).status]


def make_offer(session: Session, c: Candidate, terms: OfferTerms, actor: uuid.UUID) -> OfferRequest:
    v = session.get(Vacancy, c.vacancy_pk)
    _open(v)
    if c.stage != "preferred" or c.offer_pk is not None:
        raise DomainError("An offer can only be raised for the preferred candidate who has no live offer")
    pos = session.get(Position, v.position_pk)
    offer = offer_svc.create_offer(session, OfferCreate(
        **terms.model_dump(), position_id=pos.position_id, candidate_ref=c.candidate_ref, candidate_name=c.name,
        hiring_manager_employee_id=_eid(session, v.hiring_manager_pk),
        slt_owner_employee_id=_eid(session, v.slt_owner_pk)), actor)
    c.offer_pk = offer.id
    session.flush()
    offer_svc.refresh_computed(session, offer, offer_svc.current_version(session, offer))  # now linked to its vacancy
    return offer


def offer_for_vacancy(session: Session, v: Vacancy, name: str, terms: OfferTerms, actor: uuid.UUID) -> OfferRequest:
    """No applicant tracking: the name is given when the offer is raised. A record is kept behind the scenes so the
    offer, starter and employee still link to a person."""
    _open(v)
    if not v.initiated_on:
        v.initiated_on = date.today()
    c = Candidate(candidate_ref=_ref(session, Candidate, "CAN"), vacancy_pk=v.id, name=name, stage="preferred", created_by=actor)
    session.add(c)
    session.flush()
    session.add(CandidateStageEvent(candidate_pk=c.id, from_stage=None, to_stage="preferred", actor_id=actor))
    return make_offer(session, c, terms, actor)


def on_offer_withdrawn(session: Session, offer: OfferRequest) -> None:
    """A withdrawn offer frees the candidate to be offered again; the withdrawn offer stays on record."""
    for c in session.scalars(select(Candidate).where(Candidate.offer_pk == offer.id)):
        c.offer_pk = None


# ---------------- accept / decline ----------------
def accept_offer(session: Session, offer: OfferRequest, accepted_on: date | None, acceptance_ref: str, actor: uuid.UUID,
                 today: date | None = None) -> Starter:
    today = today or date.today()
    if offer.status != "issued":
        raise DomainError(f"Offer is '{offer.status}': only an issued offer can be accepted")
    when = accepted_on or today
    if when > today:
        raise DomainError("Acceptance date cannot be in the future")
    if offer.issued_at and when < offer.issued_at.date():
        raise DomainError("Acceptance cannot pre-date the issue of the offer")
    if actor == offer.created_by:
        raise DomainError("The person who raised the offer cannot record its acceptance")
    ver = offer_svc.current_version(session, offer)
    offer.status = "accepted"
    cand = session.scalars(select(Candidate).where(Candidate.offer_pk == offer.id)).first()
    st = Starter(starter_ref=_ref(session, Starter, "STR"), offer_pk=offer.id, offer_version=ver.version,
                 position_pk=offer.position_pk, candidate_pk=cand.id if cand else None, expected_start_date=ver.start_date,
                 accepted_on=when, acceptance_ref=acceptance_ref, recorded_by=actor, created_by=actor)
    session.add(st)
    session.flush()
    return st


def decline_offer(session: Session, offer: OfferRequest, actor: uuid.UUID, reason: str | None = None) -> None:
    if offer.status != "issued":
        raise DomainError(f"Offer is '{offer.status}': only an issued offer can be declined")
    if actor == offer.created_by:
        raise DomainError("The person who raised the offer cannot record its outcome")
    offer.status = "declined"
    for c in session.scalars(select(Candidate).where(Candidate.offer_pk == offer.id)):
        _event(session, c, "declined", actor, reason)
        c.offer_pk = None  # the offer stays on record; the vacancy stays open for other candidates


# ---------------- starters ----------------
def assign_employee_id(session: Session, st: Starter, employee_id: str) -> Starter:
    if st.status != "pending":
        raise DomainError(f"Starter is {st.status}")
    if session.scalar(select(Employee.id).where(Employee.employee_id == employee_id)) or session.scalar(
            select(Starter.id).where(Starter.employee_id == employee_id, Starter.id != st.id)):
        raise DomainError(f"Employee ID already in use: {employee_id}")
    st.employee_id = employee_id
    return st


def cancel_starter(session: Session, st: Starter, reason: str, actor: uuid.UUID) -> None:
    if st.status != "pending":
        raise DomainError(f"Starter is {st.status}")
    st.status, st.cancel_reason = "cancelled", reason
    if st.candidate_pk:
        c = session.get(Candidate, st.candidate_pk)
        _event(session, c, "withdrawn", actor, f"starter cancelled: {reason}")
        c.offer_pk = None


def commence(session: Session, st: Starter, start: date, fte: Decimal, pattern: str, actor: uuid.UUID,
             today: date | None = None) -> Employee:
    if st.status != "pending":
        raise DomainError(f"Starter is {st.status}")
    if not st.employee_id:
        raise DomainError("Assign an Employee ID before commencement")
    if start < st.accepted_on:
        raise DomainError("Start date cannot precede the acceptance date")
    if start > (today or date.today()):
        raise DomainError("Commence on or after the actual start date, not before")
    vac = cand = None
    if st.candidate_pk:
        cand = session.get(Candidate, st.candidate_pk)
        vac = session.get(Vacancy, cand.vacancy_pk)
        if vac.status != "open":
            raise DomainError(f"The vacancy is {vac.status}")
        if fte > remaining_fte(session, vac):
            raise DomainError(f"Only {remaining_fte(session, vac)} FTE remains on the vacancy")
    pos = session.get(Position, st.position_pk)
    detail = pos_svc.position_detail(session, pos, start, include_comp=False)
    base = get_as_at(session, PositionBaseline, "position_pk", pos.id, start)
    if detail is None or base is None or pos.status != "approved":
        raise DomainError("The position is not approved with a baseline in force on the start date")
    if pos_svc.occupied_fte(session, pos, start) + fte > base.approved_fte:  # checked first so nothing is half-written
        raise DomainError(f"Occupancy would exceed the approved {base.approved_fte} FTE on this position")
    offer = session.get(OfferRequest, st.offer_pk)
    ver = offer_svc.current_version(session, offer, st.offer_version)
    emp = emp_svc.create_employee(session, EmployeeCreate(
        employee_id=st.employee_id, start_date=start, contract_type=ver.contract_type, working_pattern=pattern, fte=fte,
        assignment=AssignmentInput(
            **{k: detail[k] for k in ("business_unit", "division", "department", "legal_entity", "country",
                                      "work_location", "cost_centre", "job_title", "grade")},
            position_id=pos.position_id, manager_employee_id=_eid(session, offer.hiring_manager_pk) or detail["manager_id"],
            slt_member_employee_id=_eid(session, offer.slt_owner_pk)),
        compensation=CompensationInput(base_salary=ver.final_salary if ver.final_salary is not None else ver.proposed_salary, currency_code=ver.currency_code)))
    pos_svc.occupy(session, pos, st.employee_id, start, fte, False, None)
    for field, comp in OFFER_COMPONENTS:
        amount = getattr(ver, field)
        if amount and amount > 0:
            add_version(session, EmployeeCostComponent, "component_key", f"{emp.id}|{comp}",
                        {"employee_pk": emp.id, "component": comp, "amount": amount, "currency_code": ver.currency_code,
                         "fte_prorated": False, "is_override": False, "set_by": actor},
                        start, f"approved offer {offer.offer_ref} v{ver.version}")
    st.status, st.actual_start_date, st.activated_at, st.fte = "active", start, datetime.now(UTC), fte
    if cand:
        _event(session, cand, "started", actor)
        if remaining_fte(session, vac) <= 0:
            vac.status = "filled"
    return emp


# ---------------- views ----------------
def vacancy_view(session: Session, v: Vacancy, with_candidates: bool = False,
                 include_money: bool = False) -> dict[str, Any]:
    pos = session.get(Position, v.position_pk)
    out = {"business_unit": _bu_code(session, v.position_pk), "vacancy_ref": v.vacancy_ref, "position_id": pos.position_id, "fte": str(v.fte), "status": v.status,
           "opened_on": v.opened_on, "initiated_on": v.initiated_on, "target_start_date": v.target_start_date,
           "hiring_manager_id": _eid(session, v.hiring_manager_pk), "slt_owner_id": _eid(session, v.slt_owner_pk), "remaining_fte": str(remaining_fte(session, v)),
           "agency": v.agency, "closed_reason": v.closed_reason,
           "replacement_for": _eid(session, v.replacement_for_pk), "auto_opened": v.auto_opened}
    if include_money:
        out.update(_salary_range_view(session, v, pos))
    if with_candidates:
        cands = session.scalars(select(Candidate).where(Candidate.vacancy_pk == v.id).order_by(Candidate.candidate_ref))
        out["candidates"] = [candidate_view(session, c) for c in cands]
    return out


def _salary_range_view(session: Session, v: Vacancy, pos: Position) -> dict[str, Any]:
    lo, hi = v.proposed_salary_min, v.proposed_salary_max
    base = get_as_at(session, PositionBaseline, "position_pk", pos.id, v.target_start_date or v.opened_on)
    outside = None
    if lo is not None and base is not None:
        outside = bool((base.salary_min is not None and lo < base.salary_min)
                       or (base.salary_max is not None and hi > base.salary_max))
    return {"proposed_salary_min": None if lo is None else str(money(lo)),
            "proposed_salary_max": None if hi is None else str(money(hi)),
            "currency_code": base.currency_code if base else None, "outside_position_range": outside}


def candidate_view(session: Session, c: Candidate) -> dict[str, Any]:
    offer = session.get(OfferRequest, c.offer_pk) if c.offer_pk else None
    return {"candidate_ref": c.candidate_ref, "name": c.name, "source": c.source, "stage": effective_stage(session, c),
            "offer_ref": offer.offer_ref if offer else None}


def starter_view(session: Session, st: Starter) -> dict[str, Any]:
    pos = session.get(Position, st.position_pk)
    offer = session.get(OfferRequest, st.offer_pk)
    return {"business_unit": _bu_code(session, st.position_pk), "starter_ref": st.starter_ref, "status": st.status, "employee_id": st.employee_id,
            "position_id": pos.position_id, "offer_ref": offer.offer_ref, "candidate_name": offer.candidate_name,
            "expected_start_date": st.expected_start_date, "accepted_on": st.accepted_on, "acceptance_ref": st.acceptance_ref,
            "actual_start_date": st.actual_start_date, "cancel_reason": st.cancel_reason}


def open_summary(session: Session, *, scoped: bool, scope_bu_ids, org: dict[str, str], as_at: date) -> dict[str, Any]:
    """Open vacancies (count, FTE) and pending starters, honouring scope and the dashboard's org filters."""
    rows = pos_svc.list_positions(session, as_at, scoped=scoped, scope_bu_ids=scope_bu_ids, status=None, q=None,
                                  include_comp=False)
    ok = {r["position_id"] for r in rows if all(r[k] == v for k, v in org.items())}
    vacs = [v for v in session.scalars(select(Vacancy).where(Vacancy.status == "open"))
            if session.get(Position, v.position_pk).position_id in ok]
    pending = [s for s in session.scalars(select(Starter).where(Starter.status == "pending"))
               if session.get(Position, s.position_pk).position_id in ok]
    return {"open_vacancies": len(vacs), "open_vacancy_fte": str(sum((remaining_fte(session, v) for v in vacs), ZERO)),
            "pending_starters": len(pending)}


# ---- pipeline: every position the caller may see, with where it stands in the hiring flow ----
STAGES = {
    "proposed": ("Role drafted", "Submit the role for approval"),
    "role_approval": ("Role approval", "Waiting for the approvers"),
    "ready": ("Ready to recruit", "Open a vacancy"),
    "vacancy": ("Vacancy open", "Raise an offer with the person's name"),
    "offer_draft": ("Offer drafted", "Submit the offer for approval"),
    "offer_approval": ("Offer approval", "Waiting for the approvers"),
    "offer_authorised": ("Offer approved", "Issue the offer"),
    "offer_issued": ("Offer issued", "Record the candidate's answer"),
    "starter": ("Starter", "Assign the Employee ID and commence"),
    "filled": ("Filled", ""),
    "frozen": ("Frozen", ""),
    "closed": ("Closed", ""),
}
_OFFER_STAGE = {"draft": "offer_draft", "pending_approval": "offer_approval", "authorised": "offer_authorised",
                "issued": "offer_issued"}


def _stage(row: dict, vac: Vacancy | None, active: int, offer: OfferRequest | None, starter: Starter | None) -> str:
    status = row["effective_status"]
    if status in ("proposed", "frozen", "closed"):
        return status
    if status == "pending_approval":
        return "role_approval"
    if starter is not None:
        return "starter"
    if offer is not None:
        return _OFFER_STAGE[offer.status]
    if vac is not None:
        return "vacancy"
    return "ready" if Decimal(row["vacant_fte"]) > ZERO else "filled"


def pipeline(session: Session, as_at: date, *, scoped: bool, scope_bu_ids) -> list[dict[str, Any]]:
    rows = pos_svc.list_positions(session, as_at, scoped=scoped, scope_bu_ids=scope_bu_ids, status=None, q=None,
                                  include_comp=False)
    pks = dict(session.execute(select(Position.position_id, Position.id)
                               .where(Position.position_id.in_([r["position_id"] for r in rows]))).all())
    ids = list(pks.values())
    vacs: dict = {}
    for v in session.scalars(select(Vacancy).where(Vacancy.position_pk.in_(ids), Vacancy.status == "open")
                             .order_by(Vacancy.vacancy_ref)):
        vacs.setdefault(v.position_pk, v)
    active = dict(session.execute(
        select(Vacancy.position_pk, func.count(Candidate.id)).join(Candidate, Candidate.vacancy_pk == Vacancy.id)
        .where(Vacancy.position_pk.in_(ids), Vacancy.status == "open", Candidate.stage.not_in(("rejected", "withdrawn")))
        .group_by(Vacancy.position_pk)).all())
    offers: dict = {}
    for o in session.scalars(select(OfferRequest).where(OfferRequest.position_pk.in_(ids),
                                                        OfferRequest.status.in_(tuple(_OFFER_STAGE)))
                             .order_by(OfferRequest.offer_ref)):
        offers.setdefault(o.position_pk, o)
    starters: dict = {}
    for st in session.scalars(select(Starter).where(Starter.position_pk.in_(ids), Starter.status == "pending")):
        starters.setdefault(st.position_pk, st)
    out = []
    for r in rows:
        pk = pks[r["position_id"]]
        vac, offer, starter = vacs.get(pk), offers.get(pk), starters.get(pk)
        stage = _stage(r, vac, active.get(pk, 0), offer, starter)
        label, action = STAGES[stage]
        out.append({k: r[k] for k in ("position_id", "job_title", "grade", "business_unit", "division", "department",
                                      "approved_fte", "occupied_fte", "vacant_fte")}
                   | {"stage": stage, "stage_label": label, "next_action": action,
                      "vacancy_ref": vac.vacancy_ref if vac else None, "candidates": active.get(pk, 0),
                      "offer_ref": offer.offer_ref if offer else None, "candidate_name": offer.candidate_name if offer else None,
                      "starter_ref": starter.starter_ref if starter else None})
    return out
