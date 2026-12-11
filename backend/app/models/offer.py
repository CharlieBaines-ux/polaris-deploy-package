import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.mixins import IdMixin

OFFER_STATUSES = ("draft", "pending_approval", "authorised", "issued", "accepted", "declined", "withdrawn")


class OfferRequest(IdMixin, Base):
    """A position/headcount approval does NOT authorise an offer: this has its own workflow."""

    __tablename__ = "offer_requests"
    offer_ref: Mapped[str] = mapped_column(sa.String(30), unique=True, index=True)
    position_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("positions.id"), index=True)
    candidate_ref: Mapped[str] = mapped_column(sa.String(100))
    candidate_name: Mapped[str] = mapped_column(sa.String(200))
    status: Mapped[str] = mapped_column(sa.String(20), default="draft")
    current_version: Mapped[int] = mapped_column(sa.Integer, default=1)
    approved_version: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    hiring_manager_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("employees.id"), nullable=True)
    slt_owner_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("employees.id"), nullable=True)
    created_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    issued_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)


class OfferVersion(IdMixin, Base):
    """Immutable terms. Any change to terms creates a new version."""

    __tablename__ = "offer_versions"
    offer_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("offer_requests.id"), index=True)
    version: Mapped[int] = mapped_column(sa.Integer)
    proposed_salary: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))  # annual, full-time-equivalent
    # Agreed salary after negotiation. When set it replaces proposed_salary for cost, range tests and the starter.
    final_salary: Mapped[Decimal | None] = mapped_column(sa.Numeric(14, 2), nullable=True)
    currency_code: Mapped[str] = mapped_column(sa.String(3))
    bonus_target: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2), default=0)
    commission: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2), default=0)
    benefits_cost: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2), default=0)
    allowances: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2), default=0)
    sign_on_bonus: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2), default=0)
    equity_value: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2), default=0)
    contract_type: Mapped[str] = mapped_column(sa.String(20))
    start_date: Mapped[date] = mapped_column(sa.Date)
    justification: Mapped[str | None] = mapped_column(sa.String(1000), nullable=True)
    computed: Mapped[dict[str, Any]] = mapped_column(sa.JSON)
    created_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    __table_args__ = (sa.UniqueConstraint("offer_pk", "version", name="uq_offer_version"),)
