"""Unit normalisation for Nigerian produce conventions.

A crate of tomatoes is not a universal quantity, so the canonical factors live
in the database (``units`` / ``crop_units``) and these constants are only the
seeded defaults, each with a stated source note. Every conversion records the
factor used so a price can always be recomputed.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CropUnit, Unit


@dataclass(frozen=True)
class UnitFactor:
    code: str
    label: str
    kilograms: float
    category: str = "weight"
    source_note: str = "platform default conversion"


# Seeded reference factors (documented platform configuration).
DEFAULT_UNITS: list[UnitFactor] = [
    UnitFactor("kg", "Kilogram", 1.0, "weight", "SI base unit"),
    UnitFactor("g", "Gram", 0.001, "weight", "SI derived"),
    UnitFactor("tonne", "Tonne (metric)", 1000.0, "weight", "SI accepted unit"),
    UnitFactor("bag_50", "50 kg bag", 50.0, "weight", "Standard Nigerian bag (rice, beans, maize)"),
    UnitFactor("bag_100", "100 kg bag", 100.0, "weight", "Standard Nigerian jute bag (maize, sorghum)"),
    UnitFactor("basket", "Basket", 25.0, "weight", "Platform default; per-crop override applies"),
    UnitFactor("crate", "Crate", 20.0, "weight", "Platform default tomato crate; per-crop override applies"),
    UnitFactor("tuber", "Tuber", 2.5, "count", "Platform default yam tuber; per-crop override applies"),
    UnitFactor("bunch", "Bunch", 5.0, "count", "Platform default plantain bunch; per-crop override applies"),
    UnitFactor("piece", "Piece", 1.0, "count", "Per-piece pricing unit"),
    UnitFactor("litre", "Litre", 1.0, "volume", "Liquid produce (oil, honey)"),
]

_UNIT_INDEX = {u.code: u for u in DEFAULT_UNITS}

# Crop-specific overrides (kilogram per unit), configuration not market data.
CROP_UNIT_OVERRIDES: dict[str, dict[str, float]] = {
    "tomato": {"crate": 20.0, "basket": 50.0},
    "pepper": {"bag_50": 50.0, "basket": 30.0},
    "onion": {"bag_100": 100.0, "basket": 30.0},
    "yam": {"tuber": 2.5, "basket": 40.0},
    "plantain": {"bunch": 5.0},
    "maize": {"bag_100": 100.0, "bag_50": 50.0},
    "rice": {"bag_50": 50.0, "bag_100": 100.0},
    "cassava": {"bag_100": 100.0, "tonne": 1000.0},
    "okra": {"basket": 25.0},
}


def default_kg_per_unit(unit_code: str, crop_name: str | None = None) -> tuple[float, str]:
    crop = (crop_name or "").strip().lower()
    if crop and crop in CROP_UNIT_OVERRIDES and unit_code in CROP_UNIT_OVERRIDES[crop]:
        return CROP_UNIT_OVERRIDES[crop][unit_code], f"crop-specific default for {crop}"
    factor = _UNIT_INDEX.get(unit_code)
    if factor is None:
        return 1.0, "unknown unit treated as kilograms"
    return factor.kilograms, factor.source_note


def kg_per_unit(db: Session, unit_code: str, crop_id: str | None = None, crop_name: str | None = None) -> tuple[float, str]:
    """Resolve the conversion factor, preferring database configuration."""
    if crop_id:
        row = db.execute(
            select(CropUnit).where(CropUnit.crop_id == crop_id, CropUnit.unit_code == unit_code)
        ).scalar_one_or_none()
        if row and row.kg_per_unit:
            return float(row.kg_per_unit), row.source_note or "database crop unit configuration"
    unit = db.execute(select(Unit).where(Unit.code == unit_code)).scalar_one_or_none()
    if unit and unit.kilograms:
        crop_default, note = default_kg_per_unit(unit_code, crop_name)
        # Crop override still wins for count-style units (crate, basket, tuber).
        if crop_name and crop_name.strip().lower() in CROP_UNIT_OVERRIDES and unit_code in CROP_UNIT_OVERRIDES[crop_name.strip().lower()]:
            return crop_default, note
        return float(unit.kilograms), f"database unit {unit.code}"
    return default_kg_per_unit(unit_code, crop_name)


def to_kg(quantity: float, unit_code: str, factor: float) -> float:
    return round(float(quantity) * float(factor), 3)


def from_kg(quantity_kg: float, factor: float) -> float:
    if not factor:
        return float(quantity_kg)
    return round(float(quantity_kg) / float(factor), 3)


def normalise_price(unit_price: float, factor: float) -> float:
    """Convert a price per unit to a price per kilogram."""
    if not factor:
        return round(float(unit_price), 2)
    return round(float(unit_price) / float(factor), 2)
