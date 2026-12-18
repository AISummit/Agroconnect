"""Escrow request schemas."""
from __future__ import annotations

from pydantic import BaseModel, Field


class EscrowDecisionIn(BaseModel):
    note: str | None = Field(default=None, max_length=500, description="Reason or note recorded on the escrow audit trail")
