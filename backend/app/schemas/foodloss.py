"""Pydantic contracts for the food-loss engine."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ContributingFactorOut(BaseModel):
    factor: str
    weight: float
    value: float | str | None = None
    contribution: float | None = None
    detail: str | None = None


class UrgencyOut(BaseModel):
    class_: str | None = Field(default=None, alias="class")
    score: float
    remaining_usable_hours: float
    match_time_hours: float
    transit_hours: float
    transit_basis: str | None = None
    distance_km: float | None = None
    formula: str | None = None
    contributing_factors: list[ContributingFactorOut] = Field(default_factory=list)
    escalation_reasons: list[str] = Field(default_factory=list)
    action: str | None = None

    model_config = {"populate_by_name": True}


class PerishabilityOut(BaseModel):
    crop_id: str | None = None
    crop_name: str | None = None
    shelf_life_days: float | None = None
    perishability_hours: float | None = None
    base_perishability_hours: float | None = None
    handling_condition: str | None = None
    handling_multiplier: float | None = None
    profile_source: str | None = None
    anchor_at: str | None = None
    usable_until: str | None = None
    remaining_usable_hours: float | None = None
    consumed_fraction: float | None = None
    is_perishable: bool | None = None
    basis: str | None = None


class FoodLossRiskOut(BaseModel):
    listing_id: str
    reference: str | None = None
    farmer_id: str | None = None
    crop_id: str | None = None
    crop_name: str | None = None
    state: str | None = None
    lga: str | None = None
    status: str | None = None
    available_kg: float = 0
    unit: str | None = None
    unit_price: float | None = None
    price_per_kg: float | None = None
    value_at_risk_ngn: float | None = None
    is_demo: bool = False
    perishability: PerishabilityOut
    urgency: UrgencyOut
    storage_recommendations: list[dict[str, Any]] = Field(default_factory=list)
    urgent_buyers: list[dict[str, Any]] = Field(default_factory=list)
    alternative_markets: list[dict[str, Any]] = Field(default_factory=list)
    generated_at: str | None = None


class AlertRunResultOut(BaseModel):
    generated_at: str | None = None
    min_level: str
    evaluated: int
    alerted: int
    surplus_alerts: int = 0
    skipped_duplicates: int
    alerts: list[dict[str, Any]] = Field(default_factory=list)
    note: str | None = None


class RescueVerifyOut(BaseModel):
    order_id: str
    order_number: str | None = None
    order_status: str | None = None
    rescued_kg: float
    impact_record_id: str
    created: bool
    verified_at: str | None = None
    basis: str | None = None
    formula: str | None = None
    is_estimate: bool = False


class FoodLossDashboardOut(BaseModel):
    generated_at: str | None = None
    listings_assessed: int = 0
    by_urgency: dict[str, int] = Field(default_factory=dict)
    by_state: dict[str, int] = Field(default_factory=dict)
    by_crop: dict[str, int] = Field(default_factory=dict)
    kg_at_risk_by_crop: dict[str, float] = Field(default_factory=dict)
    kg_at_risk: float = 0
    value_at_risk_ngn: float = 0
    rescued_kg_verified: float = 0
    alerts_sent_today: int = 0
    storage_capacity_available_kg: float = 0
    top_risks: list[dict[str, Any]] = Field(default_factory=list)
    currency: str = "NGN"
    notes: list[str] = Field(default_factory=list)
