from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Period = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
Ccy = Field(pattern="^[A-Z]{3}$")
Code = Field(min_length=1, max_length=50)
Id = Annotated[str, StringConstraints(min_length=1, max_length=50)]
Ids = Field(min_length=1, max_length=5000)
Money = Field(ge=0, max_digits=14, decimal_places=2)
Fte = Field(gt=0, le=Decimal("1.5"), max_digits=4, decimal_places=3)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ScenarioCreate(_Strict):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    start_period: str = Period
    horizon_months: int = Field(ge=12, le=24)
    currency: str = Ccy
    confidential: bool = False


class ChangeIn(_Strict):
    change_type: str = Field(max_length=40)
    period: str = Period
    params: dict = Field(default_factory=dict)


class ParticipantsIn(_Strict):
    emails: list[Annotated[str, StringConstraints(max_length=254)]] = Field(max_length=100)


class Hire(_Strict):
    """A hypothetical person or position: costed with the live country/entity rules."""

    business_unit: str = Code
    division: str = Code
    department: str = Code
    country: str = Code
    legal_entity: str = Code
    job_title: str = Field(min_length=1, max_length=200)
    base_salary: Decimal = Money  # annual full-time-equivalent salary
    fte: Decimal = Fte
    currency_code: str = Ccy


class AddHeadcount(Hire):
    count: int = Field(ge=1, le=500)


class CreatePositions(Hire):
    count: int = Field(ge=1, le=500)


class RemoveEmployees(_Strict):
    employee_ids: list[Id] = Ids
    exit_cost: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)  # per person, one-off, only where the user supplies it (no formula assumed)
    exit_cost_currency: str | None = Field(default=None, pattern="^[A-Z]{3}$")

    @model_validator(mode="after")
    def _ccy(self):
        if self.exit_cost is not None and not self.exit_cost_currency:
            raise ValueError("exit_cost_currency is required with exit_cost")
        return self


class RemovePosition(_Strict):
    position_id: str = Code


class SalaryChange(_Strict):
    employee_ids: list[Id] = Ids
    pct: Decimal = Field(gt=-100, le=1000, max_digits=7, decimal_places=3)


class FteChange(_Strict):
    employee_id: str = Code
    fte: Decimal = Fte


class MoveOrg(_Strict):
    employee_ids: list[Id] = Ids
    business_unit: str = Code
    division: str = Code
    department: str = Code


class ChangeAllocation(_Strict):
    employee_ids: list[Id] = Ids
    country: str = Code
    legal_entity: str = Code


class ReduceContractorSpend(_Strict):
    engagement_id: str = Code
    pct: Decimal = Field(gt=0, le=100, max_digits=6, decimal_places=3)


class ReplaceExternal(Hire):
    engagement_id: str = Code


CHANGE_TYPES: dict[str, type[BaseModel]] = {
    "add_headcount": AddHeadcount, "create_positions": CreatePositions, "remove_employees": RemoveEmployees,
    "remove_position": RemovePosition, "salary_change": SalaryChange, "fte_change": FteChange,
    "move_org": MoveOrg, "change_allocation": ChangeAllocation,
    "reduce_contractor_spend": ReduceContractorSpend, "replace_external": ReplaceExternal,
}
ChangeType = Literal[tuple(CHANGE_TYPES)]  # type: ignore[valid-type]
