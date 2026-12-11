"""Organisation design (spec 16.3). A proposal is a list of structural changes applied in memory on top of the
live structure; nothing here is ever written to business units, divisions, departments, positions or employees."""
import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.mixins import IdMixin

ORG_DESIGN_STATUSES = ("draft", "final")


class OrgDesign(IdMixin, Base):
    __tablename__ = "org_designs"
    ref: Mapped[str] = mapped_column(sa.String(30), unique=True, index=True)
    name: Mapped[str] = mapped_column(sa.String(200))
    description: Mapped[str] = mapped_column(sa.String(2000), default="")
    status: Mapped[str] = mapped_column(sa.String(10), default="draft")
    created_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    finalised_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)


class OrgDesignChange(IdMixin, Base):
    __tablename__ = "org_design_changes"
    design_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("org_designs.id"), index=True)
    seq: Mapped[int] = mapped_column(sa.Integer)
    change_type: Mapped[str] = mapped_column(sa.String(40))
    params: Mapped[dict[str, Any]] = mapped_column(sa.JSON)
    created_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    __table_args__ = (sa.UniqueConstraint("design_pk", "seq", name="uq_org_design_change_seq"),)
