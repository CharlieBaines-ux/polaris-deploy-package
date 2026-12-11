"""Organisation design proposal inputs (spec 16.3). Structural changes only: no pay, no live writes."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Code = Annotated[str, Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9_\-]+$")]
Name = Annotated[str, Field(min_length=1, max_length=200)]
EmployeeId = Annotated[str, Field(min_length=1, max_length=50)]
Level = Literal["business_unit", "division", "department"]
MovableLevel = Literal["division", "department"]
MAX_POSITIONS_PER_CHANGE = 500


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProposalCreate(_Strict):
    name: Name
    description: str = Field(default="", max_length=2000)


class AddUnit(_Strict):
    change_type: Literal["add_unit"]
    level: Level
    code: Code
    name: Name
    parent_code: Code | None = None


class RenameUnit(_Strict):
    change_type: Literal["rename_unit"]
    level: Level
    code: Code
    name: Name


class MoveUnit(_Strict):
    change_type: Literal["move_unit"]
    level: Level  # checked in the service so the message can say why a business unit cannot move
    code: Code
    parent_code: Code


class MergeUnit(_Strict):
    change_type: Literal["merge_unit"]
    level: Level
    code: Code
    into_code: Code


class RemoveUnit(_Strict):
    change_type: Literal["remove_unit"]
    level: Level
    code: Code


class MovePositions(_Strict):
    change_type: Literal["move_positions"]
    position_ids: list[Annotated[str, Field(min_length=1, max_length=50)]] = Field(
        min_length=1, max_length=MAX_POSITIONS_PER_CHANGE)
    department_code: Code


class SetOwner(_Strict):
    change_type: Literal["set_owner"]
    level: Level
    code: Code
    slt_member_id: EmployeeId | None = None
    exco_id: EmployeeId | None = None

    @model_validator(mode="after")
    def _one(self) -> "SetOwner":
        if not (self.slt_member_id or self.exco_id):
            raise ValueError("Give an SLT member, an ExCo member or both")
        return self


ChangeIn = Annotated[AddUnit | RenameUnit | MoveUnit | MergeUnit | RemoveUnit | MovePositions | SetOwner,
                     Field(discriminator="change_type")]
CHANGE_TYPES = ("add_unit", "rename_unit", "move_unit", "merge_unit", "remove_unit", "move_positions", "set_owner")
