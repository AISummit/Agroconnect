"""Feature engineering for AGROCONNECT forecasting models.

Everything here is derived from platform records; nothing is simulated:

* ``supply``    -> ``produce_listings.quantity_kg`` on the harvest/created date
                   plus ``planting_records.expected_yield_kg`` on the expected
                   harvest date (forward-looking supply that is already known)
* ``demand``    -> ``demand_requests.quantity_kg`` + ``orders.quantity_kg`` on
                   their creation date
* ``price``     -> ``market_price_observations`` normalised to NGN/kg, median
                   per calendar day
* ``surplus``   -> daily supply minus daily demand
* ``food_loss`` -> the positive part of the daily surplus (kg at risk)

The series is a list of ``(date, value)`` points in ascending date order. Only
dates with real records appear: there is no gap filling and no interpolation, so
the number of rows is an honest statement of how much history exists.

Feature rows are time based (day index, month/season, day-of-week cycles, crop
perishability) and, once the series is long enough, lagged values (previous
observation and a short rolling mean). Lag features are only used when at least
``LAG_MIN_ROWS`` points exist, so no value is ever imputed.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError, ValidationFailed
from app.models import (
    Crop,
    DemandRequest,
    MarketPriceObservation,
    Order,
    PlantingRecord,
    ProduceListing,
    utcnow,
)
from app.services import units as unit_service

FORECAST_KINDS = ("supply", "demand", "price", "surplus", "food_loss")
MIN_TRAIN_ROWS = 8
LAG_MIN_ROWS = 10
MAX_SERIES_DAYS = 180
MAX_HORIZON_DAYS = 180

BASE_FEATURE_NAMES = [
    "day_index",
    "dow_sin",
    "dow_cos",
    "month_sin",
    "month_cos",
    "in_season",
    "perishability_index",
]
LAG_FEATURE_NAMES = ["lag_1", "rolling_mean_3"]


@dataclass
class Series:
    """A daily series built from database records."""

    kind: str
    crop_id: str
    crop_name: str
    state: str | None
    unit: str
    points: list[tuple[date, float]] = field(default_factory=list)
    basis: dict[str, Any] = field(default_factory=dict)

    @property
    def rows(self) -> int:
        return len(self.points)

    @property
    def dates(self) -> list[date]:
        return [day for day, _ in self.points]

    @property
    def values(self) -> list[float]:
        return [float(value) for _, value in self.points]

    @property
    def last_date(self) -> date | None:
        return self.points[-1][0] if self.points else None

    def signature(self) -> str:
        """Stable content signature so an artifact can be matched to its data."""
        import hashlib

        payload = "|".join(f"{day.isoformat()}:{round(value, 6)}" for day, value in self.points)
        return hashlib.sha256(
            f"{self.kind}:{self.crop_id}:{self.state or 'all'}:{payload}".encode("utf-8")
        ).hexdigest()


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _day(value: datetime | date | None) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        aware = _aware(value)
        return aware.date() if aware else None
    return value


def _bucket(bucket: dict[date, float], key: date | None, value: float | None) -> None:
    if key is None or value is None:
        return
    bucket[key] = bucket.get(key, 0.0) + float(value)


def resolve_crop(db: Session, *, crop_id: str | None = None, crop_name: str | None = None) -> Crop:
    crop: Crop | None = None
    if crop_id:
        crop = db.get(Crop, crop_id)
    if crop is None and crop_name:
        crop = db.execute(
            select(Crop).where(func.lower(Crop.name) == crop_name.strip().lower())
        ).scalar_one_or_none()
    if crop is None:
        raise NotFoundError(
            "Crop not found",
            code="crop_not_found",
            details={"crop_id": crop_id, "crop_name": crop_name},
        )
    return crop


def season_months(crop: Crop) -> set[int]:
    clean: set[int] = set()
    for value in crop.season_months or []:
        try:
            month = int(value)
        except (TypeError, ValueError):
            continue
        if 1 <= month <= 12:
            clean.add(month)
    return clean


# --------------------------------------------------------------------------- #
# series construction
# --------------------------------------------------------------------------- #
def daily_series(
    db: Session,
    *,
    kind: str,
    crop: Crop,
    state: str | None = None,
    days: int = MAX_SERIES_DAYS,
    now: datetime | None = None,
) -> Series:
    """Daily series for one forecast kind, built from real records only."""
    if kind not in FORECAST_KINDS:
        raise ValidationFailed(
            f"Unknown forecast kind '{kind}'", code="invalid_kind",
            details={"allowed": list(FORECAST_KINDS)},
        )
    now = now or utcnow()
    window_start = (now - timedelta(days=days)).date()
    series = Series(
        kind=kind,
        crop_id=crop.id,
        crop_name=crop.name,
        state=state,
        unit="NGN/kg" if kind == "price" else "kg",
    )

    supply: dict[date, float] = {}
    demand: dict[date, float] = {}
    counts = {"listings": 0, "planting_records": 0, "demand_requests": 0, "orders": 0, "price_observations": 0}

    if kind in {"supply", "surplus", "food_loss"}:
        listings = db.execute(
            select(ProduceListing).where(ProduceListing.crop_id == crop.id)
        ).scalars().all()
        for listing in listings:
            if state and listing.state and listing.state != state:
                continue
            day = _day(listing.harvest_date) or _day(listing.created_at)
            if day is None or day < window_start:
                continue
            _bucket(supply, day, listing.quantity_kg)
            counts["listings"] += 1
        plantings = db.execute(
            select(PlantingRecord).where(PlantingRecord.crop_id == crop.id)
        ).scalars().all()
        for record in plantings:
            day = _day(record.expected_harvest_on)
            if day is None or day < window_start:
                continue
            if day > (now + timedelta(days=MAX_HORIZON_DAYS)).date():
                continue
            _bucket(supply, day, record.expected_yield_kg)
            counts["planting_records"] += 1

    if kind in {"demand", "surplus", "food_loss"}:
        demands = db.execute(
            select(DemandRequest).where(DemandRequest.crop_id == crop.id)
        ).scalars().all()
        for row in demands:
            if state and row.state and row.state != state:
                continue
            day = _day(row.created_at)
            if day is None or day < window_start:
                continue
            _bucket(demand, day, row.quantity_kg)
            counts["demand_requests"] += 1
        orders = db.execute(
            select(Order).where(Order.crop_id == crop.id)
        ).scalars().all()
        for order in orders:
            day = _day(order.created_at)
            if day is None or day < window_start:
                continue
            _bucket(demand, day, order.quantity_kg)
            counts["orders"] += 1

    if kind == "supply":
        series.points = sorted(supply.items())
    elif kind == "demand":
        series.points = sorted(demand.items())
    elif kind in {"surplus", "food_loss"}:
        points: list[tuple[date, float]] = []
        for day in sorted(set(supply) | set(demand)):
            value = supply.get(day, 0.0) - demand.get(day, 0.0)
            if kind == "food_loss":
                value = max(value, 0.0)
            points.append((day, round(float(value), 3)))
        series.points = points
    else:  # price
        observations = db.execute(
            select(MarketPriceObservation).where(MarketPriceObservation.crop_id == crop.id)
        ).scalars().all()
        buckets: dict[date, list[float]] = {}
        for obs in observations:
            if state and obs.state != state:
                continue
            observed = _aware(obs.observed_at)
            if observed is None or observed.date() < window_start:
                continue
            factor, _ = unit_service.kg_per_unit(db, obs.unit, crop.id, crop.name)
            if not factor:
                continue
            buckets.setdefault(observed.date(), []).append(float(obs.price_per_unit) / factor)
            counts["price_observations"] += 1
        series.points = [
            (day, round(float(np.median(values)), 2)) for day, values in sorted(buckets.items())
        ]

    series.basis = {
        "kind": kind,
        "crop": crop.name,
        "crop_id": crop.id,
        "state_filter": state,
        "window_days": days,
        "window_start": window_start.isoformat(),
        "source_counts": counts,
        "row_count": series.rows,
        "first_date": series.points[0][0].isoformat() if series.points else None,
        "last_date": series.points[-1][0].isoformat() if series.points else None,
        "unit": series.unit,
        "source": {
            "supply": "produce_listings + planting_records",
            "demand": "demand_requests + orders",
            "price": "market_price_observations (median NGN/kg per day)",
            "surplus": "supply - demand per day",
            "food_loss": "max(supply - demand, 0) per day",
        }[kind],
    }
    return series


# --------------------------------------------------------------------------- #
# feature rows
# --------------------------------------------------------------------------- #
def feature_names(use_lags: bool) -> list[str]:
    return BASE_FEATURE_NAMES + (LAG_FEATURE_NAMES if use_lags else [])


def base_features(day: date, origin: date, crop: Crop, months: set[int]) -> list[float]:
    """Time/season/crop features that are known for any calendar date."""
    dow = day.weekday()
    month_angle = 2 * math.pi * (day.month - 1) / 12.0
    return [
        float((day - origin).days),
        math.sin(2 * math.pi * dow / 7.0),
        math.cos(2 * math.pi * dow / 7.0),
        math.sin(month_angle),
        math.cos(month_angle),
        1.0 if day.month in months else 0.0,
        float(crop.perishability_hours or 96) / 100.0,
    ]


def lag_features(previous: float | None, recent: list[float]) -> list[float]:
    lag_1 = float(previous) if previous is not None else 0.0
    window = recent[-3:] if recent else []
    rolling = float(np.mean(window)) if window else 0.0
    return [lag_1, rolling]


def training_matrix(series: Series, crop: Crop) -> tuple[np.ndarray, np.ndarray, date, set[int], list[str]]:
    """Design matrix with a time-ordered row per observed day."""
    origin = series.dates[0]
    months = season_months(crop)
    use_lags = series.rows >= LAG_MIN_ROWS
    names = feature_names(use_lags)
    rows: list[list[float]] = []
    history: list[float] = []
    for day, value in series.points:
        row = base_features(day, origin, crop, months)
        if use_lags:
            row += lag_features(history[-1] if history else None, history)
        history.append(float(value))
        rows.append(row)
    return np.array(rows, dtype=float), np.array(series.values, dtype=float), origin, months, names


def future_features(
    day: date,
    origin: date,
    crop: Crop,
    months: set[int],
    *,
    use_lags: bool,
    previous: float | None,
    recent: list[float],
) -> np.ndarray:
    row = base_features(day, origin, crop, months)
    if use_lags:
        row += lag_features(previous, recent)
    return np.array([row], dtype=float)
