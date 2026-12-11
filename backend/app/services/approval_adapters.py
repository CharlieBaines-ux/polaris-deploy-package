"""What an approval MEANS for each request type: load/validate the subject, build the routing context,
and apply the effect on final approval. All state changes to governed objects happen here, nowhere else."""
import uuid
from datetime import date
from typing import Any, Protocol

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ApprovalRequest, BusinessUnit, ExternalProvider, OfferRequest, Position, PositionBaseline
from app.schemas.external import TermsInput  # noqa: F401  (kept for type docs)
from app.schemas.position import BaselineChange
from app.services import external_service as ext
from app.services import finance_service as fin
from app.services import movement_service as moves
from app.services import offer_service as offers
from app.services import position_service as pos_svc
from app.services.effective_dating_service import history
from app.services.employee_service import DomainError, NotFound, _Lookup


class Adapter(Protocol):
    def load(self, session: Session, subject_id: str) -> Any: ...
    def title(self, subject: Any) -> str: ...
    def check_submittable(self, session: Session, subject: Any, payload: dict | None, resubmission: bool = False) -> None: ...
    def context(self, session: Session, subject: Any, payload: dict | None) -> dict[str, Any]: ...
    def on_submitted(self, session: Session, subject: Any, req: Any) -> None: ...
    def on_approved(self, session: Session, subject: Any, req: Any, approver_id) -> None: ...
    def on_rejected(self, session: Session, subject: Any, req: Any) -> None: ...
    def on_returned(self, session: Session, subject: Any, req: Any) -> None: ...
    def on_cancelled(self, session: Session, subject: Any, req: Any) -> None: ...


def _s(v) -> str | None:
    return None if v is None else str(v)


def _change(payload: dict) -> BaselineChange:
    try:
        return BaselineChange.model_validate(payload)
    except ValidationError as exc:
        raise DomainError("Invalid baseline change: " + "; ".join(
            f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5])) from None


# ---------------- headcount ----------------
class HeadcountAdapter:
    def load(self, session, subject_id):
        return pos_svc.get_position(session, subject_id)

    def title(self, pos):
        return f"Headcount: {pos.position_id}"

    def check_submittable(self, session, pos, payload, resubmission=False):
        if payload is None:
            if pos.status != "proposed":
                raise DomainError(f"Position is '{pos.status}'; only a proposed position can be submitted for approval "
                                  "(changes to an approved baseline need a change request with a proposed baseline)")
        else:
            _change(payload)
            if pos.status != "approved":
                raise DomainError("Baseline change requests apply to approved positions only")

    def context(self, session, pos, payload):
        if payload:
            ch = _change(payload)
            vals = pos_svc._baseline_values(session, ch.baseline)
            vals["job_title"], vals["grade"] = ch.baseline.assignment.job_title, ch.baseline.assignment.grade
        else:
            b = history(session, PositionBaseline, "position_pk", pos.id)[-1]
            vals = {c: getattr(b, c) for c in ("business_unit_id", "division_id", "department_id", "country_id",
                                               "legal_entity_id", "job_title", "grade", "approved_fte", "salary_min",
                                               "salary_max", "currency_code", "approved_cost")}
        lk = _Lookup(session)
        return {"position_id": pos.position_id, "change_request": payload is not None,
                "business_unit_id": str(vals["business_unit_id"]), "division_id": str(vals["division_id"]), "legal_entity_id": str(vals["legal_entity_id"]),
                "business_unit": lk.code(BusinessUnit, vals["business_unit_id"]),
                "grade": vals["grade"], "job_title": vals["job_title"], "approved_fte": _s(vals["approved_fte"]),
                "salary_min": _s(vals["salary_min"]), "salary_max": _s(vals["salary_max"]),
                "approved_cost": _s(vals["approved_cost"]), "currency_code": vals["currency_code"]}

    def on_submitted(self, session, pos, req):
        if not req.payload:
            pos.status = "pending_approval"

    def on_approved(self, session, pos, req, approver_id):
        if req.payload:
            ch = _change(req.payload)
            pos_svc.amend_baseline(session, pos, ch.effective_from, ch.baseline, ch.reason, via_workflow=True)
        else:
            pos_svc.approve(session, pos, date.today())
            from app.services import recruitment_service as rec_svc  # approval hands the role straight to recruitment
            rec_svc.auto_open(session, pos, req.requester_id)

    def _back(self, session, pos, req):
        if not req.payload and pos.status == "pending_approval":
            pos.status = "proposed"

    on_rejected = on_returned = on_cancelled = _back


# ---------------- position status (freeze / close / reopen) ----------------
class PositionStatusAdapter:
    """Freezing, closing or reopening a position changes headcount capacity, so it is approved like any other change."""

    def load(self, session, subject_id):
        return pos_svc.get_position(session, subject_id)

    def title(self, pos):
        return f"Position status: {pos.position_id}"

    def creator_ids(self, session, pos):
        return set()

    @staticmethod
    def _target(payload: dict | None) -> str:
        status = (payload or {}).get("status")
        if status not in ("frozen", "closed", "approved"):
            raise DomainError("payload.status must be 'frozen', 'closed' or 'approved' (reopen)")
        if not (payload or {}).get("reason"):
            raise DomainError("payload.reason is required")
        return status

    def check_submittable(self, session, pos, payload, resubmission=False):
        pos_svc.check_status_change(session, pos, self._target(payload), date.today())

    def context(self, session, pos, payload):
        b = history(session, PositionBaseline, "position_pk", pos.id)[-1]
        return {"position_id": pos.position_id, "business_unit_id": str(b.business_unit_id),
                "division_id": str(b.division_id), "legal_entity_id": str(b.legal_entity_id),
                "grade": b.grade, "status_from": pos.status, "status_to": self._target(payload)}

    def on_submitted(self, session, pos, req):
        pass

    def on_approved(self, session, pos, req, approver_id):
        pos_svc.change_status(session, pos, self._target(req.payload), date.today())  # re-checked at approval time

    def _noop(self, session, pos, req):
        pass

    on_rejected = on_returned = on_cancelled = _noop


# ---------------- external engagement ----------------
class ExternalAdapter:
    def load(self, session, subject_id):
        return ext.get_engagement(session, subject_id)

    def title(self, eng):
        return f"External engagement: {eng.engagement_id}"

    def creator_ids(self, session, eng):
        return {eng.created_by} if eng.created_by else set()

    def check_submittable(self, session, eng, payload, resubmission=False):
        if eng.status == "draft" or ext.needs_reapproval(session, eng):
            return
        raise DomainError(f"Engagement is '{eng.status}': only drafts, or commitments above the approved value, "
                          "can be submitted for approval")

    def context(self, session, eng, payload):
        t = ext.latest_terms(session, eng)
        allocs = ext.allocations_at(session, eng, max(date.today(), eng.start_date))
        if sum((a.percent for a in allocs), ext.ZERO) != 100:
            raise DomainError("Allocations must total 100% before an engagement can be submitted")
        primary = max(allocs, key=lambda a: a.percent)
        prov_pk = eng.provider_pk
        risk = session.get(ExternalProvider, prov_pk).risk_rating if prov_pk else None
        return {"engagement_id": eng.engagement_id, "engagement_type": eng.engagement_type,
                "business_unit_id": str(primary.business_unit_id), "division_id": str(primary.division_id), "legal_entity_id": str(primary.legal_entity_id), "tcv": _s(t.total_contract_value),
                "currency_code": t.currency_code, "classification": eng.classification_outcome,
                "provider_risk": risk, "reapproval": eng.status in ("approved", "active")}

    def on_submitted(self, session, eng, req):
        if eng.status == "draft":
            eng.status = "pending_approval"

    def on_approved(self, session, eng, req, approver_id):
        from datetime import UTC, datetime

        t = ext.latest_terms(session, eng)
        if str(t.total_contract_value) != req.context["tcv"] or t.currency_code != req.context["currency_code"]:
            raise DomainError("Terms changed after submission; the approval cannot be applied. Resubmit.")
        if eng.status == "pending_approval":
            eng.status = "approved"
        eng.approved_by, eng.approved_at = approver_id, datetime.now(UTC)
        eng.approved_tcv, eng.approved_currency = t.total_contract_value, t.currency_code

    def _back(self, session, eng, req):
        if eng.status == "pending_approval":
            eng.status = "draft"

    on_rejected = on_returned = on_cancelled = _back


# ---------------- offers ----------------
class OfferAdapter:
    def load(self, session, subject_id):
        return offers.get_offer(session, subject_id)

    def title(self, offer):
        return f"Offer: {offer.offer_ref}"

    def creator_ids(self, session, offer):
        return {offer.created_by}  # the drafter cannot approve their own offer

    def check_submittable(self, session, offer, payload, resubmission=False):
        if offer.status != "draft":
            raise DomainError(f"Offer is '{offer.status}': only a draft offer can be submitted for approval")
        if session.get(Position, offer.position_pk).status != "approved":
            raise DomainError("The position is not approved; an offer cannot proceed")

    def context(self, session, offer, payload):
        v = offers.current_version(session, offer)
        pos = session.get(Position, offer.position_pk)
        base = offers._baseline_for(session, pos, v.start_date)
        c = offers.refresh_computed(session, offer, v)  # flags drive routing: never use a stale snapshot
        return {"offer_ref": offer.offer_ref, "version": v.version, "position_id": pos.position_id,
                "business_unit_id": str(base.business_unit_id), "division_id": str(base.division_id),
                "legal_entity_id": str(base.legal_entity_id), "grade": base.grade, "salary": _s(v.proposed_salary), "final_salary": _s(v.final_salary), "effective_salary": c["effective_salary"],
                "currency_code": v.currency_code,
                "salary_above_range": c["salary_above_range"], "salary_above_vacancy_range": c["salary_above_vacancy_range"], "over_total_cost": c["over_total_cost"],
                "non_standard_pay": c["non_standard_pay"], "annual_cost": c["annual_fully_loaded_cost"],
                "annual_cost_usd": c["annual_cost_usd"], "variance_vs_approved": c["variance_vs_approved"]}

    def on_submitted(self, session, offer, req):
        offer.status = "pending_approval"

    def on_approved(self, session, offer, req, approver_id):
        if offer.status != "pending_approval" or offer.current_version != req.context["version"]:
            raise DomainError("The offer changed after this request was raised; it must be re-submitted")
        offer.status, offer.approved_version = "authorised", req.context["version"]

    def _back(self, session, offer, req):
        if offer.status == "pending_approval":
            offer.status = "draft"

    on_rejected = on_returned = on_cancelled = _back


# ---------------- employee movements ----------------
class MovementAdapter:
    def load(self, session, subject_id):
        return moves.get_movement(session, subject_id)

    def title(self, mv):
        return f"Movement: {mv.movement_ref} ({mv.kind})"

    def creator_ids(self, session, mv):
        return {mv.created_by}

    def check_submittable(self, session, mv, payload, resubmission=False):
        if mv.status != "draft":
            raise DomainError(f"Movement is '{mv.status}': only a draft movement can be submitted")
        emp = session.get(moves.Employee, mv.employee_pk)
        moves.validate_change(session, emp, mv.kind, mv.effective_from, mv.change)  # still valid today

    def context(self, session, mv, payload):
        return moves.context(session, mv)

    def on_submitted(self, session, mv, req):
        mv.status = "pending_approval"
        mv.snapshot = moves.take_snapshot(session, mv)

    def on_approved(self, session, mv, req, approver_id):
        moves.apply(session, mv)  # the ONLY place a movement touches the employee record
        from app.core.audit import record_audit

        emp = session.get(moves.Employee, mv.employee_pk)
        record_audit(session, actor_id=approver_id, action="applied", object_type="movement", object_id=mv.movement_ref,
                     after={"employee_id": emp.employee_id, "kind": mv.kind,
                            "effective_from": mv.effective_from.isoformat(),
                            ("compensation" if mv.kind == "compensation" else "change"): mv.change},
                     reason=mv.reason, source="approval")

    def on_rejected(self, session, mv, req):
        mv.status = "rejected"

    def on_returned(self, session, mv, req):
        mv.status = "draft"

    def on_cancelled(self, session, mv, req):
        # An old (returned) request being cancelled must not cancel a movement that was resubmitted since.
        if mv.status != "pending_approval" or not session.scalar(select(ApprovalRequest.id).where(
                ApprovalRequest.request_type == "movement", ApprovalRequest.subject_id == mv.movement_ref,
                ApprovalRequest.status == "pending", ApprovalRequest.id != req.id)):
            mv.status = "cancelled"


# ---------------- budgets ----------------
class BudgetAdapter:
    def load(self, session, subject_id):
        return fin.get_budget(session, subject_id)

    def title(self, b):
        return f"Budget: {b.budget_ref}"

    def creator_ids(self, session, b):
        return {uuid.UUID(c) for c in (b.contributors or [])} | {b.created_by}

    def check_submittable(self, session, b, payload, resubmission=False):
        if b.status != "draft":
            raise DomainError(f"Budget is '{b.status}': only a draft can be submitted for approval")
        if not fin.line_count(session, b):
            raise DomainError("The budget has no lines")

    def context(self, session, b, payload):
        return {"budget_ref": b.budget_ref, "year": session.get(fin.FinancialYear, b.year_pk).label,
                "version": b.version}

    def on_submitted(self, session, b, req):
        b.status = "pending_approval"

    def on_approved(self, session, b, req, approver_id):
        fin.approve_budget(session, b)  # supersedes the previously approved version of the same year

    def on_rejected(self, session, b, req):
        b.status = "rejected"

    def on_returned(self, session, b, req):
        b.status = "draft"

    def on_cancelled(self, session, b, req):
        # Cancelling an old returned request must not cancel a budget that was resubmitted since.
        if b.status == "pending_approval" and not session.scalar(select(ApprovalRequest.id).where(
                ApprovalRequest.request_type == "budget", ApprovalRequest.subject_id == b.budget_ref,
                ApprovalRequest.status == "pending", ApprovalRequest.id != req.id)):
            b.status = "cancelled"


ADAPTERS: dict[str, Adapter] = {"headcount": HeadcountAdapter(), "external_engagement": ExternalAdapter(),
                                "offer": OfferAdapter(), "movement": MovementAdapter(), "budget": BudgetAdapter(),
                                "position_status": PositionStatusAdapter()}
