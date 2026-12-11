import uuid
from datetime import date, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.mixins import IdMixin

MOVEMENT_KINDS = ("assignment", "capacity", "compensation")
MOVEMENT_STATUSES = ("draft", "pending_approval", "applied", "rejected", "cancelled")


class EmployeeMovement(IdMixin, Base):
    """A proposed effective-dated change. It touches the employee record ONLY when approved (movement adapter)."""

    __tablename__ = "employee_movements"
    movement_ref: Mapped[str] = mapped_column(sa.String(30), unique=True, index=True)
    employee_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("employees.id"), index=True)
    kind: Mapped[str] = mapped_column(sa.String(20))
    effective_from: Mapped[date] = mapped_column(sa.Date)
    reason: Mapped[str] = mapped_column(sa.String(500))
    change: Mapped[dict[str, Any]] = mapped_column(sa.JSON)
    snapshot: Mapped[dict[str, Any] | None] = mapped_column(sa.JSON, nullable=True)  # record state at submission
    status: Mapped[str] = mapped_column(sa.String(20), default="draft")
    created_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    applied_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
