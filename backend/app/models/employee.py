import uuid
from datetime import date
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.mixins import EffectiveDatedMixin, IdMixin


class Employee(IdMixin, Base):
    """Stable identity only. Everything that changes over time lives in effective-dated tables."""

    __tablename__ = "employees"
    employee_id: Mapped[str] = mapped_column(sa.String(50), unique=True, index=True)


class EmploymentRecord(IdMixin, Base):
    __tablename__ = "employment_records"
    employee_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("employees.id"), unique=True)
    start_date: Mapped[date] = mapped_column(sa.Date)
    continuous_service_date: Mapped[date] = mapped_column(sa.Date)
    contract_type: Mapped[str] = mapped_column(sa.String(20))  # permanent | fixed_term
    working_pattern: Mapped[str] = mapped_column(sa.String(20))  # full_time | part_time
    lifecycle_status: Mapped[str] = mapped_column(sa.String(20), default="active")
    expected_leave_date: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    actual_last_working_date: Mapped[date | None] = mapped_column(sa.Date, nullable=True)


class EmployeeAssignment(IdMixin, EffectiveDatedMixin, Base):
    __tablename__ = "employee_assignments"
    employee_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("employees.id"), index=True)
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
    position_id: Mapped[str | None] = mapped_column(sa.String(50), nullable=True)  # Phase 3 FK


class EmployeeCapacity(IdMixin, EffectiveDatedMixin, Base):
    __tablename__ = "employee_capacity"
    employee_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("employees.id"), index=True)
    fte: Mapped[Decimal] = mapped_column(sa.Numeric(4, 3))
    __table_args__ = (sa.CheckConstraint("fte > 0 AND fte <= 1.5", name="ck_fte_range"),)


class EmployeeCompensation(IdMixin, EffectiveDatedMixin, Base):
    __tablename__ = "employee_compensation"
    employee_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("employees.id"), index=True)
    base_salary: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(sa.String(3))  # original payroll currency, never converted in place
