"""Produce listing schemas: create/update, search results, moderation, voice, duplicates."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ListingCreate(BaseModel):
    crop_id: str
    farm_id: str | None = None
    cooperative_id: str | None = None
    crop_variety: str | None = Field(default=None, max_length=80)
    quantity: float = Field(gt=0, le=1000000)
    unit: str = Field(default="kg", max_length=20)
    unit_price: float | None = Field(default=None, ge=0, le=100000000)
    quality_grade: str | None = Field(default=None, pattern="^[A-Da-d]$")
    harvest_date: date | None = None
    available_from: date | None = None
    available_until: date | None = None
    expires_in_hours: int | None = Field(default=None, ge=1, le=8760)
    description: str | None = Field(default=None, max_length=2000)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    state: str | None = Field(default=None, max_length=60)
    lga: str | None = Field(default=None, max_length=80)
    publish: bool = Field(default=False, description="true -> active listing, false -> draft")
    source_channel: Literal["web", "whatsapp", "voice", "sms", "ussd", "seed"] = "web"

    @model_validator(mode="after")
    def _dates(self):
        if self.available_from and self.available_until and self.available_until < self.available_from:
            raise ValueError("available_until must be on or after available_from")
        return self


class ListingUpdate(BaseModel):
    farm_id: str | None = None
    crop_variety: str | None = Field(default=None, max_length=80)
    quantity: float | None = Field(default=None, gt=0)
    unit: str | None = Field(default=None, max_length=20)
    unit_price: float | None = Field(default=None, ge=0, le=100000000)
    quality_grade: str | None = Field(default=None, pattern="^[A-Da-d]$")
    harvest_date: date | None = None
    available_from: date | None = None
    available_until: date | None = None
    expires_in_hours: int | None = Field(default=None, ge=1, le=8760)
    description: str | None = Field(default=None, max_length=2000)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    state: str | None = Field(default=None, max_length=60)
    lga: str | None = Field(default=None, max_length=80)
    status: str | None = None


class ListingOut(ORMModel):
    id: str
    reference: str
    farmer_id: str
    farm_id: str | None = None
    cooperative_id: str | None = None
    crop_id: str
    crop_name: str
    crop_variety: str | None = None
    quantity: float
    unit: str
    quantity_kg: float
    quantity_reserved: float
    available_kg: float = 0.0
    unit_price: float | None = None
    price_per_kg: float | None = None
    currency: str = "NGN"
    quality_grade: str | None = None
    harvest_date: date | None = None
    available_from: date | None = None
    available_until: date | None = None
    expires_at: datetime | None = None
    status: str
    description: str | None = None
    photos: list[dict[str, Any]] = Field(default_factory=list)
    primary_photo_url: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    state: str | None = None
    lga: str | None = None
    source_channel: str = "web"
    views: int = 0
    moderation_note: str | None = None
    risk_flags: list[str] = Field(default_factory=list)
    is_demo: bool = False
    created_at: datetime | None = None
    updated_at: datetime | None = None
    distance_km: float | None = None
    farmer_name: str | None = None
    farmer_verified: bool | None = None


class ListingImageOut(ORMModel):
    id: str
    listing_id: str
    url: str
    content_type: str | None = None
    size_bytes: int | None = None
    created_at: datetime | None = None


class ModerationIn(BaseModel):
    decision: Literal["approve", "reject"] = Field(description="approve -> active, reject -> rejected")
    note: str | None = Field(default=None, max_length=500)
    risk_flags: list[str] | None = None


class ModerationOut(BaseModel):
    listing_id: str
    status: str
    moderation_note: str | None = None
    moderated_by: str | None = None
    previous_status: str


class ReserveIn(BaseModel):
    quantity_kg: float = Field(gt=0, le=1000000)
    ttl_minutes: int = Field(default=60, ge=1, le=10080)


class ReserveOut(BaseModel):
    success: bool
    listing_id: str
    quantity_kg: float
    remaining_kg: float
    reserved_total_kg: float
    reservation_id: str | None = None
    expires_at: datetime | None = None
    reason: str | None = None


class RefreshOut(BaseModel):
    listing_id: str
    status: str
    expires_at: datetime | None = None
    extended_hours: int


class DuplicateCandidate(BaseModel):
    listing_id: str
    reference: str
    crop_name: str
    quantity_kg: float
    unit_price: float | None = None
    status: str
    created_at: datetime | None = None
    similarity: float
    reasons: list[str]


class DuplicateOut(BaseModel):
    listing_id: str
    candidates: list[DuplicateCandidate]
    window_days: int = 7
    rule: str = "same farmer + same crop + overlapping quantity window + created within 7 days"


class ExtractedField(BaseModel):
    value: Any = None
    confidence: float = 0.0
    matched_text: str | None = None
    source: str = "rule_based_extractor"


class VoiceExtraction(BaseModel):
    transcript: str
    language: str
    language_confidence: float
    fields: dict[str, ExtractedField]
    missing_fields: list[str]
    needs_confirmation: bool = True
    extractor: str = "deterministic_rule_based"
    provider: Literal["heuristic", "stt"] = "heuristic"
    provider_configured: bool = False
    confirmation_required_fields: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class VoiceListingOut(BaseModel):
    extraction: VoiceExtraction
    listing: ListingOut | None = None
    created: bool = False
    is_demo: bool = True
    provider: Literal["heuristic", "stt"] = "heuristic"
    confirmation_required_fields: list[str] = Field(default_factory=list)


class ListingMatchOut(BaseModel):
    match_id: str | None = None
    listing_id: str
    demand_id: str
    score: float
    feasible: bool
    distance_km: float | None = None
    components: dict[str, float] = Field(default_factory=dict)
    weights: dict[str, float] = Field(default_factory=dict)
    detail: dict[str, Any] = Field(default_factory=dict)
    blockers: list[str] = Field(default_factory=list)
    explanation: str | None = None
    status: str | None = None
