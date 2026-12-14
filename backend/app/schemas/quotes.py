"""Quote request/response contracts (farmer <-> buyer negotiation)."""
from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field, field_validator, model_validator


class QuoteCreate(BaseModel):
    """Create a quotation in either direction.

    Either supply ``listing_id`` (farmer -> buyer offer) or ``demand_id``
    (buyer -> farmer offer). The counterparty is resolved server-side from the
    listing / demand, so a caller can never name an unrelated farmer or buyer.
    """

    listing_id: str | None = None
    demand_id: str | None = None
    farmer_id: str | None = Field(default=None, description="Optional explicit seller for staff-created quotes")
    buyer_id: str | None = Field(default=None, description="Optional explicit buyer for staff-created quotes")
    quantity: float = Field(gt=0, description="Quantity in ``unit`` (defaults to the listing unit)")
    unit: str | None = Field(default=None, max_length=20)
    unit_price: float = Field(ge=0, description="Price per ``unit`` in NGN")
    valid_until: datetime | None = None
    valid_days: int | None = Field(default=None, ge=1, le=90)
    terms: str | None = Field(default=None, max_length=2000)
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

    @model_validator(mode="after")
    def _need_anchor(self):
        if not self.listing_id and not self.demand_id:
            raise ValueError("either listing_id or demand_id is required")
        return self


class QuoteAccept(BaseModel):
    create_order: bool = Field(default=False, description="Delegate order creation to the order service")
    listing_id: str | None = Field(default=None, description="Required when the quote has no listing (demand-only quote)")
    delivery_address: str | None = Field(default=None, max_length=255)
    logistics_fee: float | None = Field(default=None, ge=0)
    required_by: date | None = None
    note: str | None = Field(default=None, max_length=1000)


class QuoteReject(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)


class QuoteCounter(BaseModel):
    quantity: float | None = Field(default=None, gt=0)
    unit: str | None = Field(default=None, max_length=20)
    unit_price: float = Field(ge=0)

    @field_validator("unit")
    @classmethod
    def _clean_unit(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        if not cleaned:
            raise ValueError("unit must not be blank")
        return cleaned
    valid_until: datetime | None = None
    valid_days: int | None = Field(default=None, ge=1, le=90)
    terms: str | None = Field(default=None, max_length=2000)
    notes: str | None = Field(default=None, max_length=2000)


class QuoteSend(BaseModel):
    valid_days: int | None = Field(default=7, ge=1, le=90)
    note: str | None = Field(default=None, max_length=1000)
