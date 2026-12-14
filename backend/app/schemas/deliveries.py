"""Delivery (tracking, proof, confirmation) request contracts."""
from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from app.constants import DELIVERY_STATUSES


class DeliveryStatusUpdate(BaseModel):
    status: str
    note: str | None = Field(default=None, max_length=1000)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("status")
    @classmethod
    def _known(cls, value: str) -> str:
        if value not in DELIVERY_STATUSES:
            raise ValueError(f"unknown delivery status '{value}'")
        return value


class ProofOfDelivery(BaseModel):
    signature_name: str = Field(min_length=2, max_length=160)
    notes: str | None = Field(default=None, max_length=1000)
    photo_url: str | None = Field(default=None, max_length=512, description="Used when the photo was uploaded earlier")


class DeliveryConfirm(BaseModel):
    received: bool = True
    notes: str | None = Field(default=None, max_length=1000)


class DeliveryFailureReport(BaseModel):
    reason: str = Field(min_length=3, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
