"""Logistics + storage request contracts."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, model_validator


class TransporterCreate(BaseModel):
    company_name: str = Field(min_length=2, max_length=160)
    state: str = Field(default="Kwara", max_length=60)
    lga: str | None = Field(default=None, max_length=80)
    bank_name: str | None = Field(default=None, max_length=80)
    account_number: str | None = Field(default=None, max_length=32)


class TransporterUpdate(BaseModel):
    company_name: str | None = Field(default=None, min_length=2, max_length=160)
    state: str | None = Field(default=None, max_length=60)
    lga: str | None = Field(default=None, max_length=80)
    bank_name: str | None = Field(default=None, max_length=80)
    account_number: str | None = Field(default=None, max_length=32)


class VehicleCreate(BaseModel):
    plate_number: str = Field(min_length=3, max_length=24)
    vehicle_type: str = Field(default="pickup", max_length=60)
    capacity_kg: float = Field(gt=0)
    capacity_crates: int | None = Field(default=None, ge=0)
    refrigerated: bool = False
    length_m: float | None = Field(default=None, gt=0, le=30)


class VehicleUpdate(BaseModel):
    vehicle_type: str | None = Field(default=None, max_length=60)
    capacity_kg: float | None = Field(default=None, gt=0)
    capacity_crates: int | None = Field(default=None, ge=0)
    refrigerated: bool | None = None
    length_m: float | None = Field(default=None, gt=0, le=30)
    is_active: bool | None = None


class AvailabilityCreate(BaseModel):
    vehicle_id: str
    available_from: datetime
    available_to: datetime | None = None
    origin_state: str | None = Field(default=None, max_length=60)
    destination_states: list[str] = Field(default_factory=list)
    rate_per_km: float | None = Field(default=None, ge=0)
    rate_per_trip: float | None = Field(default=None, ge=0)
    status: str = Field(default="available", pattern="^(available|unavailable|booked)$")

    @model_validator(mode="after")
    def _window(self):
        if self.available_to is not None and self.available_to < self.available_from:
            raise ValueError("available_to must be after available_from")
        return self


class EstimateRequest(BaseModel):
    pickup_state: str | None = Field(default=None, max_length=60)
    pickup_lga: str | None = Field(default=None, max_length=80)
    pickup_latitude: float | None = Field(default=None, ge=-90, le=90)
    pickup_longitude: float | None = Field(default=None, ge=-180, le=180)
    dropoff_state: str | None = Field(default=None, max_length=60)
    dropoff_lga: str | None = Field(default=None, max_length=80)
    dropoff_latitude: float | None = Field(default=None, ge=-90, le=90)
    dropoff_longitude: float | None = Field(default=None, ge=-180, le=180)
    weight_kg: float = Field(gt=0)
    refrigerated: bool = False


class AssignVehicleRequest(BaseModel):
    order_id: str
    vehicle_id: str
    pickup_address: str | None = Field(default=None, max_length=255)
    dropoff_address: str | None = Field(default=None, max_length=255)
    eta_hours: float | None = Field(default=None, gt=0, le=240)


class ConsolidateRequest(BaseModel):
    order_ids: list[str] = Field(min_length=2, max_length=20)


class StorageProviderCreate(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    state: str = Field(default="Kwara", max_length=60)
    lga: str | None = Field(default=None, max_length=80)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    capacity_kg: float = Field(gt=0)
    temperature_controlled: bool = False
    temperature_range: str | None = Field(default=None, max_length=40)
    price_per_kg_day: float | None = Field(default=None, ge=0)


class StorageReserveRequest(BaseModel):
    quantity_kg: float = Field(gt=0)
    days: int = Field(default=1, ge=1, le=180)
    order_id: str | None = None
