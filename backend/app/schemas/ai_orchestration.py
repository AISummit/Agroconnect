"""Pydantic input contracts for the AI orchestration endpoints.

Kept in a dedicated module (``app/schemas/ai_orchestration.py``) because a
concurrent worker owns ``app/schemas/ai.py`` for a different orchestrator draft;
this module is the one the live ``/ai`` router validates against.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

Decision = Literal["approve", "reject", "modify", "escalate", "pause"]


class AiTaskCreate(BaseModel):
    message: str = Field(min_length=1, max_length=4000,
                         description="The farmer/buyer/agent message the orchestrator must act on")
    intent: str | None = Field(default=None, max_length=60,
                               description="Optional intent override; otherwise the provider classifies")
    channel: str = Field(default="web", pattern="^(web|whatsapp|voice|sms|api)$")
    context: dict[str, Any] = Field(default_factory=dict,
                                    description="listing_id, crop_name, state, quantity, image_url ...")
    instructions: list[str] = Field(default_factory=list, max_length=20)
    is_demo: bool = False


class TaskActionRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class InstructionRequest(BaseModel):
    instruction: str = Field(min_length=2, max_length=1000)
    scope: Literal["task", "approval"] = "task"


class FeedbackRequest(BaseModel):
    correct: bool | None = None
    rating: int | None = Field(default=None, ge=1, le=5)
    comment: str | None = Field(default=None, max_length=2000)
    expected: str | None = Field(default=None, max_length=2000)


class ApprovalDecisionRequest(BaseModel):
    decision: Decision
    note: str | None = Field(default=None, max_length=2000)
    modifications: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "For decision=modify: {'allocations': [{'demand_id': ..., 'quantity': ..., 'unit_price': ...}], "
            "'unit_price': ..., 'drop_demand_ids': [...]}"
        ),
    )
