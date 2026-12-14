"""Demand request schemas: create/update, listings of demand, quotes, recurrence, summary."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class DemandCreate(BaseModel):
    crop_id: str
    crop_variety: str | None = Field(default=None, max_length=80)
    quantity: float = Field(gt=0, le=1000000)
    unit: str = Field(default="kg", max_length=20)
    quality_grade_min: str | None = Field(default=None, pattern="^[A-Da-d]$")
    max_unit_price: float | None = Field(default=None, ge=0)
    budget_min: float | None = Field(default=None, ge=0)
    budget_max: float | None = Field(default=None, ge=0)
    delivery_address: str | None = Field(default=None, max_length=255)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    state: str | None = Field(default=None, max_length=60)
    lga: str | None = Field(default=None, max_length=80)
    required_by: date | None = None
    is_recurring: bool = False
    recurrence_rule: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=2000)
    expires_in_days: int | None = Field(default=None, ge=1, le=365)

    @model_validator(mode="after")
    def _budget(self):
        if self.budget_min is not None and self.budget_max is not None and self.budget_max < self.budget_min:
            raise ValueError("budget_max must be >= budget_min")
        if self.required_by is not None and self.required_by < date.today():
            raise ValueError("required_by must be today or a future date")
        return self


class DemandUpdate(BaseModel):
    quantity: float | None = Field(default=None, gt=0)
    unit: str | None = Field(default=None, max_length=20)
    quality_grade_min: str | None = Field(default=None, pattern="^[A-Da-d]$")
    max_unit_price: float | None = Field(default=None, ge=0)
    budget_min: float | None = Field(default=None, ge=0)
    budget_max: float | None = Field(default=None, ge=0)
    delivery_address: str | None = Field(default=None, max_length=255)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    state: str | None = Field(default=None, max_length=60)
    lga: str | None = Field(default=None, max_length=80)
    required_by: date | None = None
    notes: str | None = Field(default=None, max_length=2000)
    status: str | None = None

    @model_validator(mode="after")
    def _window(self):
        if self.required_by is not None and self.required_by < date.today():
            raise ValueError("required_by must be today or a future date")
        if self.budget_min is not None and self.budget_max is not None and self.budget_max < self.budget_min:
            raise ValueError("budget_max must be >= budget_min")
        return self


class DemandOut(ORMModel):
    id: str
    reference: str
    buyer_id: str
    crop_id: str
    crop_name: str
    crop_variety: str | None = None
    quantity: float
    unit: str
    quantity_kg: float
    quantity_fulfilled_kg: float
    quantity_remaining_kg: float = 0.0
    quality_grade_min: str | None = None
    max_unit_price: float | None = None
    budget_min: float | None = None
    budget_max: float | None = None
    currency: str = "NGN"
    delivery_address: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    state: str | None = None
    lga: str | None = None
    required_by: date | None = None
    is_recurring: bool = False
    recurrence_rule: str | None = None
    next_occurrence: date | None = None
    status: str
    notes: str | None = None
    is_demo: bool = False
    expires_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    buyer_name: str | None = None
    matches_count: int | None = None


class DemandCloseIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)
    status: str = Field(default="cancelled", pattern="^(cancelled|fulfilled|expired)$")


class RecurrenceIn(BaseModel):
    recurrence_rule: str = Field(
        min_length=3,
        max_length=80,
        description="e.g. 'daily', 'weekly', 'biweekly', 'monthly', 'every 3 days', or an RFC5545 FREQ line",
    )
    required_by: date | None = None
    clone_quantity: bool = True


class RecurrenceOut(BaseModel):
    demand_id: str
    is_recurring: bool
    recurrence_rule: str
    next_occurrence: date
    following_occurrence: date
    parsed: dict[str, Any]
    source: str = "deterministic recurrence parser"


class QuoteRowOut(ORMModel):
    id: str
    reference: str
    demand_id: str | None = None
    listing_id: str | None = None
    buyer_id: str
    farmer_id: str
    crop_id: str | None = None
    quantity: float
    unit: str
    quantity_kg: float
    unit_price: float
    total_amount: float
    currency: str = "NGN"
    status: str
    valid_until: datetime | None = None
    parent_quote_id: str | None = None
    created_at: datetime | None = None
    answered_at: datetime | None = None


class DemandMatchOut(BaseModel):
    """One explainable demand-side match preview (nothing is persisted here)."""

    match_id: str | None = None
    demand_id: str
    demand_reference: str | None = None
    listing_id: str
    listing_reference: str | None = None
    listing_crop: str | None = None
    farmer_id: str | None = None
    score: float
    feasible: bool = False
    distance_km: float | None = None
    components: dict[str, float] = Field(default_factory=dict)
    weights: dict[str, float] = Field(default_factory=dict)
    detail: dict[str, Any] = Field(default_factory=dict)
    blockers: list[str] = Field(default_factory=list)
    explanation: str | None = None


class DemandSummaryRow(BaseModel):
    crop_id: str
    crop_name: str
    state: str | None = None
    demand_count: int
    quantity_kg: float
    remaining_kg: float
    buyers: int
    earliest_required_by: date | None = None


class DemandSummaryOut(BaseModel):
    rows: list[DemandSummaryRow]
    totals: dict[str, Any]
    generated_from: str = "open demand_requests rows"
    filters: dict[str, Any] = Field(default_factory=dict)
