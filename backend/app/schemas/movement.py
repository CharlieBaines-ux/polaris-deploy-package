from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field


class MovementCreate(BaseModel):
    employee_id: str = Field(min_length=1, max_length=50)
    kind: Literal["assignment", "capacity", "compensation"]
    effective_from: date
    reason: str = Field(min_length=1, max_length=500)
    change: dict[str, Any]
