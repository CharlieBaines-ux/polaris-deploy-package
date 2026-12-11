from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.models.cost import COMPONENTS, RATE_TYPES

Ccy = Field(pattern="^[A-Z]{3}$")
RateType = Literal[RATE_TYPES]  # type: ignore[valid-type]
ComponentName = Literal[COMPONENTS]  # type: ignore[valid-type]


class FxRateInput(BaseModel):
    base_currency: str = Ccy
    quote_currency: str = Ccy
    rate_date: date
    rate_type: RateType
    rate: Decimal = Field(gt=0, max_digits=20, decimal_places=10)
    source: str = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def _distinct(self):
        if self.base_currency == self.quote_currency:
            raise ValueError("base and quote currency must differ")
        return self


class FxPolicyInput(BaseModel):
    rate_type: RateType
    max_age_days: int | None = Field(default=None, ge=0, le=3650)


class CostRuleInput(BaseModel):
    country: str
    entity: str | None = None
    component: ComponentName
    method: Literal["percent_of_base", "fixed_annual"]
    rate: Decimal | None = Field(default=None, ge=0, le=1)
    cap: Decimal | None = Field(default=None, gt=0)
    threshold: Decimal | None = Field(default=None, ge=0)
    fixed_amount: Decimal | None = Field(default=None, ge=0)
    currency_code: str | None = Field(default=None, pattern="^[A-Z]{3}$")
    fte_prorated: bool = True
    effective_from: date
    reason: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def _shape(self):
        if self.method == "percent_of_base" and self.rate is None:
            raise ValueError("rate is required for percent_of_base")
        if self.method == "fixed_annual" and (self.fixed_amount is None or not self.currency_code):
            raise ValueError("fixed_amount and currency_code are required for fixed_annual")
        return self


class CostComponentInput(BaseModel):
    component: ComponentName
    amount: Decimal = Field(ge=0)
    currency_code: str = Ccy
    fte_prorated: bool = True
    is_override: bool = False
    effective_from: date
    reason: str = Field(min_length=1, max_length=500)


class BonusActualInput(BaseModel):
    period: date
    amount: Decimal = Field(ge=0)
    currency_code: str = Ccy
