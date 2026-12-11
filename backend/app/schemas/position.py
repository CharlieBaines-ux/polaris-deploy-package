from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field, model_validator

from app.schemas.employee import AssignmentInput


class BaselineInput(BaseModel):
    assignment: AssignmentInput
    approved_fte: Decimal = Field(gt=0, le=Decimal("1.5"))
    salary_min: Decimal | None = Field(default=None, ge=0)
    salary_max: Decimal | None = Field(default=None, ge=0)
    currency_code: str = Field(pattern="^[A-Z]{3}$")
    approved_cost: Decimal | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _range(self):
        if self.salary_min is not None and self.salary_max is not None and self.salary_min > self.salary_max:
            raise ValueError("salary_min must not exceed salary_max")
        return self


class PositionCreate(BaseModel):
    position_id: str = Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9_\-]+$")
    effective_from: date | None = None
    planned_start_date: date | None = None
    predecessor_position_id: str | None = None
    baseline: BaselineInput


class BaselineChange(BaseModel):
    effective_from: date
    reason: str = Field(min_length=1, max_length=500)  # baseline changes must be justified
    baseline: BaselineInput


class StatusChange(BaseModel):
    status: str = Field(pattern="^(frozen|closed|approved)$")
    reason: str | None = Field(default=None, max_length=500)


class OccupyInput(BaseModel):
    employee_id: str
    effective_from: date
    fte: Decimal = Field(gt=0, le=Decimal("1.5"))
    authorised_exception: bool = False
    reason: str | None = Field(default=None, max_length=500)


class VacateInput(BaseModel):
    employee_id: str
    effective_to: date  # exclusive: first day the seat is no longer occupied
