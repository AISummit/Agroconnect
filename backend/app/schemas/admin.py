"""Administration request contracts."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.constants import ALL_ROLES, VERIFICATION_STATUSES


class AdminUserUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=160)
    role: str | None = None
    state: str | None = Field(default=None, max_length=60)
    lga: str | None = Field(default=None, max_length=80)
    is_active: bool | None = None
    verification_status: str | None = None

    @field_validator("role")
    @classmethod
    def _role(cls, value: str | None) -> str | None:
        if value is not None and value not in ALL_ROLES:
            raise ValueError(f"unknown role '{value}'")
        return value

    @field_validator("verification_status")
    @classmethod
    def _verification(cls, value: str | None) -> str | None:
        if value is not None and value not in VERIFICATION_STATUSES:
            raise ValueError(f"unknown verification status '{value}'")
        return value


class SuspendRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class VerificationDecision(BaseModel):
    status: Literal["verified", "rejected", "pending"] = "verified"
    note: str | None = Field(default=None, max_length=1000)


class ListingModeration(BaseModel):
    decision: Literal["approve", "reject"]
    note: str | None = Field(default=None, max_length=1000)


class ConfigUpdate(BaseModel):
    value: Any
    description: str | None = Field(default=None, max_length=255)


class SupportTicketCreate(BaseModel):
    subject: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=3, max_length=8000)
    category: str = Field(default="general", max_length=60)
    priority: Literal["low", "normal", "high", "urgent"] = "normal"
    user_id: str | None = Field(default=None, description="Staff only: raise on behalf of a user")


class SupportTicketUpdate(BaseModel):
    status: Literal["open", "in_progress", "resolved", "closed"] | None = None
    priority: Literal["low", "normal", "high", "urgent"] | None = None
    assigned_to: str | None = None
    resolution: str | None = Field(default=None, max_length=4000)
