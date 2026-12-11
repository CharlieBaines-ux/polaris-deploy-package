"""Scenario planning (spec 16.4). Scenarios hold proposed changes and their computed results only;
nothing here is ever written back to live employee, position, engagement or budget records."""
import uuid
from datetime import date, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.mixins import IdMixin

SCENARIO_STATUSES = ("draft", "final")


class Scenario(IdMixin, Base):
    """One version of a scenario. Versions of the same plan share ``family_ref``; a final version is frozen."""

    __tablename__ = "scenarios"
    scenario_ref: Mapped[str] = mapped_column(sa.String(30), unique=True, index=True)
    family_ref: Mapped[str] = mapped_column(sa.String(30), index=True)
    version: Mapped[int] = mapped_column(sa.Integer)
    name: Mapped[str] = mapped_column(sa.String(200))
    description: Mapped[str] = mapped_column(sa.String(2000), default="")
    status: Mapped[str] = mapped_column(sa.String(10), default="draft")
    confidential: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    start_period: Mapped[str] = mapped_column(sa.String(7))
    horizon_months: Mapped[int] = mapped_column(sa.Integer)
    currency_code: Mapped[str] = mapped_column(sa.String(3))
    created_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    finalised_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    __table_args__ = (sa.UniqueConstraint("family_ref", "version", name="uq_scenario_version"),)


class ScenarioParticipant(IdMixin, Base):
    """Named participants: the only people (besides the owner) who may see a confidential scenario."""

    __tablename__ = "scenario_participants"
    scenario_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("scenarios.id"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id"))
    __table_args__ = (sa.UniqueConstraint("scenario_pk", "user_id", name="uq_scenario_participant"),)


class ScenarioChange(IdMixin, Base):
    __tablename__ = "scenario_changes"
    scenario_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("scenarios.id"), index=True)
    seq: Mapped[int] = mapped_column(sa.Integer)
    change_type: Mapped[str] = mapped_column(sa.String(40))
    period: Mapped[str] = mapped_column(sa.String(7))  # first month the change applies
    params: Mapped[dict[str, Any]] = mapped_column(sa.JSON)
    created_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    __table_args__ = (sa.UniqueConstraint("scenario_pk", "seq", name="uq_scenario_change_seq"),)


class ScenarioResult(IdMixin, Base):
    """A computed run: kept with the date it was computed on, so results are reproducible and comparable."""

    __tablename__ = "scenario_results"
    scenario_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("scenarios.id"), index=True)
    baseline_as_at: Mapped[date] = mapped_column(sa.Date)
    computed_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    result: Mapped[dict[str, Any]] = mapped_column(sa.JSON)
