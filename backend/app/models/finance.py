import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.mixins import IdMixin

CATEGORIES = ("employee_cost", "external_cost", "recruitment_cost", "other")
BUDGET_STATUSES = ("draft", "pending_approval", "approved", "superseded", "rejected", "cancelled")


class FinancialYear(IdMixin, Base):
    """Defined by Finance (spec 24: financial year and budget model are business inputs, never assumed)."""

    __tablename__ = "financial_years"
    label: Mapped[str] = mapped_column(sa.String(30), unique=True)
    start_date: Mapped[date] = mapped_column(sa.Date)
    end_date: Mapped[date] = mapped_column(sa.Date)  # exclusive: 12 monthly periods from start_date
    created_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)


class _Dims:
    """Organisation dimensions shared by budget lines and actuals."""

    business_unit_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("business_units.id"))
    division_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("divisions.id"), nullable=True)
    department_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("departments.id"), nullable=True)
    legal_entity_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("legal_entities.id"), nullable=True)
    country_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("countries.id"), nullable=True)
    cost_centre_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("cost_centres.id"), nullable=True)
    slt_member_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("employees.id"), nullable=True)
    exco_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("employees.id"), nullable=True)
    period: Mapped[str] = mapped_column(sa.String(7), index=True)  # YYYY-MM
    category: Mapped[str] = mapped_column(sa.String(20))
    currency_code: Mapped[str] = mapped_column(sa.String(3))
    amount: Mapped[Decimal] = mapped_column(sa.Numeric(16, 2))
    line_key: Mapped[str] = mapped_column(sa.String(400))  # period|category|dimension ids: uniqueness within a set


class Budget(IdMixin, Base):
    """A version of the annual budget. Approved versions are immutable; a new version supersedes them."""

    __tablename__ = "budgets"
    budget_ref: Mapped[str] = mapped_column(sa.String(60), unique=True, index=True)
    year_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("financial_years.id"), index=True)
    version: Mapped[int] = mapped_column(sa.Integer)
    status: Mapped[str] = mapped_column(sa.String(20), default="draft")
    created_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    contributors: Mapped[list[str]] = mapped_column(sa.JSON, default=list)  # everyone who wrote lines: none may approve
    approved_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    __table_args__ = (
        sa.UniqueConstraint("year_pk", "version", name="uq_budget_version"),
        # at most one open (draft / pending) version per year, enforced by the database, not just the service
        sa.Index("uq_budget_one_open", "year_pk", unique=True,
                 sqlite_where=sa.text("status IN ('draft', 'pending_approval')"),
                 postgresql_where=sa.text("status IN ('draft', 'pending_approval')")),
    )


class BudgetLine(_Dims, IdMixin, Base):
    __tablename__ = "budget_lines"
    budget_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("budgets.id"), index=True)
    __table_args__ = (sa.UniqueConstraint("budget_pk", "line_key", name="uq_budget_line"),)


class ActualCost(_Dims, IdMixin, Base):
    __tablename__ = "actual_costs"
    source: Mapped[str] = mapped_column(sa.String(100), default="api")
    created_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    __table_args__ = (sa.UniqueConstraint("line_key", name="uq_actual_line"),)


class ForecastVersion(IdMixin, Base):
    """A saved, reproducible forecast run. The inputs (assumptions) are kept with the results."""

    __tablename__ = "forecast_versions"
    forecast_ref: Mapped[str] = mapped_column(sa.String(30), unique=True, index=True)
    start_period: Mapped[str] = mapped_column(sa.String(7))
    horizon_months: Mapped[int] = mapped_column(sa.Integer)
    currency_code: Mapped[str] = mapped_column(sa.String(3))
    assumptions: Mapped[dict[str, Any]] = mapped_column(sa.JSON)
    warnings: Mapped[list[str]] = mapped_column(sa.JSON)
    headcount: Mapped[list[int]] = mapped_column(sa.JSON)
    planned_headcount: Mapped[list[int]] = mapped_column(sa.JSON)
    fx_notes: Mapped[list[str]] = mapped_column(sa.JSON)
    created_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)


class ForecastPeriod(IdMixin, Base):
    __tablename__ = "forecast_periods"
    forecast_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("forecast_versions.id"), index=True)
    period: Mapped[str] = mapped_column(sa.String(7))
    business_unit_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("business_units.id"))
    category: Mapped[str] = mapped_column(sa.String(20))
    source: Mapped[str] = mapped_column(sa.String(20))  # active | starter | vacancy | external
    amount: Mapped[Decimal] = mapped_column(sa.Numeric(16, 2))


class PayrollCostRecord(IdMixin, Base):
    """Finance's actual monthly cost per employee (base pay plus on-top costs), keyed by the HR employee id.

    Stored by employee_id text (not a foreign key) so unknown ids are kept and flagged, never dropped.
    Create-only: a month is never overwritten.
    """

    __tablename__ = "payroll_cost_records"
    employee_id: Mapped[str] = mapped_column(sa.String(50), index=True)
    period: Mapped[date] = mapped_column(sa.Date, index=True)  # first day of the month
    currency_code: Mapped[str] = mapped_column(sa.String(3))
    base_pay: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))
    employer_social_security: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))
    employer_pension: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))
    bonus: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))
    benefits: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))
    other_allowances: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))
    other_employment_costs: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))
    total_cost: Mapped[Decimal] = mapped_column(sa.Numeric(15, 2))
    source: Mapped[str] = mapped_column(sa.String(100))
    uploaded_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    __table_args__ = (sa.UniqueConstraint("employee_id", "period", name="uq_payroll_employee_period"),)
