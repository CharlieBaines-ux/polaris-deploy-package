from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator

CurrencyCode = Field(min_length=3, max_length=3, pattern="^[A-Z]{3}$")


class AssignmentInput(BaseModel):
    business_unit: str
    division: str
    department: str
    legal_entity: str
    country: str
    work_location: str
    cost_centre: str
    job_title: str = Field(min_length=1, max_length=200)
    grade: str = Field(min_length=1, max_length=30)
    manager_employee_id: str | None = None
    slt_member_employee_id: str | None = None
    exco_employee_id: str | None = None
    position_id: str | None = None


class CompensationInput(BaseModel):
    base_salary: Decimal = Field(gt=0)
    currency_code: str = CurrencyCode


class EmployeeCreate(BaseModel):
    employee_id: str = Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9_\-]+$")
    start_date: date
    continuous_service_date: date | None = None
    contract_type: Literal["permanent", "fixed_term"]
    working_pattern: Literal["full_time", "part_time"]
    fte: Decimal = Field(gt=0, le=Decimal("1.5"))
    assignment: AssignmentInput
    compensation: CompensationInput | None = None

    @field_validator("continuous_service_date")
    @classmethod
    def _csd_default(cls, v):
        return v


class AssignmentChange(BaseModel):
    effective_from: date
    reason: str | None = Field(default=None, max_length=500)
    assignment: AssignmentInput


class CapacityChange(BaseModel):
    effective_from: date
    reason: str | None = Field(default=None, max_length=500)
    fte: Decimal = Field(gt=0, le=Decimal("1.5"))


class CompensationChange(BaseModel):
    effective_from: date
    reason: str | None = Field(default=None, max_length=500)
    compensation: CompensationInput


class NoticeInput(BaseModel):
    expected_leave_date: date


class LeaverInput(BaseModel):
    actual_last_working_date: date
    position_outcome: Literal["vacant", "frozen", "closed"] = "vacant"
    outcome_reason: str | None = Field(default=None, max_length=500)
    replacement_request: bool = False
