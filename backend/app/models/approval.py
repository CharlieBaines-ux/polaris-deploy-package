import uuid
from datetime import date, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.mixins import IdMixin

REQUEST_TYPES = ("headcount", "external_engagement", "offer", "movement", "budget", "position_status")


class ApprovalPolicy(IdMixin, Base):
    """Versioned routing definition per request type. Only one active version per type."""

    __tablename__ = "approval_policies"
    request_type: Mapped[str] = mapped_column(sa.String(30), index=True)
    version: Mapped[int] = mapped_column(sa.Integer)
    is_active: Mapped[bool] = mapped_column(sa.Boolean, default=True)
    distinct_approvers: Mapped[bool] = mapped_column(sa.Boolean, default=True)
    sla_hours: Mapped[int] = mapped_column(sa.Integer, default=48)
    created_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, nullable=True)
    __table_args__ = (sa.UniqueConstraint("request_type", "version", name="uq_policy_version"),)


class ApprovalPolicyStep(IdMixin, Base):
    __tablename__ = "approval_policy_steps"
    policy_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("approval_policies.id"), index=True)
    seq: Mapped[int] = mapped_column(sa.Integer)
    step_key: Mapped[str] = mapped_column(sa.String(50))
    name: Mapped[str] = mapped_column(sa.String(200))
    approver_role: Mapped[str] = mapped_column(sa.String(30))
    condition: Mapped[dict | None] = mapped_column(sa.JSON, nullable=True)  # null = always applies


class ApprovalRequest(IdMixin, Base):
    __tablename__ = "approval_requests"
    request_type: Mapped[str] = mapped_column(sa.String(30), index=True)
    subject_id: Mapped[str] = mapped_column(sa.String(100), index=True)
    title: Mapped[str] = mapped_column(sa.String(300))
    status: Mapped[str] = mapped_column(sa.String(20), index=True)  # pending|approved|rejected|returned|cancelled
    requester_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    policy_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("approval_policies.id"))
    round: Mapped[int] = mapped_column(sa.Integer, default=1)
    context: Mapped[dict] = mapped_column(sa.JSON)  # snapshot used to route this round
    payload: Mapped[dict | None] = mapped_column(sa.JSON, nullable=True)  # e.g. proposed baseline change
    completed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    __table_args__ = (sa.Index("uq_one_pending_request", "request_type", "subject_id", unique=True,
                               postgresql_where=sa.text("status = 'pending'"),
                               sqlite_where=sa.text("status = 'pending'")),)


class ApprovalStep(IdMixin, Base):
    __tablename__ = "approval_steps"
    request_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("approval_requests.id"), index=True)
    round: Mapped[int] = mapped_column(sa.Integer)
    seq: Mapped[int] = mapped_column(sa.Integer)
    step_key: Mapped[str] = mapped_column(sa.String(50))
    name: Mapped[str] = mapped_column(sa.String(200))
    approver_role: Mapped[str] = mapped_column(sa.String(30))
    status: Mapped[str] = mapped_column(sa.String(15))  # waiting|pending|approved|rejected|returned|skipped|superseded
    note: Mapped[str | None] = mapped_column(sa.String(300), nullable=True)
    activated_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    reminded_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)


class ApprovalDecision(IdMixin, Base):
    """Append-only decision history (also mirrored into the audit chain)."""

    __tablename__ = "approval_decisions"
    request_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("approval_requests.id"), index=True)
    step_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("approval_steps.id"), nullable=True)
    round: Mapped[int] = mapped_column(sa.Integer)
    actor_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    on_behalf_of_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, nullable=True)  # delegation
    decision: Mapped[str] = mapped_column(sa.String(15))  # submit|approve|reject|return|cancel|resubmit
    comment: Mapped[str | None] = mapped_column(sa.String(1000), nullable=True)


class ApprovalDelegation(IdMixin, Base):
    __tablename__ = "approval_delegations"
    delegator_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id"), index=True)
    delegate_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id"), index=True)
    valid_from: Mapped[date] = mapped_column(sa.Date)
    valid_to: Mapped[date] = mapped_column(sa.Date)
    is_active: Mapped[bool] = mapped_column(sa.Boolean, default=True)
    reason: Mapped[str | None] = mapped_column(sa.String(300), nullable=True)
