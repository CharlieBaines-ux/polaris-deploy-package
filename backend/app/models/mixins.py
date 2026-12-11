import uuid
from datetime import UTC, date, datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column


def _now() -> datetime:
    return datetime.now(UTC)


class IdMixin:
    id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=_now)


class EffectiveDatedMixin:
    """Convention: effective_from inclusive, effective_to EXCLUSIVE; NULL = open-ended."""

    effective_from: Mapped[date] = mapped_column(sa.Date, index=True)
    effective_to: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    change_reason: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
