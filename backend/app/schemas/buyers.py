"""Buyer profile and analytics schemas."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.auth import PublicUserOut, UserPublic


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class BuyerProfileIn(BaseModel):
    user_id: str | None = Field(default=None, description="Staff only: create the profile for another buyer")
    business_name: str | None = Field(default=None, max_length=160)
    business_type: str = Field(default="retailer", max_length=60)
    registration_number: str | None = Field(default=None, max_length=80)
    state: str = Field(default="Kwara", max_length=60)
    lga: str | None = Field(default=None, max_length=80)
    delivery_address: str | None = Field(default=None, max_length=255)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    credit_terms: str | None = Field(default=None, max_length=80)
    monthly_volume_kg: float | None = Field(default=None, ge=0)


class BuyerProfileUpdate(BaseModel):
    business_name: str | None = Field(default=None, max_length=160)
    business_type: str | None = Field(default=None, max_length=60)
    registration_number: str | None = Field(default=None, max_length=80)
    state: str | None = Field(default=None, max_length=60)
    lga: str | None = Field(default=None, max_length=80)
    delivery_address: str | None = Field(default=None, max_length=255)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    credit_terms: str | None = Field(default=None, max_length=80)
    monthly_volume_kg: float | None = Field(default=None, ge=0)


class BuyerProfileOut(ORMModel):
    id: str
    user_id: str
    business_name: str
    business_type: str
    registration_number: str | None = None
    state: str
    lga: str | None = None
    delivery_address: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    verification_status: str
    verified_by: str | None = None
    verified_at: datetime | None = None
    reliability_score: float
    credit_terms: str | None = None
    monthly_volume_kg: float | None = None
    created_at: datetime | None = None
    user: UserPublic | PublicUserOut | None = None


class BuyerAnalyticsOut(BaseModel):
    buyer_id: str
    open_demands: int
    demands_total: int
    demand_quantity_kg: float
    fulfilled_quantity_kg: float
    orders_total: int
    orders_completed: int
    spend_ngn: float
    spend_completed_ngn: float
    quotes_total: int
    verified: bool
    sources: dict[str, str]
    is_estimate: bool = False
    extra: dict[str, Any] = Field(default_factory=dict)
