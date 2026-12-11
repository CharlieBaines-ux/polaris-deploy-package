from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

Category = Literal["employee_cost", "external_cost", "recruitment_cost", "other"]


class YearCreate(BaseModel):
    label: str = Field(min_length=1, max_length=30, pattern=r"^[A-Za-z0-9_\-]+$")
    start_date: date  # first day of the year's first monthly period; the year runs 12 months


class BudgetCreate(BaseModel):
    year_label: str


class LineInput(BaseModel):
    period: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    category: Category
    business_unit: str
    division: str | None = None
    department: str | None = None
    legal_entity: str | None = None
    country: str | None = None
    cost_centre: str | None = None
    slt_member_employee_id: str | None = None
    exco_employee_id: str | None = None
    currency_code: str = Field(pattern="^[A-Z]{3}$")
    amount: Decimal = Field(ge=0, max_digits=16, decimal_places=2)


class LineSet(BaseModel):
    lines: list[LineInput] = Field(max_length=20000)


class ActualsIn(BaseModel):
    rows: list[LineInput] = Field(min_length=1, max_length=20000)
    source: str = Field(default="api", max_length=100)


class ForecastCreate(BaseModel):
    horizon_months: int
    start: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    currency: str = Field(pattern="^[A-Z]{3}$")
    assumptions: dict[str, Any] = Field(default_factory=dict)
