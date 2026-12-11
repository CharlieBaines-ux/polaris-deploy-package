from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, EmailStr, Field


class StepDef(BaseModel):
    step_key: str = Field(pattern=r"^[a-z0-9_]{1,50}$")
    name: str = Field(min_length=1, max_length=200)
    approver_role: Literal["manager", "slt", "hr", "finance", "exco"]
    condition: dict[str, Any] | None = None


class PolicyInput(BaseModel):
    steps: list[StepDef] = Field(min_length=1, max_length=20)
    distinct_approvers: bool = True
    sla_hours: int = Field(default=48, ge=1, le=24 * 30)


class RequestCreate(BaseModel):
    request_type: Literal["headcount", "external_engagement", "offer", "movement", "budget", "position_status"]
    subject_id: str = Field(min_length=1, max_length=100)
    comment: str | None = Field(default=None, max_length=1000)
    payload: dict[str, Any] | None = None  # headcount change: the proposed BaselineChange


class Decide(BaseModel):
    decision: Literal["approve", "reject", "return"]
    comment: str | None = Field(default=None, max_length=1000)


class Comment(BaseModel):
    comment: str | None = Field(default=None, max_length=1000)
    payload: dict[str, Any] | None = None


class DelegationInput(BaseModel):
    delegate_email: EmailStr
    valid_from: date
    valid_to: date
    reason: str | None = Field(default=None, max_length=300)
