"""Order request/response contracts."""
from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field, field_validator

from app.constants import ORDER_STATUSES


class OrderCreate(BaseModel):
    listing_id: str
    quantity: float = Field(gt=0)
    unit: str | None = Field(default=None, max_length=20, description="Defaults to the listing unit")
    demand_id: str | None = None
    quote_id: str | None = None
    delivery_address: str | None = Field(default=None, max_length=255)
    delivery_latitude: float | None = Field(default=None, ge=-90, le=90)
    delivery_longitude: float | None = Field(default=None, ge=-180, le=180)
    logistics_fee: float | None = Field(default=None, ge=0)
    required_by: date | None = None
    buyer_id: str | None = Field(default=None, description="Staff only: create on behalf of a buyer")
    idempotency_key: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("unit")
    @classmethod
    def _clean_unit(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        if not cleaned:
            raise ValueError("unit must not be blank")
        return cleaned

    @field_validator("idempotency_key")
    @classmethod
    def _clean_idempotency_key(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class OrderUpdate(BaseModel):
    delivery_address: str | None = Field(default=None, max_length=255)
    delivery_latitude: float | None = Field(default=None, ge=-90, le=90)
    delivery_longitude: float | None = Field(default=None, ge=-180, le=180)
    required_by: date | None = None
    notes: str | None = Field(default=None, max_length=2000)


class OrderAdvance(BaseModel):
    status: str
    note: str | None = Field(default=None, max_length=1000)

    @field_validator("status")
    @classmethod
    def _known_status(cls, value: str) -> str:
        if value not in ORDER_STATUSES:
            raise ValueError(f"unknown order status '{value}'")
        return value


class OrderAction(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class OrderCancel(BaseModel):
    reason: str = Field(min_length=3, max_length=500)
