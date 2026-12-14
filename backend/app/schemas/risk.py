"""Pydantic contracts for risk alerts."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class RiskScanRequest(BaseModel):
    entity_type: str | None = Field(default=None, max_length=40)
    entity_id: str | None = Field(default=None, max_length=64)
    limit: int = Field(default=200, ge=10, le=400)


class RiskAlertOut(BaseModel):
    id: str
    entity_type: str
    entity_id: str
    risk_type: str
    rule_ids: list[str] = Field(default_factory=list)
    severity: str | None = None
    score: float
    level: str
    signals: dict[str, Any] = Field(default_factory=dict)
    evidence: dict[str, Any] = Field(default_factory=dict)
    recommendation: str | None = None
    status: str
    reviewed_by: str | None = None
    reviewed_by_name: str | None = None
    reviewed_at: str | None = None
    review_note: str | None = None
    agent_execution_id: str | None = None
    is_demo: bool = False
    created_at: str | None = None


class RiskScanResultOut(BaseModel):
    scanned_at: str
    listings_scanned: int
    findings: int
    created: int
    updated: int
    by_risk_type: dict[str, int] = Field(default_factory=dict)
    open_alerts: int = 0
    alerts: list[dict[str, Any]] = Field(default_factory=list)
    thresholds: dict[str, Any] = Field(default_factory=dict)
    rules: list[dict[str, Any]] = Field(default_factory=list)
    wording: str | None = None


class RiskReviewRequest(BaseModel):
    status: str = Field(pattern="^(reviewed|dismissed|escalated)$")
    note: str | None = Field(default=None, max_length=2000)


class RiskDashboardOut(BaseModel):
    generated_at: str | None = None
    open_alerts: int = 0
    by_level: dict[str, int] = Field(default_factory=dict)
    by_risk_type: dict[str, int] = Field(default_factory=dict)
    critical_open: int = 0
    high_open: int = 0
    reviewed_today: int = 0
    dismissed: int = 0
    escalated: int = 0
    top_entities: list[dict[str, Any]] = Field(default_factory=list)
    recent_alerts: list[dict[str, Any]] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
