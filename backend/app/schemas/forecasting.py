"""Pydantic contracts for forecasting (trained models, registry, predictions)."""
from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ForecastKind = Literal["supply", "demand", "price", "surplus", "food_loss"]
ForecastMethod = Literal["trained_model", "baseline_rule"]


class _ForecastRequest(BaseModel):
    kind: ForecastKind
    crop_id: str | None = Field(default=None, max_length=36)
    crop_name: str | None = Field(default=None, max_length=80)
    state: str | None = Field(default=None, max_length=60)
    horizon_days: int = Field(default=7, ge=1, le=180)

    @model_validator(mode="after")
    def _require_crop(self):
        if not self.crop_id and not self.crop_name:
            raise ValueError("crop_id or crop_name is required")
        return self


class ForecastRunRequest(_ForecastRequest):
    pass


class ForecastTrainRequest(_ForecastRequest):
    pass


class SeriesPointOut(BaseModel):
    date: str
    value: float
    lower: float | None = None
    upper: float | None = None
    is_estimate: bool = True


class ConfidenceIntervalOut(BaseModel):
    level: float = 0.8
    lower: float | None = None
    upper: float | None = None
    basis: str | None = None


class ForecastOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: str
    crop_id: str | None = None
    crop_name: str | None = None
    state: str | None = None
    horizon_days: int
    target_date: date | None = None
    value: float
    unit: str | None = None
    lower_bound: float | None = None
    upper_bound: float | None = None
    confidence_interval: ConfidenceIntervalOut = Field(default_factory=ConfidenceIntervalOut)
    confidence: float = 0.0
    model_name: str
    model_version: str
    method: str = "baseline_rule"
    metrics: dict[str, Any] = Field(default_factory=dict)
    features: dict[str, Any] = Field(default_factory=dict)
    series: list[SeriesPointOut] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)
    data_points: int = 0
    data_hash: str | None = None
    generated_at: str | None = None
    is_demo: bool = False
    is_estimate: bool = True
    notes: str | None = None


class ModelRegistryOut(BaseModel):
    id: str
    name: str
    version: str
    algorithm: str
    method: str | None = None
    trained: bool = False
    trained_at: str | None = None
    metrics: dict[str, Any] = Field(default_factory=dict)
    feature_names: list[str] = Field(default_factory=list)
    data_hash: str | None = None
    rows: int = 0
    artifact_path: str | None = None
    artifact_version: str | None = None
    is_active: bool = True
    notes: str | None = None
    as_of: str | None = None


class TrainResultOut(BaseModel):
    registry_id: str
    name: str
    version: str
    algorithm: str
    method: str = "baseline_rule"
    trained: bool = False
    trained_at: str | None = None
    metrics: dict[str, Any] = Field(default_factory=dict)
    rows: int = 0
    minimum_rows_for_training: int = 8
    insufficiency: str | None = None
    is_estimate: bool = True
    notes: list[str] = Field(default_factory=list)
    feature_names: list[str] = Field(default_factory=list)
    artifact_path: str | None = None
    data_hash: str | None = None
