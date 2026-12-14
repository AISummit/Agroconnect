"""Matching schemas: run requests, persisted match views, decisions and weights."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class MatchRunIn(BaseModel):
    listing_id: str | None = None
    demand_id: str | None = None
    limit: int = Field(default=10, ge=1, le=50)
    min_score: float = Field(default=0.0, ge=0, le=100)
    persist: bool = True

    @model_validator(mode="after")
    def _exactly_one(self):
        if bool(self.listing_id) == bool(self.demand_id):
            raise ValueError("provide exactly one of listing_id or demand_id")
        return self


class MatchBreakdown(BaseModel):
    components: dict[str, float]
    weights: dict[str, float]
    detail: dict[str, Any]
    feasible: bool
    blockers: list[str]


class MatchOut(BaseModel):
    id: str | None = None
    listing_id: str
    demand_id: str
    listing_reference: str | None = None
    demand_reference: str | None = None
    crop_name: str | None = None
    score: float
    distance_km: float | None = None
    feasible: bool = False
    breakdown: MatchBreakdown | None = None
    components: dict[str, float] = Field(default_factory=dict)
    weights: dict[str, float] = Field(default_factory=dict)
    explanation: str | None = None
    blockers: list[str] = Field(default_factory=list)
    status: str | None = None
    created_by: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    farmer_id: str | None = None
    buyer_id: str | None = None


class MatchRunOut(BaseModel):
    anchor: dict[str, str]
    candidates_scored: int
    persisted: bool
    matches: list[MatchOut]
    weights: dict[str, float]
    min_score: float
    explanation_note: str = (
        "Scores are a transparent weighted sum over crop, quantity, distance, price, quality, timing and "
        "reliability. Distances are road estimates (haversine x documented road factor), never measured drive times."
    )


class MatchDecisionIn(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class MatchDecisionOut(BaseModel):
    match_id: str
    status: str
    previous_status: str
    notified_user_id: str | None = None
    notification_ids: list[str] = Field(default_factory=list)
    note: str | None = None


class WeightsOut(BaseModel):
    weights: dict[str, float]
    sum: float
    descriptions: dict[str, str]
    min_score: float
    max_distance_km: float
    source: str = "app.services.matching.WEIGHTS (shared scoring contract)"
    overridable: bool = False
