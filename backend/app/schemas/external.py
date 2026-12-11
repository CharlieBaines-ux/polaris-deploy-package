from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.models.external import ENGAGEMENT_TYPES, PROVIDER_CATEGORIES, WORKER_TYPES

Code = Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9_\-]+$")
Ccy = Field(pattern="^[A-Z]{3}$")
Category = Literal[PROVIDER_CATEGORIES]  # type: ignore[valid-type]
WorkerType = Literal[WORKER_TYPES]  # type: ignore[valid-type]
EngType = Literal[ENGAGEMENT_TYPES]  # type: ignore[valid-type]


class ProviderInput(BaseModel):
    provider_id: str = Code
    name: str = Field(min_length=1, max_length=200)
    category: Category
    business_owner_employee_id: str | None = None
    slt_owner_employee_id: str | None = None
    legal_entity: str | None = None
    country: str | None = None
    currency_code: str = Ccy
    annual_contract_value: Decimal | None = Field(default=None, ge=0)
    total_commitment: Decimal | None = Field(default=None, ge=0)
    payment_terms: str | None = Field(default=None, max_length=100)
    contract_start: date | None = None
    contract_end: date | None = None
    renewal_date: date | None = None
    notice_period_days: int | None = Field(default=None, ge=0, le=3650)
    msa_reference: str | None = Field(default=None, max_length=200)
    sow_reference: str | None = Field(default=None, max_length=200)
    risk_rating: Literal["low", "medium", "high"] | None = None
    performance_score: int | None = Field(default=None, ge=1, le=5)

    @model_validator(mode="after")
    def _dates(self):
        if self.contract_start and self.contract_end and self.contract_end < self.contract_start:
            raise ValueError("contract_end precedes contract_start")
        return self


class ContractorInput(BaseModel):
    contractor_id: str = Code
    name: str = Field(min_length=1, max_length=200)
    worker_type: WorkerType
    provider_id: str | None = None


class TermsInput(BaseModel):
    rate_type: Literal["daily", "hourly", "fixed"]
    rate: Decimal = Field(gt=0)
    currency_code: str = Ccy
    expected_units: Decimal | None = Field(default=None, gt=0)
    total_contract_value: Decimal | None = Field(default=None, gt=0)
    end_date: date
    renewal_date: date | None = None
    po_reference: str | None = Field(default=None, max_length=100)
    contract_reference: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def _tcv(self):
        if self.total_contract_value is None and self.rate_type != "fixed" and self.expected_units is None:
            raise ValueError("provide total_contract_value or expected_units")
        if self.total_contract_value is None and self.rate_type == "fixed":
            raise ValueError("fixed-price terms need total_contract_value")
        return self


class EngagementCreate(BaseModel):
    engagement_id: str = Code
    engagement_type: EngType
    contractor_id: str | None = None
    provider_id: str | None = None
    hiring_manager_employee_id: str | None = None
    slt_owner_employee_id: str | None = None
    legal_entity: str
    country: str
    work_location: str | None = None
    start_date: date
    notice_period_days: int | None = Field(default=None, ge=0, le=3650)
    classification_scheme: str | None = Field(default=None, max_length=50)
    classification_outcome: Literal["inside", "outside", "not_applicable", "undetermined"] | None = None
    classification_assessed_on: date | None = None
    terms: TermsInput

    @model_validator(mode="after")
    def _shape(self):
        if bool(self.contractor_id) == bool(self.provider_id):
            raise ValueError("exactly one of contractor_id or provider_id is required")
        indiv = self.engagement_type in ("individual_contractor", "temp_agency_worker")
        if indiv and not self.contractor_id:
            raise ValueError(f"{self.engagement_type} engagements need a contractor_id")
        if not indiv and not self.provider_id:
            raise ValueError(f"{self.engagement_type} engagements need a provider_id")
        if self.terms.end_date <= self.start_date:
            raise ValueError("end_date must be after start_date")
        return self


class TermsChange(BaseModel):
    effective_from: date
    reason: str = Field(min_length=1, max_length=500)
    terms: TermsInput


class AllocationLine(BaseModel):
    business_unit: str
    division: str
    department: str
    legal_entity: str
    country: str
    cost_centre: str
    slt_member_employee_id: str | None = None
    exco_employee_id: str | None = None
    percent: Decimal = Field(gt=0, le=100)


class AllocationSet(BaseModel):
    effective_from: date
    lines: list[AllocationLine] = Field(min_length=1, max_length=50)


class InvoiceInput(BaseModel):
    invoice_ref: str = Field(min_length=1, max_length=100)
    period: date
    amount: Decimal = Field(gt=0)
    currency_code: str = Ccy
    units: Decimal | None = Field(default=None, ge=0)
    status: Literal["received", "approved", "paid"] = "received"


class EndInput(BaseModel):
    outcome: Literal["ended", "terminated"] = "ended"
    reason: str | None = Field(default=None, max_length=500)
