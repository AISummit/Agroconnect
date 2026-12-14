"""Pydantic contracts for quality assessment."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class QualityAssessRequest(BaseModel):
    """JSON body variant (multipart upload uses form fields instead)."""

    listing_id: str
    image_url: str | None = None


class QualityAssessmentOut(BaseModel):
    id: str
    listing_id: str
    listing_reference: str | None = None
    crop_name: str | None = None
    image_url: str | None = None
    agent_execution_id: str | None = None
    provider: str = "heuristic"
    is_estimate: bool = True
    grade_suggestion: str | None = None
    listing_grade: str | None = None
    grade_agreement: str | None = None
    confidence: float
    visible_indicators: dict[str, Any] = Field(default_factory=dict)
    findings: list[str] = Field(default_factory=list)
    damage_detected: bool = False
    damage_notes: str | None = None
    shelf_life_estimate_days: float | None = None
    method: str
    assessed_by: str = "agent"
    is_demo: bool = False
    created_at: str | None = None
    is_certified_inspection: bool = False
    disclosure: str | None = None
    recommend_inspection: bool = False
    inspection_recommendation: str | None = None


class QualityGuideOut(BaseModel):
    grades: dict[str, dict[str, Any]] = Field(default_factory=dict)
    grade_order: list[str] = Field(default_factory=list)
    indicators: list[dict[str, str]] = Field(default_factory=list)
    methods: dict[str, str] = Field(default_factory=dict)
    certification_note: str
    shelf_life_basis: str
    source: str
