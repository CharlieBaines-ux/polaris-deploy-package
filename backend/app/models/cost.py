import uuid
from datetime import date, datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.mixins import EffectiveDatedMixin, IdMixin

COMPONENTS = ("employer_social_security", "employer_pension", "target_bonus", "benefits_total",
              "other_allowances", "other_employment_costs")
STATUTORY = frozenset({"employer_social_security", "employer_pension"})
RATE_TYPES = ("monthly_average", "period_end", "spot")


class FxRate(IdMixin, Base):
    """1 base = rate quote. Immutable: a wrong rate is superseded by policy/process, never edited."""

    __tablename__ = "fx_rates"
    base_currency: Mapped[str] = mapped_column(sa.String(3))
    quote_currency: Mapped[str] = mapped_column(sa.String(3))
    rate_date: Mapped[date] = mapped_column(sa.Date)
    rate_type: Mapped[str] = mapped_column(sa.String(20))
    rate: Mapped[Decimal] = mapped_column(sa.Numeric(20, 10))
    source: Mapped[str] = mapped_column(sa.String(100))
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, nullable=True)
    __table_args__ = (
        sa.UniqueConstraint("base_currency", "quote_currency", "rate_date", "rate_type", name="uq_fx_rate"),
        sa.CheckConstraint("rate > 0", name="ck_fx_positive"),
        sa.Index("ix_fx_lookup", "base_currency", "quote_currency", "rate_type", "rate_date"),
    )


class FxPolicy(IdMixin, Base):
    """Which rate type each report type uses. Finance configures; nothing is assumed."""

    __tablename__ = "fx_policies"
    report_type: Mapped[str] = mapped_column(sa.String(40), unique=True)
    rate_type: Mapped[str] = mapped_column(sa.String(20))
    max_age_days: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)


class CostRule(IdMixin, EffectiveDatedMixin, Base):
    """Country/entity statutory & default cost rule, effective-dated and versioned."""

    __tablename__ = "cost_rules"
    rule_key: Mapped[str] = mapped_column(sa.String(120), index=True)  # "GB|employer_pension" or "GB/E-UK|..."
    country_code: Mapped[str] = mapped_column(sa.String(50))
    entity_code: Mapped[str | None] = mapped_column(sa.String(50), nullable=True)
    component: Mapped[str] = mapped_column(sa.String(40))
    method: Mapped[str] = mapped_column(sa.String(20))  # percent_of_base | fixed_annual
    rate: Mapped[Decimal | None] = mapped_column(sa.Numeric(9, 6), nullable=True)
    cap: Mapped[Decimal | None] = mapped_column(sa.Numeric(14, 2), nullable=True)
    threshold: Mapped[Decimal | None] = mapped_column(sa.Numeric(14, 2), nullable=True)
    fixed_amount: Mapped[Decimal | None] = mapped_column(sa.Numeric(14, 2), nullable=True)
    currency_code: Mapped[str | None] = mapped_column(sa.String(3), nullable=True)
    fte_prorated: Mapped[bool] = mapped_column(sa.Boolean, default=True)
    rule_version: Mapped[int] = mapped_column(sa.Integer)
    created_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, nullable=True)
    validated_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, nullable=True)
    validated_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)


class EmployeeCostComponent(IdMixin, EffectiveDatedMixin, Base):
    """Per-employee amounts (bonus target, benefits, allowances...) or approved overrides of a rule."""

    __tablename__ = "employee_cost_components"
    component_key: Mapped[str] = mapped_column(sa.String(100), index=True)  # "<employee uuid>|<component>"
    employee_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("employees.id"), index=True)
    component: Mapped[str] = mapped_column(sa.String(40))
    amount: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))  # annual
    currency_code: Mapped[str] = mapped_column(sa.String(3))
    fte_prorated: Mapped[bool] = mapped_column(sa.Boolean, default=True)
    is_override: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    set_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, nullable=True)


class EmployeeBonusActual(IdMixin, Base):
    """Bonus actually paid, per period. Never mixed into target-bonus based planned cost."""

    __tablename__ = "employee_bonus_actuals"
    employee_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("employees.id"), index=True)
    period: Mapped[date] = mapped_column(sa.Date)  # first day of the paid month
    amount: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(sa.String(3))
    __table_args__ = (sa.UniqueConstraint("employee_pk", "period", name="uq_bonus_period"),)
