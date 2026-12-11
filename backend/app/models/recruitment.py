import uuid
from datetime import date, datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.mixins import IdMixin

VACANCY_STATUSES = ("open", "filled", "cancelled")
CANDIDATE_STAGES = ("shortlist", "interview", "preferred", "rejected", "withdrawn", "declined", "started")
STARTER_STATUSES = ("pending", "active", "cancelled")
COST_KINDS = ("agency_fee", "advertising", "assessment", "relocation", "other")


class Vacancy(IdMixin, Base):
    """A hiring need against an APPROVED position. The seat itself stays on the position."""

    __tablename__ = "vacancies"
    vacancy_ref: Mapped[str] = mapped_column(sa.String(30), unique=True, index=True)
    position_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("positions.id"), index=True)
    fte: Mapped[Decimal] = mapped_column(sa.Numeric(4, 3))
    status: Mapped[str] = mapped_column(sa.String(20), default="open")
    opened_on: Mapped[date] = mapped_column(sa.Date)
    initiated_on: Mapped[date | None] = mapped_column(sa.Date, nullable=True)  # "recruitment initiated"
    target_start_date: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    hiring_manager_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("employees.id"), nullable=True)
    slt_owner_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("employees.id"), nullable=True)
    agency: Mapped[str | None] = mapped_column(sa.String(200), nullable=True)
    # Hiring range proposed for this search (annual, FTE, in the position currency). Pay data: COMPENSATION_VIEW.
    proposed_salary_min: Mapped[Decimal | None] = mapped_column(sa.Numeric(14, 2), nullable=True)
    proposed_salary_max: Mapped[Decimal | None] = mapped_column(sa.Numeric(14, 2), nullable=True)
    replacement_for_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("employees.id"), nullable=True)
    closed_reason: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    created_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    # Opened by the system when the role was approved; the first manual "open" on the position takes it over.
    auto_opened: Mapped[bool] = mapped_column(sa.Boolean, default=False, server_default=sa.false())


class Candidate(IdMixin, Base):
    __tablename__ = "candidates"
    candidate_ref: Mapped[str] = mapped_column(sa.String(30), unique=True, index=True)
    vacancy_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("vacancies.id"), index=True)
    name: Mapped[str] = mapped_column(sa.String(200))
    source: Mapped[str | None] = mapped_column(sa.String(100), nullable=True)
    stage: Mapped[str] = mapped_column(sa.String(20), default="shortlist")
    offer_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("offer_requests.id"), nullable=True)
    created_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)


class CandidateStageEvent(IdMixin, Base):
    __tablename__ = "candidate_stage_events"
    candidate_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("candidates.id"), index=True)
    from_stage: Mapped[str | None] = mapped_column(sa.String(20), nullable=True)
    to_stage: Mapped[str] = mapped_column(sa.String(20))
    reason: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    actor_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid)


class RecruitmentCost(IdMixin, Base):
    __tablename__ = "recruitment_costs"
    vacancy_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("vacancies.id"), index=True)
    kind: Mapped[str] = mapped_column(sa.String(20))
    amount: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(sa.String(3))
    incurred_on: Mapped[date] = mapped_column(sa.Date)
    reference: Mapped[str | None] = mapped_column(sa.String(100), nullable=True)
    created_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)


class Starter(IdMixin, Base):
    """Pending until commencement; the Employee is only created when the person actually starts."""

    __tablename__ = "starters"
    starter_ref: Mapped[str] = mapped_column(sa.String(30), unique=True, index=True)
    offer_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("offer_requests.id"), unique=True)
    offer_version: Mapped[int] = mapped_column(sa.Integer)
    position_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("positions.id"), index=True)
    candidate_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("candidates.id"), nullable=True)
    status: Mapped[str] = mapped_column(sa.String(20), default="pending")
    employee_id: Mapped[str | None] = mapped_column(sa.String(50), unique=True, nullable=True)
    expected_start_date: Mapped[date] = mapped_column(sa.Date)
    accepted_on: Mapped[date] = mapped_column(sa.Date)
    actual_start_date: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    fte: Mapped[Decimal | None] = mapped_column(sa.Numeric(4, 3), nullable=True)  # set at commencement
    acceptance_ref: Mapped[str] = mapped_column(sa.String(200))  # evidence of acceptance (e.g. signed letter ref)
    recorded_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    cancel_reason: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    created_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    activated_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
