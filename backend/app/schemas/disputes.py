"""Dispute request contracts."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class DisputeCreate(BaseModel):
    order_id: str
    reason: str = Field(min_length=3, max_length=120)
    description: str | None = Field(default=None, max_length=4000)
    against_id: str | None = Field(default=None, description="Counterparty user id; resolved from the order when omitted")
    evidence: list[dict] = Field(default_factory=list, max_length=20)


class DisputeReview(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


class DisputeResolve(BaseModel):
    outcome: Literal["resolved", "rejected", "refunded", "cancelled"] = "resolved"
    resolution: str = Field(min_length=3, max_length=4000)
