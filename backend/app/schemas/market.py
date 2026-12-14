"""Pydantic contracts for market price intelligence.

Every price row carries the provenance fields the API contract requires:
``crop``, ``market``, ``state``, ``price_naira``, ``unit``, ``source``,
``observed_at``, ``confidence``, ``is_demo``, ``age_hours`` and ``stale``.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator

from app.constants import CURRENCY


class PriceObservationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    # canonical contract names
    crop: str
    market: str
    price_naira: float
    # explicit names kept for clients that already consume them
    crop_id: str
    crop_name: str
    market_name: str
    state: str
    lga: str | None = None
    unit: str
    price_per_unit: float
    price_per_kg: float | None = None
    kg_per_unit: float | None = None
    unit_factor_source: str | None = None
    min_price: float | None = None
    max_price: float | None = None
    currency: str = CURRENCY
    source: str
    source_url: str | None = None
    observed_at: str
    confidence: float
    is_demo: bool = False
    verified: bool = False
    age_hours: float
    stale: bool
    freshness_policy_hours: int
    requested_window_hours: int | None = None
    provenance: dict[str, Any] = Field(default_factory=dict)


class PriceObservationCreate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    crop_id: str | None = Field(default=None, max_length=36)
    crop_name: str | None = Field(default=None, max_length=80)
    market: str = Field(
        min_length=2, max_length=120, validation_alias=AliasChoices("market", "market_name"),
        description="Market where the price was observed",
    )
    state: str = Field(min_length=2, max_length=60)
    lga: str | None = Field(default=None, max_length=80)
    unit: str = Field(default="kg", min_length=1, max_length=20)
    price_naira: float = Field(
        gt=0, validation_alias=AliasChoices("price_naira", "price_per_unit"),
        description="Observed price in NGN for one unit",
    )
    min_price: float | None = Field(default=None, ge=0)
    max_price: float | None = Field(default=None, ge=0)
    source: str = Field(min_length=2, max_length=120, description="Who/where the price was observed")
    source_url: str | None = Field(default=None, max_length=512)
    observed_at: datetime
    confidence: float = Field(default=0.6, ge=0, le=1)
    verified: bool = False
    is_demo: bool = False

    @model_validator(mode="after")
    def _validate(self):
        if not self.crop_id and not self.crop_name:
            raise ValueError("crop_id or crop_name is required")
        if self.min_price is not None and self.max_price is not None and self.min_price > self.max_price:
            raise ValueError("min_price cannot exceed max_price")
        return self


class PriceStatsOut(BaseModel):
    sample_size: int = 0
    market_count: int = 0
    markets: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    median_price_per_kg: float | None = None
    p25_price_per_kg: float | None = None
    p75_price_per_kg: float | None = None
    min_price_per_kg: float | None = None
    max_price_per_kg: float | None = None
    mean_price_per_kg: float | None = None
    std_price_per_kg: float | None = None
    spread_pct: float | None = None
    mean_confidence: float | None = None
    latest_observed_at: str | None = None
    oldest_observed_at: str | None = None
    stale_samples: int = 0
    fresh_samples: int = 0
    observation_ids: list[str] = Field(default_factory=list)
    currency: str = CURRENCY
    unit: str = "kg"


class MarketRowOut(BaseModel):
    market: str
    market_name: str
    state: str | None = None
    lga: str | None = None
    rank: int | None = None
    stats: PriceStatsOut
    sample_size: int = 0
    median_price_per_kg: float | None = None
    median_price_naira: float | None = None
    sources: list[str] = Field(default_factory=list)
    latest_observed_at: str | None = None
    observation_ids: list[str] = Field(default_factory=list)
    stale: bool = False


class ComparisonOut(BaseModel):
    crop_id: str
    crop_name: str
    crop: str
    state: str | None = None
    unit: str = "kg"
    currency: str = CURRENCY
    markets: list[MarketRowOut] = Field(default_factory=list)
    market_count: int = 0
    best_market: str | None = None
    worst_market: str | None = None
    best_price_per_kg: float | None = None
    worst_price_per_kg: float | None = None
    spread_naira: float | None = None
    spread_pct: float | None = None
    sample_size: int = 0
    observation_ids: list[str] = Field(default_factory=list)
    provenance: dict[str, Any] = Field(default_factory=dict)
    disclosure: str | None = None


class TrendPointOut(BaseModel):
    bucket_start: str | None = None
    price_per_kg: float | None = None
    price_naira: float | None = None
    samples: int = 0
    observation_ids: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    stale: bool = False


class TrendOut(BaseModel):
    crop_id: str
    crop_name: str
    crop: str
    state: str | None = None
    days: int
    bucket_hours: int
    unit: str = "kg"
    currency: str = CURRENCY
    points: list[TrendPointOut] = Field(default_factory=list)
    point_count: int = 0
    first_observed_price_per_kg: float | None = None
    last_observed_price_per_kg: float | None = None
    change_naira_per_kg: float | None = None
    change_pct: float | None = None
    slope_per_day: float | None = None
    r2: float | None = None
    direction: str = "insufficient_data"
    method: str = "time_bucket_median"
    verification: str = "no_observation"
    notes: str | None = None
    provenance: dict[str, Any] = Field(default_factory=dict)


class RecommendationOut(BaseModel):
    crop_id: str
    crop_name: str
    crop: str
    state: str | None = None
    grade: str | None = None
    quantity_kg: float | None = None
    unit: str = "kg"
    kg_per_unit: float | None = None
    unit_factor_source: str | None = None
    currency: str = CURRENCY
    recommended_price_per_unit: float | None = None
    recommended_price_naira: float | None = None
    range: dict[str, float | None] = Field(default_factory=dict)
    range_naira: dict[str, float | None] = Field(default_factory=dict)
    price_per_kg: float | None = None
    basis: str
    method: str = "insufficient_data"
    sample_size: int = 0
    markets: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    latest_observed_at: str | None = None
    oldest_observed_at: str | None = None
    observation_ids: list[str] = Field(default_factory=list)
    stale_samples: int = 0
    freshness_policy_hours: int = 72
    confidence: float = 0.0
    confidence_label: str = "insufficient"
    is_estimate: bool = True
    stale: bool = True
    verification: str = "no_observation"
    notes: list[str] = Field(default_factory=list)
    provenance: dict[str, Any] = Field(default_factory=dict)


class SourceRegistryEntryOut(BaseModel):
    source: str
    observations: int
    share_pct: float | None = None
    crops: list[str] = Field(default_factory=list)
    markets: list[str] = Field(default_factory=list)
    first_observed_at: str | None = None
    last_observed_at: str | None = None
    mean_confidence: float | None = None
    verified_observations: int = 0
    verified_share: float | None = None
    stale_observations: int = 0
    fresh_observations: int = 0
    age_hours: float | None = None
    status: str | None = None
    policy_hours: int = 72
    provenance: dict[str, Any] = Field(default_factory=dict)


class StalenessSourceOut(BaseModel):
    source: str
    observations: int
    fresh: int
    stale: int
    last_observed_at: str | None = None
    first_observed_at: str | None = None
    age_hours: float | None = None
    status: str
    crops: list[str] = Field(default_factory=list)
    threshold_hours: int


class StalenessCropOut(BaseModel):
    crop_id: str
    crop_name: str
    crop: str
    observations: int
    fresh: int
    stale: int
    last_observed_at: str | None = None
    age_hours: float | None = None
    status: str
    threshold_hours: int


class StalenessOut(BaseModel):
    policy_hours: int
    threshold_hours: int
    cutoff: str | None = None
    checked_at: str | None = None
    total_observations: int = 0
    fresh_observations: int = 0
    stale_observations: int = 0
    stale_pct: float | None = None
    sources: list[StalenessSourceOut] = Field(default_factory=list)
    crops: list[StalenessCropOut] = Field(default_factory=list)
    crops_with_observations: int = 0
    stale_crops: int = 0
    disclosure: str | None = None
