from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


class OfferTerms(BaseModel):
    proposed_salary: Decimal = Field(gt=0)  # annual full-time-equivalent
    final_salary: Decimal | None = Field(default=None, gt=0)  # agreed salary; overrides proposed_salary when set
    currency_code: str = Field(pattern="^[A-Z]{3}$")
    bonus_target: Decimal = Field(default=Decimal(0), ge=0)
    commission: Decimal = Field(default=Decimal(0), ge=0)
    benefits_cost: Decimal = Field(default=Decimal(0), ge=0)
    allowances: Decimal = Field(default=Decimal(0), ge=0)
    sign_on_bonus: Decimal = Field(default=Decimal(0), ge=0)
    equity_value: Decimal = Field(default=Decimal(0), ge=0)
    contract_type: Literal["permanent", "fixed_term"]
    start_date: date
    justification: str | None = Field(default=None, max_length=1000)


class VacancyOffer(OfferTerms):
    """An offer raised straight from a vacancy: the person's name is entered here, at the last stage."""
    candidate_name: str = Field(min_length=1, max_length=200)


class OfferCreate(OfferTerms):
    position_id: str
    candidate_ref: str = Field(min_length=1, max_length=100)
    candidate_name: str = Field(min_length=1, max_length=200)
    hiring_manager_employee_id: str | None = None
    slt_owner_employee_id: str | None = None


class OfferUpdate(OfferTerms):
    reason: str = Field(min_length=1, max_length=500)  # why the terms changed
