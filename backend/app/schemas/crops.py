"""Crop, unit and conversion schemas."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class CropOut(ORMModel):
    id: str
    name: str
    category: str
    default_unit: str
    default_shelf_life_days: int
    perishability_hours: int
    grade_scale: list[str] = Field(default_factory=list)
    season_months: list[int] = Field(default_factory=list)
    description: str | None = None
    is_active: bool
    created_at: datetime | None = None


class CropCreate(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    category: str = Field(min_length=2, max_length=60)
    default_unit: str = Field(default="kg", max_length=20)
    default_shelf_life_days: int = Field(default=7, ge=0, le=3650)
    perishability_hours: int | None = Field(default=None, ge=0, le=87600)
    grade_scale: list[str] = Field(default_factory=lambda: ["A", "B", "C", "D"])
    season_months: list[int] = Field(default_factory=list)
    description: str | None = None
    is_active: bool = True


class CropUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    category: str | None = Field(default=None, min_length=2, max_length=60)
    default_unit: str | None = Field(default=None, max_length=20)
    default_shelf_life_days: int | None = Field(default=None, ge=0, le=3650)
    perishability_hours: int | None = Field(default=None, ge=0, le=87600)
    grade_scale: list[str] | None = None
    season_months: list[int] | None = None
    description: str | None = None
    is_active: bool | None = None


class UnitOut(ORMModel):
    id: str
    code: str
    label: str
    category: str
    kilograms: float
    is_standard: bool


class UnitIn(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    label: str = Field(min_length=1, max_length=60)
    category: str = Field(default="weight", pattern="^(weight|volume|count)$")
    kilograms: float = Field(gt=0, le=100000, description="Kilograms represented by one unit")
    is_standard: bool = False
    crop_id: str | None = Field(default=None, description="Optional per-crop override")
    source_note: str | None = Field(default=None, max_length=255)


class ConversionIn(BaseModel):
    quantity: float = Field(gt=0, le=1000000)
    from_unit: str = Field(min_length=1, max_length=20)
    to_unit: str = Field(min_length=1, max_length=20)
    crop_id: str | None = None


class ConversionOut(BaseModel):
    quantity: float
    from_unit: str
    to_unit: str
    quantity_kg: float
    converted_quantity: float
    kg_per_from_unit: float
    kg_per_to_unit: float
    factor: float
    provenance: dict[str, str]
    crop_id: str | None = None
    crop_name: str | None = None
    source: str = "app.services.units.kg_per_unit"


class CropFilterMetaOut(BaseModel):
    crops: list[dict[str, Any]]
    categories: list[str]
    grades: list[str]
    grade_labels: dict[str, str]
    units: list[str]
    states: list[str]
    sort_options: list[str]
    source: str = "database (crops/units tables) + platform reference geography"
