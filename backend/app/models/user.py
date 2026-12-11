import uuid

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.mixins import IdMixin


class User(IdMixin, Base):
    __tablename__ = "users"
    email: Mapped[str] = mapped_column(sa.String(320), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(sa.String(255))
    role: Mapped[str] = mapped_column(sa.String(30))
    is_active: Mapped[bool] = mapped_column(sa.Boolean, default=True)


class UserScopeAssignment(IdMixin, Base):
    """Restricts a user to part of the organisation. ``division_id`` NULL: the whole business unit (ExCo, managers).
    ``division_id`` set: only that division, which sits in ``business_unit_id`` (SLT members manage a division)."""

    __tablename__ = "user_scope_assignments"
    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id"), index=True)
    business_unit_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("business_units.id"), nullable=True)
    division_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("divisions.id"), nullable=True)
    # Local HR / local finance: the legal entity they are responsible for (no business unit on such a row).
    legal_entity_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("legal_entities.id"), nullable=True)
