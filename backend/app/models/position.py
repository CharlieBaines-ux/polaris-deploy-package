import uuid
from datetime import date
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.mixins import EffectiveDatedMixin, IdMixin

POSITION_STATUSES = ("proposed", "pending_approval", "approved", "frozen", "closed")


class Position(IdMixin, Base):
    """Identity + lifecycle status. Survives its occupant leaving (vacancy != deleted employee)."""

    __tablename__ = "positions"
    position_id: Mapped[str] = mapped_column(sa.String(50), unique=True, index=True)
    status: Mapped[str] = mapped_column(sa.String(20), default="proposed")
    approval_date: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    planned_start_date: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    predecessor_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("positions.id"), nullable=True)


class PositionBaseline(IdMixin, EffectiveDatedMixin, Base):
    """Approved baseline, versioned. Edits create a new version; the old one is never rewritten."""

    __tablename__ = "position_baselines"
    position_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("positions.id"), index=True)
    business_unit_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("business_units.id"))
    division_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("divisions.id"))
    department_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("departments.id"))
    manager_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("employees.id"), nullable=True)
    slt_member_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("employees.id"), nullable=True)
    exco_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("employees.id"), nullable=True)
    legal_entity_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("legal_entities.id"))
    country_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("countries.id"))
    work_location_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("work_locations.id"))
    cost_centre_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("cost_centres.id"))
    job_title: Mapped[str] = mapped_column(sa.String(200))
    grade: Mapped[str] = mapped_column(sa.String(30))
    approved_fte: Mapped[Decimal] = mapped_column(sa.Numeric(4, 3))
    salary_min: Mapped[Decimal | None] = mapped_column(sa.Numeric(14, 2), nullable=True)
    salary_max: Mapped[Decimal | None] = mapped_column(sa.Numeric(14, 2), nullable=True)
    currency_code: Mapped[str] = mapped_column(sa.String(3))
    approved_cost: Mapped[Decimal | None] = mapped_column(sa.Numeric(14, 2), nullable=True)
    __table_args__ = (sa.CheckConstraint("approved_fte > 0", name="ck_pos_fte"),)


class PositionOccupant(IdMixin, EffectiveDatedMixin, Base):
    __tablename__ = "position_occupants"
    position_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("positions.id"), index=True)
    employee_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("employees.id"), index=True)
    fte: Mapped[Decimal] = mapped_column(sa.Numeric(4, 3))
    authorised_exception: Mapped[bool] = mapped_column(sa.Boolean, default=False)


class ImportJob(IdMixin, Base):
    __tablename__ = "import_jobs"
    import_type: Mapped[str] = mapped_column(sa.String(40))
    filename: Mapped[str] = mapped_column(sa.String(255))
    status: Mapped[str] = mapped_column(sa.String(20))  # previewed | committed | failed
    row_count: Mapped[int] = mapped_column(sa.Integer)
    error_count: Mapped[int] = mapped_column(sa.Integer)
    errors: Mapped[list] = mapped_column(sa.JSON)
    payload: Mapped[list] = mapped_column(sa.JSON)  # validated rows awaiting commit
    uploaded_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
