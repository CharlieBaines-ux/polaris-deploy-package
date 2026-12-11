import uuid
from datetime import date, datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.mixins import EffectiveDatedMixin, IdMixin

PROVIDER_CATEGORIES = ("consultancy", "outsourced_team", "managed_service", "specialist", "agency", "other")
WORKER_TYPES = ("contractor", "freelancer", "consultant", "interim_executive", "agency_temp")
# Cost classification (kept distinct from permanent employment cost)
ENGAGEMENT_TYPES = ("individual_contractor", "temp_agency_worker", "consultancy", "outsourced_team",
                    "external_provider")
ENGAGEMENT_STATUSES = ("draft", "pending_approval", "approved", "active", "ended", "terminated")
INDIVIDUAL_TYPES = frozenset({"individual_contractor", "temp_agency_worker"})


class ExternalProvider(IdMixin, Base):
    __tablename__ = "external_providers"
    provider_id: Mapped[str] = mapped_column(sa.String(50), unique=True, index=True)
    name: Mapped[str] = mapped_column(sa.String(200))
    category: Mapped[str] = mapped_column(sa.String(30))
    business_owner_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("employees.id"), nullable=True)
    slt_owner_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("employees.id"), nullable=True)
    legal_entity_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("legal_entities.id"), nullable=True)
    country_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("countries.id"), nullable=True)
    currency_code: Mapped[str] = mapped_column(sa.String(3))
    annual_contract_value: Mapped[Decimal | None] = mapped_column(sa.Numeric(16, 2), nullable=True)
    total_commitment: Mapped[Decimal | None] = mapped_column(sa.Numeric(16, 2), nullable=True)
    payment_terms: Mapped[str | None] = mapped_column(sa.String(100), nullable=True)
    contract_start: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    contract_end: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    renewal_date: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    notice_period_days: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    msa_reference: Mapped[str | None] = mapped_column(sa.String(200), nullable=True)
    sow_reference: Mapped[str | None] = mapped_column(sa.String(200), nullable=True)
    risk_rating: Mapped[str | None] = mapped_column(sa.String(10), nullable=True)  # low|medium|high
    performance_score: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)  # 1-5
    is_active: Mapped[bool] = mapped_column(sa.Boolean, default=True)


class Contractor(IdMixin, Base):
    __tablename__ = "contractors"
    contractor_id: Mapped[str] = mapped_column(sa.String(50), unique=True, index=True)
    name: Mapped[str] = mapped_column(sa.String(200))  # only personal datum held
    worker_type: Mapped[str] = mapped_column(sa.String(30))
    provider_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("external_providers.id"), nullable=True)
    is_active: Mapped[bool] = mapped_column(sa.Boolean, default=True)


class ExternalEngagement(IdMixin, Base):
    __tablename__ = "external_engagements"
    engagement_id: Mapped[str] = mapped_column(sa.String(50), unique=True, index=True)
    engagement_type: Mapped[str] = mapped_column(sa.String(30))
    contractor_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("contractors.id"), nullable=True)
    provider_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("external_providers.id"), nullable=True)
    hiring_manager_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("employees.id"), nullable=True)
    slt_owner_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("employees.id"), nullable=True)
    legal_entity_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("legal_entities.id"))
    country_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("countries.id"))
    work_location_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("work_locations.id"), nullable=True)
    start_date: Mapped[date] = mapped_column(sa.Date)
    notice_period_days: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    status: Mapped[str] = mapped_column(sa.String(20), default="draft")
    created_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    approved_tcv: Mapped[Decimal | None] = mapped_column(sa.Numeric(16, 2), nullable=True)
    approved_currency: Mapped[str | None] = mapped_column(sa.String(3), nullable=True)
    # IR35 or local equivalent
    classification_scheme: Mapped[str | None] = mapped_column(sa.String(50), nullable=True)
    classification_outcome: Mapped[str | None] = mapped_column(sa.String(20), nullable=True)
    classification_assessed_on: Mapped[date | None] = mapped_column(sa.Date, nullable=True)


class ExternalEngagementTerms(IdMixin, EffectiveDatedMixin, Base):
    """Commercial terms, versioned: rate changes and extensions never rewrite history."""

    __tablename__ = "external_engagement_terms"
    engagement_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("external_engagements.id"), index=True)
    rate_type: Mapped[str] = mapped_column(sa.String(10))  # daily | hourly | fixed
    rate: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(sa.String(3))
    expected_units: Mapped[Decimal | None] = mapped_column(sa.Numeric(10, 2), nullable=True)
    total_contract_value: Mapped[Decimal] = mapped_column(sa.Numeric(16, 2))
    end_date: Mapped[date] = mapped_column(sa.Date)
    renewal_date: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    po_reference: Mapped[str | None] = mapped_column(sa.String(100), nullable=True)
    contract_reference: Mapped[str | None] = mapped_column(sa.String(100), nullable=True)


class ExternalAllocation(IdMixin, EffectiveDatedMixin, Base):
    """One row per allocation line; a set is replaced atomically and must total 100%."""

    __tablename__ = "external_allocations"
    engagement_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("external_engagements.id"), index=True)
    business_unit_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("business_units.id"))
    division_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("divisions.id"))
    department_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("departments.id"))
    legal_entity_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("legal_entities.id"))
    country_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("countries.id"))
    cost_centre_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("cost_centres.id"))
    slt_member_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("employees.id"), nullable=True)
    exco_pk: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("employees.id"), nullable=True)
    percent: Mapped[Decimal] = mapped_column(sa.Numeric(7, 3))
    __table_args__ = (sa.CheckConstraint("percent > 0 AND percent <= 100", name="ck_alloc_pct"),)


class ExternalInvoice(IdMixin, Base):
    """Actual external expenditure (invoice reference per engagement)."""

    __tablename__ = "external_invoices"
    engagement_pk: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("external_engagements.id"), index=True)
    invoice_ref: Mapped[str] = mapped_column(sa.String(100))
    period: Mapped[date] = mapped_column(sa.Date)  # first day of the cost month
    amount: Mapped[Decimal] = mapped_column(sa.Numeric(16, 2))
    currency_code: Mapped[str] = mapped_column(sa.String(3))
    units: Mapped[Decimal | None] = mapped_column(sa.Numeric(10, 2), nullable=True)  # days/hours billed (utilisation)
    status: Mapped[str] = mapped_column(sa.String(10), default="received")  # received|approved|paid
    __table_args__ = (sa.UniqueConstraint("engagement_pk", "invoice_ref", name="uq_invoice_ref"),)
