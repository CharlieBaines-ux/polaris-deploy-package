from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, correlation_id, require
from app.core.audit import record_audit
from app.core.database import get_session
from app.core.permissions import Perm
from app.models import Candidate, Position, RecruitmentCost, Starter, Vacancy
from app.schemas.offer import OfferTerms, VacancyOffer
from app.schemas.recruitment import (
    CandidateCreate, Commence, CostCreate, EmployeeIdAssign, Reason, SalaryRange, StageChange, VacancyCreate,
)
from app.services import offer_service as offer_svc
from app.services import position_service as pos_svc
from app.services import recruitment_service as svc
from app.services.effective_dating_service import EffectiveDatingError
from app.services.employee_service import DomainError, NotFound
from app.services.fx_conversion_service import FxError

router = APIRouter(prefix="/recruitment", tags=["recruitment"])
starters = APIRouter(prefix="/starters", tags=["starters"])


def _guard(fn):
    try:
        return fn()
    except NotFound:
        raise HTTPException(404, "Not found") from None
    except (DomainError, FxError, EffectiveDatingError) as exc:
        raise HTTPException(422, str(exc)) from None


def _audit(session, p, request, otype, action, oid, after=None, reason=None):
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action=action, object_type=otype,
                 object_id=oid, after=after, reason=reason, correlation_id=correlation_id(request))


def _in_scope(session: Session, p: Principal, position_pk) -> bool:
    return not p.is_scoped or svc.position_unit(session, position_pk) in p.scope_bu_ids


def _vacancy(session: Session, p: Principal, ref: str) -> Vacancy:
    v = _guard(lambda: svc.get_vacancy(session, ref))
    if not _in_scope(session, p, v.position_pk):
        raise HTTPException(404, "Not found")  # do not reveal out-of-scope existence
    return v


def _candidate(session: Session, p: Principal, ref: str) -> Candidate:
    c = _guard(lambda: svc.get_candidate(session, ref))
    _vacancy(session, p, session.get(Vacancy, c.vacancy_pk).vacancy_ref)
    return c


def _starter(session: Session, p: Principal, ref: str) -> Starter:
    st = _guard(lambda: svc.get_starter(session, ref))
    if not _in_scope(session, p, st.position_pk):
        raise HTTPException(404, "Not found")
    return st


# ---- vacancies ----
def _money(p: Principal) -> bool:
    return p.can(Perm.COMPENSATION_VIEW)


@router.get("/pipeline")
def hiring_pipeline(as_at: date | None = None, session: Session = Depends(get_session),
                    p: Principal = Depends(require(Perm.RECRUITMENT_VIEW))):
    """Every position the caller may see, with its stage in the hiring flow and the next action."""
    return svc.pipeline(session, as_at or date.today(), scoped=p.is_scoped, scope_bu_ids=p.scope_bu_ids)


@router.get("/vacancies")
def list_vacancies(status: str | None = None, session: Session = Depends(get_session),
                   p: Principal = Depends(require(Perm.RECRUITMENT_VIEW))):
    q = select(Vacancy).order_by(Vacancy.vacancy_ref)
    if status:
        q = q.where(Vacancy.status == status)
    return [svc.vacancy_view(session, v, include_money=_money(p)) for v in session.scalars(q) if _in_scope(session, p, v.position_pk)]


@router.post("/vacancies", status_code=201)
def create_vacancy(body: VacancyCreate, request: Request, session: Session = Depends(get_session),
                   p: Principal = Depends(require(Perm.RECRUITMENT_EDIT))):
    if body.proposed_salary_min is not None and not _money(p):
        raise HTTPException(403, "Salary ranges are restricted")
    pos = _guard(lambda: pos_svc.get_position(session, body.position_id))
    if not _in_scope(session, p, pos.id):
        raise HTTPException(404, "Not found")
    v = _guard(lambda: svc.open_vacancy(session, body, p.user.id))
    _audit(session, p, request, "vacancy", "open", v.vacancy_ref, after=body.model_dump(mode="json"))
    return svc.vacancy_view(session, v, include_money=_money(p))


@router.get("/vacancies/{ref}")
def get_vacancy(ref: str, session: Session = Depends(get_session),
                p: Principal = Depends(require(Perm.RECRUITMENT_VIEW))):
    return svc.vacancy_view(session, _vacancy(session, p, ref), with_candidates=True, include_money=_money(p))


@router.put("/vacancies/{ref}/salary-range")
def set_salary_range(ref: str, body: SalaryRange, request: Request, session: Session = Depends(get_session),
                     p: Principal = Depends(require(Perm.RECRUITMENT_EDIT))):
    if not _money(p):
        raise HTTPException(403, "Salary ranges are restricted")
    v = _vacancy(session, p, ref)
    _guard(lambda: svc.set_salary_range(session, v, body))
    _audit(session, p, request, "vacancy", "salary_range", ref, after=body.model_dump(mode="json"))
    return svc.vacancy_view(session, v, include_money=True)


@router.post("/vacancies/{ref}/initiate")
def initiate(ref: str, request: Request, session: Session = Depends(get_session),
             p: Principal = Depends(require(Perm.RECRUITMENT_EDIT))):
    v = _vacancy(session, p, ref)
    _guard(lambda: svc.initiate(session, v))
    _audit(session, p, request, "vacancy", "initiate", ref)
    return svc.vacancy_view(session, v, include_money=_money(p))


@router.post("/vacancies/{ref}/cancel")
def cancel(ref: str, body: Reason, request: Request, session: Session = Depends(get_session),
           p: Principal = Depends(require(Perm.RECRUITMENT_EDIT))):
    v = _vacancy(session, p, ref)
    _guard(lambda: svc.cancel_vacancy(session, v, body.reason))
    _audit(session, p, request, "vacancy", "cancel", ref, reason=body.reason)
    return svc.vacancy_view(session, v, include_money=_money(p))


def _need_money(p: Principal) -> None:
    if not p.can(Perm.COMPENSATION_VIEW):
        raise HTTPException(403, "Recruitment spend is restricted")


@router.get("/vacancies/{ref}/costs")
def list_costs(ref: str, session: Session = Depends(get_session),
               p: Principal = Depends(require(Perm.RECRUITMENT_VIEW))):
    _need_money(p)
    v = _vacancy(session, p, ref)
    return [{"kind": c.kind, "amount": str(c.amount), "currency_code": c.currency_code, "incurred_on": c.incurred_on,
             "reference": c.reference}
            for c in session.scalars(select(RecruitmentCost).where(RecruitmentCost.vacancy_pk == v.id)
                                     .order_by(RecruitmentCost.incurred_on))]


@router.post("/vacancies/{ref}/costs", status_code=201)
def add_cost(ref: str, body: CostCreate, request: Request, session: Session = Depends(get_session),
             p: Principal = Depends(require(Perm.RECRUITMENT_EDIT))):
    _need_money(p)
    v = _vacancy(session, p, ref)
    svc.add_cost(session, v, body, p.user.id)
    _audit(session, p, request, "vacancy", "add_cost", ref, after={"kind": body.kind, "compensation": body.model_dump(mode="json")})
    return {"vacancy_ref": ref, "kind": body.kind, "amount": str(body.amount)}


# ---- candidates ----
@router.post("/vacancies/{ref}/candidates", status_code=201)
def add_candidate(ref: str, body: CandidateCreate, request: Request, session: Session = Depends(get_session),
                  p: Principal = Depends(require(Perm.RECRUITMENT_EDIT))):
    v = _vacancy(session, p, ref)
    c = _guard(lambda: svc.add_candidate(session, v, body, p.user.id))
    _audit(session, p, request, "candidate", "add", c.candidate_ref, after={"vacancy": ref})
    return svc.candidate_view(session, c)


@router.post("/candidates/{ref}/stage")
def change_stage(ref: str, body: StageChange, request: Request, session: Session = Depends(get_session),
                 p: Principal = Depends(require(Perm.RECRUITMENT_EDIT))):
    c = _candidate(session, p, ref)
    _guard(lambda: svc.advance(session, c, body.stage, body.reason, p.user.id))
    _audit(session, p, request, "candidate", "stage", ref, after={"stage": body.stage}, reason=body.reason)
    return svc.candidate_view(session, c)


@router.post("/vacancies/{ref}/offer", status_code=201)
def raise_offer_for_vacancy(ref: str, body: VacancyOffer, request: Request, session: Session = Depends(get_session),
                            p: Principal = Depends(require(Perm.OFFER_EDIT))):
    """Raise an offer straight from a vacancy with the person's name; it follows the offer approval workflow."""
    v = _vacancy(session, p, ref)
    terms = OfferTerms(**body.model_dump(exclude={"candidate_name"}))
    offer = _guard(lambda: svc.offer_for_vacancy(session, v, body.candidate_name, terms, p.user.id))
    _audit(session, p, request, "vacancy", "offer", ref, after={"offer_ref": offer.offer_ref})
    return offer_svc.offer_view(session, offer, include_money=p.can(Perm.COMPENSATION_VIEW))


@router.post("/candidates/{ref}/offer", status_code=201)
def raise_offer(ref: str, body: OfferTerms, request: Request, session: Session = Depends(get_session),
                p: Principal = Depends(require(Perm.OFFER_EDIT))):
    """Offers are raised against the candidate's vacancy position, which must be approved; they then follow
    the offer approval workflow (position approval does not authorise an offer)."""
    c = _candidate(session, p, ref)
    offer = _guard(lambda: svc.make_offer(session, c, body, p.user.id))
    _audit(session, p, request, "candidate", "offer", ref, after={"offer_ref": offer.offer_ref})
    return offer_svc.offer_view(session, offer, include_money=p.can(Perm.COMPENSATION_VIEW))


# ---- starters ----
@starters.get("")
def list_starters(status: str | None = None, session: Session = Depends(get_session),
                  p: Principal = Depends(require(Perm.RECRUITMENT_VIEW))):
    q = select(Starter).order_by(Starter.starter_ref)
    if status:
        q = q.where(Starter.status == status)
    return [svc.starter_view(session, s) for s in session.scalars(q) if _in_scope(session, p, s.position_pk)]


@starters.post("/{ref}/employee-id")
def assign_id(ref: str, body: EmployeeIdAssign, request: Request, session: Session = Depends(get_session),
              p: Principal = Depends(require(Perm.EMPLOYEE_EDIT))):
    st = _starter(session, p, ref)
    _guard(lambda: svc.assign_employee_id(session, st, body.employee_id))
    _audit(session, p, request, "starter", "assign_employee_id", ref, after={"employee_id": body.employee_id})
    return svc.starter_view(session, st)


@starters.post("/{ref}/commence")
def commence(ref: str, body: Commence, request: Request, session: Session = Depends(get_session),
             p: Principal = Depends(require(Perm.EMPLOYEE_EDIT))):
    st = _starter(session, p, ref)
    if not p.can(Perm.COMPENSATION_EDIT):  # commencement writes the approved salary and package
        raise HTTPException(403, "Commencement needs compensation edit rights")
    emp = _guard(lambda: svc.commence(session, st, body.actual_start_date, body.fte, body.working_pattern, p.user.id))
    _audit(session, p, request, "starter", "commence", ref,
           after={"employee_id": emp.employee_id, "start": body.actual_start_date.isoformat(),
                  "fte": str(body.fte), "working_pattern": body.working_pattern})
    return svc.starter_view(session, st)


@starters.post("/{ref}/cancel")
def cancel_starter(ref: str, body: Reason, request: Request, session: Session = Depends(get_session),
                   p: Principal = Depends(require(Perm.EMPLOYEE_EDIT))):
    st = _starter(session, p, ref)
    _guard(lambda: svc.cancel_starter(session, st, body.reason, p.user.id))
    _audit(session, p, request, "starter", "cancel", ref, reason=body.reason)
    return svc.starter_view(session, st)
