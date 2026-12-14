"""Analytics / impact request + response contracts.

Every impact metric carries the six documentation fields the contract requires
(``value``, ``unit``, ``calculation``, ``source``, ``period``, ``is_estimate``)
plus ``is_demo`` so a seeded demo number can never be mistaken for a live one.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field, model_validator

DEFINITIONS_VERSION = "impact-v1.0"


class ImpactSnapshotRequest(BaseModel):
    period_start: date | None = None
    period_end: date | None = None
    state: str | None = Field(default=None, max_length=60)
    kinds: list[str] | None = Field(default=None, max_length=40, description="Restrict to specific metric kinds")

    @model_validator(mode="after")
    def _period(self):
        if self.period_start and self.period_end and self.period_end < self.period_start:
            raise ValueError("period_end must be on or after period_start")
        return self


class ImpactMetric(BaseModel):
    """One impact metric with its calculation provenance."""

    key: str
    label: str
    value: float
    unit: str
    calculation: str
    source: str
    period: str = Field(description="Inclusive window the value covers, ISO start/end")
    period_start: date = Field(description="First day of the inclusive window the value covers")
    period_end: date = Field(description="Last day of the inclusive window the value covers")
    is_estimate: bool
    is_demo: bool = Field(description="True when the underlying rows are seeded demo data")
    category: str | None = None
    detail: dict[str, Any] | None = None


class ImpactReportOut(BaseModel):
    period_start: date
    period_end: date
    period: str
    generated_at: datetime
    currency: str = "NGN"
    metrics: list[ImpactMetric]
    is_demo: bool
    definitions_version: str = DEFINITIONS_VERSION
    data_sources: list[str]
    methodology: str


class RegionalRow(BaseModel):
    state: str
    supply_listings: int
    supply_kg: float
    open_demand_requests: int
    open_demand_kg: float
    orders: int
    completed_orders: int
    transaction_value_ngn: float
    farmers: int
    verified_buyers: int
    balance_kg: float
    position: str


class RegionalReportOut(BaseModel):
    period_start: date
    period_end: date
    items: list[RegionalRow]
    totals: dict[str, Any]
    calculation: str
    sources: list[str]
    is_demo: bool


class MetricDefinitionOut(BaseModel):
    key: str
    label: str
    unit: str
    category: str
    calculation: str
    source: str
    period: str
    is_estimate: bool
    notes: str | None = None


class MetricDefinitionsOut(BaseModel):
    version: str = DEFINITIONS_VERSION
    total: int
    items: list[MetricDefinitionOut]
    note: str


class MarketplaceReportOut(BaseModel):
    period_start: date
    period_end: date
    generated_at: datetime
    funnel: dict[str, Any]
    listing_status_counts: dict[str, int]
    demand_status_counts: dict[str, int]
    match_status_counts: dict[str, int]
    quote_status_counts: dict[str, int]
    order_status_counts: dict[str, int]
    top_crops: list[dict[str, Any]]
    calculation: str
    sources: list[str]
    is_demo: bool


class SnapshotRecordOut(BaseModel):
    id: str
    kind: str
    metric_key: str
    value: float
    unit: str
    period_start: date
    period_end: date
    is_estimate: bool
    verified: bool


class ImpactSnapshotOut(BaseModel):
    created: int
    period_start: date
    period_end: date
    state: str | None = None
    records: list[SnapshotRecordOut]
    generated_at: datetime
    request_id: str | None = None
