from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class SalaryRange(BaseModel):
    proposed_salary_min: Decimal | None = Field(default=None, gt=0, le=Decimal("999999999999.99"))
    proposed_salary_max: Decimal | None = Field(default=None, gt=0, le=Decimal("999999999999.99"))

    @model_validator(mode="after")
    def _ordered(self):
        lo, hi = self.proposed_salary_min, self.proposed_salary_max
        if (lo is None) != (hi is None):
            raise ValueError("Give both proposed_salary_min and proposed_salary_max, or neither")
        if lo is not None and lo > hi:
            raise ValueError("proposed_salary_min must not exceed proposed_salary_max")
        return self


class VacancyCreate(SalaryRange):
    position_id: str
    fte: Decimal = Field(gt=0, le=Decimal("1.5"))
    target_start_date: date | None = None
    hiring_manager_employee_id: str | None = None
    slt_owner_employee_id: str | None = None
    agency: str | None = Field(default=None, max_length=200)


class Reason(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class CandidateCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    source: str | None = Field(default=None, max_length=100)


class StageChange(BaseModel):
    stage: Literal["interview", "preferred", "rejected", "withdrawn"]
    reason: str | None = Field(default=None, max_length=500)


class CostCreate(BaseModel):
    kind: Literal["agency_fee", "advertising", "assessment", "relocation", "other"]
    amount: Decimal = Field(gt=0)
    currency_code: str = Field(pattern="^[A-Z]{3}$")
    incurred_on: date
    reference: str | None = Field(default=None, max_length=100)


class Acceptance(BaseModel):
    accepted_on: date | None = None
    acceptance_ref: str = Field(min_length=1, max_length=200)  # evidence the candidate accepted


class EmployeeIdAssign(BaseModel):
    employee_id: str = Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9_\-]+$")


class Commence(BaseModel):
    actual_start_date: date
    fte: Decimal = Field(gt=0, le=Decimal("1.5"))
    working_pattern: Literal["full_time", "part_time"]
