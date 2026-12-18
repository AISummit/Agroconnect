"""Farmer, cooperative, farm and planting-record schemas."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.auth import PublicUserOut, UserPublic


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class FarmerProfileIn(BaseModel):
    user_id: str | None = Field(default=None, description="Staff only: create the profile for another farmer")
    cooperative_id: str | None = None
    farm_size_ha: float | None = Field(default=None, ge=0, le=100000)
    primary_crops: list[str] = Field(default_factory=list)
    years_experience: int | None = Field(default=None, ge=0, le=100)
    bank_name: str | None = Field(default=None, max_length=80)
    account_number: str | None = Field(default=None, max_length=32)
    notes: str | None = None


class FarmerProfileUpdate(BaseModel):
    cooperative_id: str | None = None
    farm_size_ha: float | None = Field(default=None, ge=0)
    primary_crops: list[str] | None = None
    years_experience: int | None = Field(default=None, ge=0, le=100)
    bank_name: str | None = Field(default=None, max_length=80)
    account_number: str | None = Field(default=None, max_length=32)
    notes: str | None = None


class FarmerProfileOut(ORMModel):
    id: str
    user_id: str
    cooperative_id: str | None = None
    farm_size_ha: float | None = None
    primary_crops: list[str] = Field(default_factory=list)
    years_experience: int | None = None
    verification_status: str
    verified_by: str | None = None
    verified_at: datetime | None = None
    reliability_score: float
    rating: float | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class FarmerDetailOut(FarmerProfileOut):
    user: UserPublic | PublicUserOut | None = None
    cooperative_name: str | None = None
    farms: list["FarmOut"] = Field(default_factory=list)
    auto_created: bool = Field(
        default=False, description="True when the profile was created by this read"
    )


class FarmerCreateOut(FarmerProfileOut):
    user: UserPublic | PublicUserOut | None = None


class VerificationIn(BaseModel):
    status: str = Field(default="verified", pattern="^(verified|rejected|pending)$")
    note: str | None = Field(default=None, max_length=500)


class VerificationOut(BaseModel):
    entity: str
    id: str
    verification_status: str
    verified_by: str | None = None
    verified_at: datetime | None = None
    note: str | None = None


class FarmIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    state: str = Field(min_length=2, max_length=60)
    lga: str | None = Field(default=None, max_length=80)
    ward: str | None = Field(default=None, max_length=80)
    address: str | None = Field(default=None, max_length=255)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    size_ha: float | None = Field(default=None, ge=0)
    soil_type: str | None = Field(default=None, max_length=60)
    irrigation_type: str | None = Field(default=None, max_length=60)
    is_active: bool = True


class FarmUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    state: str | None = Field(default=None, min_length=2, max_length=60)
    lga: str | None = Field(default=None, max_length=80)
    ward: str | None = Field(default=None, max_length=80)
    address: str | None = Field(default=None, max_length=255)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    size_ha: float | None = Field(default=None, ge=0)
    soil_type: str | None = Field(default=None, max_length=60)
    irrigation_type: str | None = Field(default=None, max_length=60)
    is_active: bool | None = None


class FarmOut(ORMModel):
    id: str
    farmer_id: str
    name: str
    state: str
    lga: str | None = None
    ward: str | None = None
    address: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    size_ha: float | None = None
    soil_type: str | None = None
    irrigation_type: str | None = None
    is_active: bool
    coordinates_source: str = "provided"
    created_at: datetime | None = None


class PlantingRecordIn(BaseModel):
    farm_id: str
    crop_id: str
    season: str | None = Field(default=None, max_length=40)
    planted_on: date | None = None
    expected_harvest_on: date | None = None
    actual_harvest_on: date | None = None
    area_ha: float | None = Field(default=None, ge=0)
    expected_yield_kg: float | None = Field(default=None, ge=0)
    actual_yield_kg: float | None = Field(default=None, ge=0)
    status: str = Field(default="planted", pattern="^(planted|growing|harvested|failed)$")
    notes: str | None = None


class PlantingRecordUpdate(BaseModel):
    season: str | None = Field(default=None, max_length=40)
    planted_on: date | None = None
    expected_harvest_on: date | None = None
    actual_harvest_on: date | None = None
    area_ha: float | None = Field(default=None, ge=0)
    expected_yield_kg: float | None = Field(default=None, ge=0)
    actual_yield_kg: float | None = Field(default=None, ge=0)
    status: str | None = Field(default=None, pattern="^(planted|growing|harvested|failed)$")
    notes: str | None = None


class PlantingRecordOut(ORMModel):
    id: str
    farm_id: str
    crop_id: str
    season: str | None = None
    planted_on: date | None = None
    expected_harvest_on: date | None = None
    actual_harvest_on: date | None = None
    area_ha: float | None = None
    expected_yield_kg: float | None = None
    actual_yield_kg: float | None = None
    status: str
    notes: str | None = None
    crop_name: str | None = None
    farm_name: str | None = None


class FarmerAnalyticsOut(BaseModel):
    farmer_id: str
    listings_total: int
    listings_active: int
    volume_listed_kg: float
    volume_available_kg: float
    completed_orders: int
    revenue_ngn: float
    orders_total: int
    average_match_score: float | None = None
    matches_total: int
    farms_total: int
    verified: bool
    reliability_score: float
    period: str = "all-time (no date window applied)"
    as_of: datetime | None = None
    currency: str = "NGN"
    sources: dict[str, str]
    is_estimate: bool = False


class CooperativeIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    code: str | None = Field(default=None, max_length=40)
    state: str = Field(min_length=2, max_length=60)
    lga: str | None = Field(default=None, max_length=80)
    address: str | None = Field(default=None, max_length=255)
    contact_name: str | None = Field(default=None, max_length=160)
    contact_phone: str | None = Field(default=None, max_length=32)
    contact_email: str | None = Field(default=None, max_length=255)
    member_count: int = Field(default=0, ge=0)
    notes: str | None = None


class CooperativeOut(ORMModel):
    id: str
    name: str
    code: str
    state: str
    lga: str | None = None
    address: str | None = None
    contact_name: str | None = None
    contact_phone: str | None = None
    contact_email: str | None = None
    manager_id: str | None = None
    member_count: int
    is_verified: bool
    notes: str | None = None
    farmers_count: int | None = None
    created_at: datetime | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


FarmerDetailOut.model_rebuild()
