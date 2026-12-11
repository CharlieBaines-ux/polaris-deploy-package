"""Scenario planning API. Results are computed from live data but never written back to it."""
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import ValidationError
from sqlalchemy import exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import Principal, company_wide_only, correlation_id, require
from app.core.audit import record_audit
from app.core.database import get_session
from app.core.permissions import Perm, has_permission, Role
from app.models import User
from app.models.scenario import Scenario, ScenarioChange, ScenarioParticipant, ScenarioResult
from app.schemas.scenario import CHANGE_TYPES, ChangeIn, ParticipantsIn, ScenarioCreate
from app.services import scenario_engine as engine
from app.services.employee_service import DomainError

router = APIRouter(prefix="/scenarios", tags=["scenarios"], dependencies=[Depends(company_wide_only)])


def _audit(session: Session, p: Principal, request: Request, action: str, sc: Scenario, after: dict | None = None):
    # Scenario parameters and results carry pay data: the audit trail records what happened, never amounts.
    # A confidential scenario's plan details (change types, periods) stay out of the admin-readable log too.
    if sc.confidential:
        after = {"confidential": True}
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action=action, object_type="scenario",
                 object_id=sc.scenario_ref, after=after or {}, correlation_id=correlation_id(request), source="api")


def _participants(session: Session, sc: Scenario) -> set:
    return set(session.scalars(select(ScenarioParticipant.user_id).where(ScenarioParticipant.scenario_pk == sc.id)))


def _visible(session: Session, sc: Scenario, p: Principal) -> bool:
    return not sc.confidential or sc.created_by == p.user.id or p.user.id in _participants(session, sc)


def _get(session: Session, ref: str, p: Principal) -> Scenario:
    sc = session.scalar(select(Scenario).where(Scenario.scenario_ref == ref))
    if sc is None or not _visible(session, sc, p):
        raise HTTPException(404, "Scenario not found")
    return sc


def _editable(session: Session, ref: str, p: Principal) -> Scenario:
    sc = _get(session, ref, p)
    if sc.created_by != p.user.id and p.user.id not in _participants(session, sc):
        raise HTTPException(403, "Only the owner or named participants can change this scenario")
    return sc


MAX_CHANGES = 100
MAX_NEW_PEOPLE = 5000
KEEP_RESULTS = 10


def _draft(session: Session, ref: str, p: Principal) -> Scenario:
    sc = _editable(session, ref, p)
    # Lock the row so a concurrent finalise cannot slip in between this check and the write (Postgres; no-op on SQLite).
    sc = session.scalar(select(Scenario).where(Scenario.id == sc.id).with_for_update()) or sc
    if sc.status != "draft":
        raise HTTPException(409, "This version is final; create a new version to change it")
    return sc


def _changes(session: Session, sc: Scenario) -> list[ScenarioChange]:
    return list(session.scalars(select(ScenarioChange).where(ScenarioChange.scenario_pk == sc.id)
                                .order_by(ScenarioChange.seq)))


def _summary(sc: Scenario) -> dict:
    return {"scenario_ref": sc.scenario_ref, "family_ref": sc.family_ref, "version": sc.version, "name": sc.name,
            "description": sc.description, "status": sc.status, "confidential": sc.confidential,
            "start_period": sc.start_period, "horizon_months": sc.horizon_months, "currency": sc.currency_code,
            "created_at": sc.created_at.isoformat()}


def _detail(session: Session, sc: Scenario, p: Principal) -> dict:
    owner = session.get(User, sc.created_by)
    emails = sorted(session.scalars(select(User.email).join(ScenarioParticipant, ScenarioParticipant.user_id == User.id)
                                    .where(ScenarioParticipant.scenario_pk == sc.id)))
    versions = [v for v in session.scalars(select(Scenario).where(Scenario.family_ref == sc.family_ref)
                                           .order_by(Scenario.version)) if _visible(session, v, p)]
    latest = session.scalar(select(ScenarioResult).where(ScenarioResult.scenario_pk == sc.id)
                            .order_by(ScenarioResult.created_at.desc()).limit(1))
    return {**_summary(sc), "owner": owner.email if owner else None, "participants": emails,
            "can_edit": sc.created_by == p.user.id or p.user.id in _participants(session, sc),
            "changes": [{"seq": c.seq, "change_type": c.change_type, "period": c.period, "params": c.params}
                        for c in _changes(session, sc)],
            "versions": [{"scenario_ref": v.scenario_ref, "version": v.version, "status": v.status} for v in versions],
            "latest_result": latest.result if latest else None}


def _flush(session: Session) -> None:
    try:
        session.flush()
    except IntegrityError:  # a concurrent create took the same ref / version / sequence number
        session.rollback()
        raise HTTPException(409, "Someone else changed this at the same moment; please try again") from None


def _next_ref(session: Session) -> str:
    n = (session.scalar(select(func.count()).select_from(Scenario)) or 0) + 1
    return f"SCN-{n:05d}"


@router.get("")
def list_scenarios(session: Session = Depends(get_session), p: Principal = Depends(require(Perm.SCENARIO_VIEW))):
    mine = exists().where(ScenarioParticipant.scenario_pk == Scenario.id, ScenarioParticipant.user_id == p.user.id)
    rows = session.scalars(select(Scenario).where(or_(Scenario.confidential.is_(False), Scenario.created_by == p.user.id, mine))
                           .order_by(Scenario.created_at.desc()).limit(500))
    return [_summary(sc) for sc in rows]


@router.post("", status_code=201)
def create(body: ScenarioCreate, request: Request, session: Session = Depends(get_session),
           p: Principal = Depends(require(Perm.SCENARIO_EDIT))):
    ref = _next_ref(session)
    sc = Scenario(scenario_ref=ref, family_ref=ref, version=1, name=body.name, description=body.description,
                  confidential=body.confidential, start_period=body.start_period, horizon_months=body.horizon_months,
                  currency_code=body.currency, created_by=p.user.id, status="draft")
    session.add(sc)
    _flush(session)
    _audit(session, p, request, "create", sc, {"version": 1, "confidential": sc.confidential})
    return _detail(session, sc, p)


@router.get("/{ref}")
def get_scenario(ref: str, session: Session = Depends(get_session), p: Principal = Depends(require(Perm.SCENARIO_VIEW))):
    return _detail(session, _get(session, ref, p), p)


@router.post("/{ref}/changes", status_code=201)
def add_change(ref: str, body: ChangeIn, request: Request, session: Session = Depends(get_session),
               p: Principal = Depends(require(Perm.SCENARIO_EDIT))):
    sc = _draft(session, ref, p)
    model = CHANGE_TYPES.get(body.change_type)
    if model is None:
        raise HTTPException(422, f"Unknown change type; expected one of {', '.join(CHANGE_TYPES)}")
    try:
        params = model.model_validate(body.params).model_dump(mode="json")
    except ValidationError as exc:
        raise HTTPException(422, "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())) from None
    existing = _changes(session, sc)
    if len(existing) >= MAX_CHANGES:
        raise HTTPException(422, f"A scenario can hold at most {MAX_CHANGES} changes; start a new version or scenario")
    new_people = sum(int(c.params.get("count", 1)) for c in existing
                     if c.change_type in ("add_headcount", "create_positions", "replace_external"))
    if new_people + int(params.get("count", 1) if body.change_type != "replace_external" else 1) > MAX_NEW_PEOPLE \
            and body.change_type in ("add_headcount", "create_positions", "replace_external"):
        raise HTTPException(422, f"A scenario can add at most {MAX_NEW_PEOPLE} people or positions in total")
    seq = (session.scalar(select(func.max(ScenarioChange.seq)).where(ScenarioChange.scenario_pk == sc.id)) or 0) + 1
    ch = ScenarioChange(scenario_pk=sc.id, seq=seq, change_type=body.change_type, period=body.period, params=params,
                        created_by=p.user.id)
    try:
        engine.check_change(session, sc, ch, date.today())
    except (DomainError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from None
    session.add(ch)
    _flush(session)
    _audit(session, p, request, "add_change", sc, {"seq": seq, "change_type": body.change_type, "period": body.period})
    return {"seq": seq, "change_type": ch.change_type, "period": ch.period, "params": params}


@router.delete("/{ref}/changes/{seq}", status_code=204)
def delete_change(ref: str, seq: int, request: Request, session: Session = Depends(get_session),
                  p: Principal = Depends(require(Perm.SCENARIO_EDIT))):
    sc = _draft(session, ref, p)
    ch = session.scalar(select(ScenarioChange).where(ScenarioChange.scenario_pk == sc.id, ScenarioChange.seq == seq))
    if ch is None:
        raise HTTPException(404, "Change not found")
    session.delete(ch)
    _audit(session, p, request, "remove_change", sc, {"seq": seq, "change_type": ch.change_type})
    return Response(status_code=204)


@router.post("/{ref}/run")
def run(ref: str, request: Request, session: Session = Depends(get_session),
        p: Principal = Depends(require(Perm.SCENARIO_EDIT))):
    sc = _editable(session, ref, p)
    today = date.today()
    try:
        result = engine.compute(session, sc, _changes(session, sc), today)
    except DomainError as exc:  # e.g. no FX policy/rate for the reporting currency
        raise HTTPException(422, str(exc)) from None
    session.add(ScenarioResult(scenario_pk=sc.id, baseline_as_at=today, computed_by=p.user.id, result=result))
    session.flush()
    old = list(session.scalars(select(ScenarioResult).where(ScenarioResult.scenario_pk == sc.id)
                               .order_by(ScenarioResult.created_at.desc()).offset(KEEP_RESULTS)))
    for r in old:  # keep only the latest runs; each holds a full result
        session.delete(r)
    _audit(session, p, request, "run", sc, {"baseline_as_at": today.isoformat()})
    return result


@router.post("/{ref}/finalise")
def finalise(ref: str, request: Request, session: Session = Depends(get_session),
             p: Principal = Depends(require(Perm.SCENARIO_EDIT))):
    sc = _draft(session, ref, p)
    sc.status, sc.finalised_at = "final", datetime.now(UTC)
    _audit(session, p, request, "finalise", sc)
    return _detail(session, sc, p)


@router.post("/{ref}/versions", status_code=201)
def new_version(ref: str, request: Request, session: Session = Depends(get_session),
                p: Principal = Depends(require(Perm.SCENARIO_EDIT))):
    src = _editable(session, ref, p)
    version = (session.scalar(select(func.max(Scenario.version)).where(Scenario.family_ref == src.family_ref)) or 0) + 1
    sc = Scenario(scenario_ref=_next_ref(session), family_ref=src.family_ref, version=version, name=src.name,
                  description=src.description, confidential=src.confidential, start_period=src.start_period,
                  horizon_months=src.horizon_months, currency_code=src.currency_code, created_by=src.created_by,
                  status="draft")
    session.add(sc)
    _flush(session)
    # The owner stays the owner: a participant who branches a new version cannot take over who may see it.
    for uid in _participants(session, src):
        session.add(ScenarioParticipant(scenario_pk=sc.id, user_id=uid))
    for c in _changes(session, src):
        session.add(ScenarioChange(scenario_pk=sc.id, seq=c.seq, change_type=c.change_type, period=c.period,
                                   params=c.params, created_by=p.user.id))
    session.flush()
    _audit(session, p, request, "new_version", sc, {"from": src.scenario_ref, "version": version})
    return _detail(session, sc, p)


@router.put("/{ref}/participants")
def set_participants(ref: str, body: ParticipantsIn, request: Request, session: Session = Depends(get_session),
                     p: Principal = Depends(require(Perm.SCENARIO_EDIT))):
    sc = _get(session, ref, p)
    if sc.created_by != p.user.id:
        raise HTTPException(403, "Only the scenario owner can name participants")
    emails = sorted({e.strip().lower() for e in body.emails if e.strip()})
    users = list(session.scalars(select(User).where(func.lower(User.email).in_(emails)))) if emails else []
    known = {u.email.lower() for u in users}
    unknown = [e for e in emails if e not in known]
    no_access = [u.email for u in users if not has_permission(Role(u.role), Perm.SCENARIO_VIEW)
                 or not getattr(u, "is_active", True)]
    if unknown or no_access:  # one message: do not reveal which emails exist or what role they hold
        raise HTTPException(422, "Some of these people cannot be named: they must be active users whose role can view "
                                 "scenarios")
    for row in session.scalars(select(ScenarioParticipant).where(ScenarioParticipant.scenario_pk == sc.id)):
        session.delete(row)
    session.flush()
    for u in users:
        if u.id != sc.created_by:
            session.add(ScenarioParticipant(scenario_pk=sc.id, user_id=u.id))
    session.flush()
    _audit(session, p, request, "set_participants", sc, {"participants": len(users)})
    return _detail(session, sc, p)
