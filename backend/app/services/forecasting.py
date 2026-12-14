"""Forecasting engine: feature engineering, trained models and honest fallbacks.

Everything here is computed from platform records:

* supply   -> ``produce_listings`` (quantity_kg by listing date) plus forward
  looking ``planting_records.expected_yield_kg`` on their expected harvest date
* demand   -> ``demand_requests`` plus ``orders`` (quantity_kg by date)
* price    -> ``market_price_observations`` (median NGN/kg per day)
* surplus  -> supply minus demand for the same day
* food_loss-> positive surplus (kg at risk of loss if unmatched)

Models are scikit-learn regressions (LinearRegression, Ridge, optional XGBoost)
trained on a **time-ordered** split, so the holdout is always the most recent
period and metrics are honest out-of-sample numbers. When there are too few
rows (or training fails) the engine returns a labelled ``rule_based`` estimate
with ``is_estimate=True``; it never presents an unsupported estimate as a
trained prediction.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.constants import CURRENCY
from app.core.errors import NotFoundError, ValidationFailed
from app.models import (
    Crop,
    DemandRequest,
    Forecast,
    MarketPriceObservation,
    ModelRegistry,
    Order,
    PlantingRecord,
    ProduceListing,
    User,
    utcnow,
)
from app.services import audit
from app.services import units as unit_service

FORECAST_KINDS = ("supply", "demand", "price", "surplus", "food_loss")
MIN_TRAIN_ROWS = 8
XGB_MIN_ROWS = 40
MIN_HOLDOUT = 2
MAX_HORIZON_DAYS = 180
MAX_SERIES_DAYS = 180
DRIFT_WARNING_MAPE = 0.15
DRIFT_ALERT_MAPE = 0.30
INTERVAL_Z = 1.2816  # 80% two-sided normal interval, documented constant


# --------------------------------------------------------------------------- #
# series construction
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


def resolve_crop(db: Session, *, crop_id: str | None = None, crop_name: str | None = None) -> Crop:
    crop: Crop | None = None
    if crop_id:
        crop = db.get(Crop, crop_id)
    if crop is None and crop_name:
        crop = db.execute(
            select(Crop).where(func.lower(Crop.name) == crop_name.strip().lower())
        ).scalar_one_or_none()
    if crop is None:
        raise NotFoundError("Crop not found", code="crop_not_found",
                            details={"crop_id": crop_id, "crop_name": crop_name})
    return crop


@dataclass
class Series:
    kind: str
    crop_name: str
    state: str | None
    unit: str
    points: list[tuple[date, float, str]] = field(default_factory=list)
    basis: dict[str, Any] = field(default_factory=dict)

    @property
    def rows(self) -> int:
        return len(self.points)


def _bucket_sum(bucket: dict[date, float], key: date | None, value: float | None) -> None:
    if key is None or value is None:
        return
    bucket[key] = bucket.get(key, 0.0) + float(value)


def daily_series(
    db: Session,
    *,
    kind: str,
    crop: Crop,
    state: str | None = None,
    days: int = MAX_SERIES_DAYS,
    now: datetime | None = None,
) -> Series:
    now = now or utcnow()
    window_start = (now - timedelta(days=days)).date()
    unit = "NGN/kg" if kind == "price" else "kg"
    series = Series(kind=kind, crop_name=crop.name, state=state, unit=unit)

    supply: dict[date, float] = {}
    demand: dict[date, float] = {}
    listing_rows = db.execute(
        select(ProduceListing).where(ProduceListing.crop_id == crop.id)
    ).scalars().all()
    listing_used = 0
    for listing in listing_rows:
        if state and listing.state and listing.state != state:
            continue
        day = _day(listing.harvest_date) or _day(listing.created_at)
        if day is None:
            continue
        if day < window_start:
            continue
        _bucket_sum(supply, day, listing.quantity_kg)
        listing_used += 1

    harvest_rows = db.execute(
        select(PlantingRecord).where(PlantingRecord.crop_id == crop.id)
    ).scalars().all()
    harvest_used = 0
    for record in harvest_rows:
        day = _day(record.expected_harvest_on)
        if day is None or day < window_start:
            continue
        if day > (now + timedelta(days=MAX_HORIZON_DAYS)).date():
            continue
        _bucket_sum(supply, day, record.expected_yield_kg)
        harvest_used += 1

    demand_rows = db.execute(
        select(DemandRequest).where(DemandRequest.crop_id == crop.id)
    ).scalars().all()
    demand_used = 0
    for row in demand_rows:
        if state and row.state and row.state != state:
            continue
        day = _day(row.created_at)
        if day is None or day < window_start:
            continue
        _bucket_sum(demand, day, row.quantity_kg)
        demand_used += 1

    order_rows = db.execute(
        select(Order).where(Order.crop_id == crop.id)
    ).scalars().all()
    order_used = 0
    for order in order_rows:
        day = _day(order.created_at)
        if day is None or day < window_start:
            continue
        _bucket_sum(demand, day, order.quantity_kg)
        order_used += 1

    if kind == "supply":
        series.points = [(day, value, "listings+planting_records") for day, value in sorted(supply.items())]
    elif kind == "demand":
        series.points = [(day, value, "demand_requests+orders") for day, value in sorted(demand.items())]
    elif kind in {"surplus", "food_loss"}:
        days_union = sorted(set(supply) | set(demand))
        points = []
        for day in days_union:
            value = supply.get(day, 0.0) - demand.get(day, 0.0)
            if kind == "food_loss":
                value = max(value, 0.0)
            points.append((day, round(value, 3), "supply_minus_demand"))
        series.points = points
    elif kind == "price":
        price_rows = db.execute(
            select(MarketPriceObservation).where(MarketPriceObservation.crop_id == crop.id)
        ).scalars().all()
        buckets: dict[date, list[float]] = {}
        for obs in price_rows:
            if state and obs.state != state:
                continue
            observed = _aware(obs.observed_at)
            if observed is None or observed.date() < window_start:
                continue
            factor, _ = unit_service.kg_per_unit(db, obs.unit, crop.id, crop.name)
            if not factor:
                continue
            buckets.setdefault(observed.date(), []).append(float(obs.price_per_unit) / factor)
        series.points = [
            (day, round(float(np.median(values)), 2), "market_price_observations")
            for day, values in sorted(buckets.items())
        ]
        series.basis["samples"] = sum(len(v) for v in buckets.values())
    else:  # pragma: no cover - guarded by the router
        raise ValidationFailed(f"Unknown forecast kind '{kind}'", code="invalid_kind",
                               details={"allowed": FORECAST_KINDS})

    series.basis.update({
        "listings": listing_used,
        "planting_records": harvest_used,
        "demand_requests": demand_used,
        "orders": order_used,
        "window_days": days,
        "window_start": window_start.isoformat(),
        "state_filter": state,
        "crop": crop.name,
    })
    return series


# --------------------------------------------------------------------------- #
# features + fitting
# --------------------------------------------------------------------------- #
def _season_months(crop: Crop) -> set[int]:
    months = crop.season_months or []
    clean: set[int] = set()
    for value in months:
        try:
            clean.add(int(value))
        except (TypeError, ValueError):
            continue
    return clean


def _feature_row(day: date, origin: date, crop: Crop, months: set[int]) -> list[float]:
    dow = day.weekday()
    return [
        float((day - origin).days),
        math.sin(2 * math.pi * dow / 7.0),
        math.cos(2 * math.pi * dow / 7.0),
        float(day.month),
        1.0 if day.month in months else 0.0,
        float(crop.perishability_hours or 96) / 100.0,
    ]


FEATURE_NAMES = ["day_index", "dow_sin", "dow_cos", "month", "in_season", "perishability_index"]


def _metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, Any]:
    if len(y_true) == 0:
        return {"mae": None, "mape": None, "r2": None, "holdout_rows": 0}
    errors = np.abs(y_true - y_pred)
    mae = float(np.mean(errors))
    non_zero = y_true != 0
    mape = float(np.mean(errors[non_zero] / np.abs(y_true[non_zero]))) if non_zero.any() else None
    ss_res = float(np.sum((y_true - y_pred) ** 2))
    ss_tot = float(np.sum((y_true - np.mean(y_true)) ** 2))
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 and len(y_true) > 1 else None
    return {
        "mae": round(mae, 3),
        "mape": round(mape, 4) if mape is not None else None,
        "r2": round(r2, 4) if r2 is not None else None,
        "holdout_rows": int(len(y_true)),
    }


@dataclass
class FitResult:
    algorithm: str
    value: float | None
    lower: float | None
    upper: float | None
    confidence: float
    metrics: dict[str, Any]
    features: dict[str, Any]
    is_estimate: bool
    notes: list[str]
    target_date: date
    algorithm_family: str = "rule_based"


def _rule_based(series: Series, crop: Crop, target_date: date) -> FitResult:
    values = [value for _, value, _ in series.points]
    months = _season_months(crop)
    in_season = target_date.month in months
    notes = [
        f"rule_based fallback: {len(values)} row(s) available, minimum for training is {MIN_TRAIN_ROWS}.",
        "Basis: mean of the most recent observations adjusted by crop season calendar.",
    ]
    if values:
        window = values[-14:]
        base = float(np.mean(window))
        if series.kind in {"supply", "price"}:
            base *= 1.08 if in_season else 0.92
            notes.append(f"Seasonal adjustment applied ({'in' if in_season else 'out of'} season for {crop.name}).")
        value = max(base, 0.0) if series.kind != "price" else max(base, 0.0)
        spread = float(np.std(window)) if len(window) > 1 else base * 0.1
        spread = spread or base * 0.1 or 1.0
    else:
        value = 0.0
        spread = 0.0
        notes.append("No records in the window; the forecast is a zero baseline, not an observation.")
    confidence = 0.30 if values else 0.1
    if series.kind == "price" and values:
        confidence = 0.35
    return FitResult(
        algorithm="rule_based",
        value=round(value, 3),
        lower=round(max(value - spread, 0.0), 3),
        upper=round(value + spread, 3),
        confidence=confidence,
        metrics={
            "train_rows": len(values),
            "holdout_rows": 0,
            "mae": None,
            "mape": None,
            "r2": None,
            "method": "rule_based_recent_mean",
            "seasonal_month": in_season,
            "minimum_rows_for_training": MIN_TRAIN_ROWS,
        },
        features={"basis": series.basis, "feature_names": []},
        is_estimate=True,
        notes=notes,
        target_date=target_date,
        algorithm_family="rule_based",
    )


def _prepare_matrix(series: Series, crop: Crop):
    origin = series.points[0][0]
    months = _season_months(crop)
    X = np.array([_feature_row(day, origin, crop, months) for day, _, _ in series.points], dtype=float)
    y = np.array([value for _, value, _ in series.points], dtype=float)
    return X, y, origin, months


def train_series(series: Series, crop: Crop, *, horizon_days: int, now: datetime | None = None) -> FitResult:
    now = now or utcnow()
    horizon_days = max(1, min(int(horizon_days), MAX_HORIZON_DAYS))
    target_date = (now + timedelta(days=horizon_days)).date()

    if series.rows < MIN_TRAIN_ROWS:
        return _rule_based(series, crop, target_date)

    X, y, origin, months = _prepare_matrix(series, crop)
    holdout = max(MIN_HOLDOUT, len(y) // 5)
    if len(y) - holdout < 3:
        return _rule_based(series, crop, target_date)

    X_train, X_test = X[:-holdout], X[-holdout:]
    y_train, y_test = y[:-holdout], y[-holdout:]
    target_features = np.array([_feature_row(target_date, origin, crop, months)], dtype=float)

    candidates: list[tuple[str, str, Any]] = []
    try:
        from sklearn.linear_model import LinearRegression, Ridge

        candidates.append(("linear_regression", "sklearn", LinearRegression()))
        candidates.append(("ridge", "sklearn", Ridge(alpha=1.0)))
    except Exception as exc:  # pragma: no cover - sklearn is a pinned dependency
        return FitResult(
            algorithm="rule_based", value=None, lower=None, upper=None, confidence=0.2,
            metrics={"error": f"sklearn unavailable: {exc}"}, features={},
            is_estimate=True, notes=["scikit-learn unavailable; no trained model."],
            target_date=target_date,
        )

    if len(y) >= XGB_MIN_ROWS:
        try:  # optional: only when there is enough history for a boosted model
            from xgboost import XGBRegressor

            candidates.append((
                "xgboost", "xgboost",
                XGBRegressor(n_estimators=150, max_depth=3, learning_rate=0.08,
                             subsample=0.9, random_state=0, verbosity=0),
            ))
        except Exception:  # pragma: no cover - optional dependency
            pass

    best: dict[str, Any] | None = None
    for name, family, model in candidates:
        try:
            model.fit(X_train, y_train)
            predicted_test = np.asarray(model.predict(X_test), dtype=float)
            metrics = _metrics(y_test, predicted_test)
            score = metrics["mae"] if metrics["mae"] is not None else float("inf")
            if metrics["r2"] is not None:
                score = score * (2.0 - metrics["r2"])
            if best is None or score < best["score"]:
                best = {"name": name, "family": family, "model": model,
                        "metrics": metrics, "score": score}
        except Exception as exc:  # pragma: no cover - defensive
            continue

    if best is None:
        fallback = _rule_based(series, crop, target_date)
        fallback.notes.append("All candidate models failed to train; using the rule_based fallback.")
        return fallback

    model = best["model"]
    predicted = float(np.asarray(model.predict(target_features), dtype=float)[0])
    predicted = max(predicted, 0.0)

    train_pred = np.asarray(model.predict(X_train), dtype=float)
    residuals = np.concatenate([y_train - train_pred, y_test - np.asarray(model.predict(X_test), dtype=float)])
    sigma = float(np.std(residuals)) if residuals.size else 0.0
    if sigma == 0.0:
        sigma = max(abs(predicted) * 0.05, 0.5)
    r2 = best["metrics"].get("r2")
    confidence = 0.35 + 0.45 * max(min(float(r2 or 0.0), 1.0), 0.0) + min(0.10, len(y) / 400.0)
    confidence = round(min(confidence, 0.85), 3)
    notes = [
        f"Trained on {len(y_train)} of {len(y)} rows with a time-ordered holdout of {len(y_test)} row(s).",
        f"Interval is +/-{INTERVAL_Z} x residual standard deviation ({round(sigma, 2)}).",
    ]
    if best["metrics"].get("mape") is None:
        notes.append("MAPE unavailable (holdout contains zero-valued targets).")
    return FitResult(
        algorithm=best["name"],
        value=round(predicted, 3),
        lower=round(max(predicted - INTERVAL_Z * sigma, 0.0), 3),
        upper=round(predicted + INTERVAL_Z * sigma, 3),
        confidence=confidence,
        metrics={**best["metrics"], "train_rows": int(len(y_train)),
                 "total_rows": int(len(y)), "sigma": round(sigma, 3),
                 "interval": "80% residual interval (z=1.2816)"},
        features={
            "feature_names": FEATURE_NAMES,
            "origin_date": origin.isoformat(),
            "target_date": target_date.isoformat(),
            "in_season": target_date.month in months,
            "basis": series.basis,
            "row_count": series.rows,
        },
        is_estimate=False,
        notes=notes,
        target_date=target_date,
        algorithm_family=best["family"],
    )


# --------------------------------------------------------------------------- #
# registry
# --------------------------------------------------------------------------- #
def model_key(kind: str, crop_name: str, state: str | None) -> str:
    return f"{kind}:{crop_name}:{state or 'all'}"


def register_model(
    db: Session,
    *,
    name: str,
    algorithm: str,
    metrics: dict[str, Any],
    notes: str | None = None,
    is_active: bool = True,
) -> ModelRegistry:
    existing = db.execute(
        select(ModelRegistry).where(ModelRegistry.name == name)
    ).scalars().all()
    version = f"1.0.{len(existing) + 1}"
    for row in existing:
        row.is_active = False
    entry = ModelRegistry(
        name=name, version=version, algorithm=algorithm, metrics=metrics,
        trained_at=utcnow(), is_active=is_active, notes=notes,
    )
    db.add(entry)
    db.flush()
    return entry


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #
def run_forecast(
    db: Session,
    *,
    kind: str,
    crop_id: str | None = None,
    crop_name: str | None = None,
    state: str | None = None,
    horizon_days: int = 7,
    actor: User | None = None,
    is_demo: bool = False,
    ip_address: str | None = None,
    request_id: str | None = None,
) -> tuple[Forecast, dict[str, Any]]:
    if kind not in FORECAST_KINDS:
        raise ValidationFailed(f"Unknown forecast kind '{kind}'", code="invalid_kind",
                               details={"allowed": list(FORECAST_KINDS)})
    crop = resolve_crop(db, crop_id=crop_id, crop_name=crop_name)
    horizon_days = max(1, min(int(horizon_days), MAX_HORIZON_DAYS))

    series = daily_series(db, kind=kind, crop=crop, state=state)
    fit = train_series(series, crop, horizon_days=horizon_days)

    name = model_key(kind, crop.name, state)
    registry = register_model(
        db, name=name, algorithm=fit.algorithm,
        metrics={**fit.metrics, "kind": kind, "confidence": fit.confidence},
        notes="; ".join(fit.notes),
    )
    unit = "NGN/kg" if kind == "price" else "kg"
    forecast = Forecast(
        kind=kind, crop_id=crop.id, crop_name=crop.name, state=state,
        horizon_days=horizon_days, target_date=fit.target_date,
        value=float(fit.value or 0.0), unit=unit,
        lower_bound=fit.lower, upper_bound=fit.upper, confidence=fit.confidence,
        model_name=name, model_version=registry.version,
        metrics={**fit.metrics, "algorithm": fit.algorithm, "algorithm_family": fit.algorithm_family},
        features={**fit.features, "notes": fit.notes},
        is_demo=is_demo,
        notes="; ".join(fit.notes),
    )
    db.add(forecast)
    db.flush()
    audit.record(
        db, action="forecast.created", entity_type="forecast", entity_id=forecast.id,
        actor=actor, after=audit.snapshot(forecast),
        ip_address=ip_address, request_id=request_id,
    )
    return forecast, forecast_payload(db, forecast)


def train_forecast(
    db: Session,
    *,
    kind: str,
    crop_id: str | None = None,
    crop_name: str | None = None,
    state: str | None = None,
    horizon_days: int = 7,
    actor: User | None = None,
    ip_address: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    if kind not in FORECAST_KINDS:
        raise ValidationFailed(f"Unknown forecast kind '{kind}'", code="invalid_kind",
                               details={"allowed": list(FORECAST_KINDS)})
    crop = resolve_crop(db, crop_id=crop_id, crop_name=crop_name)
    series = daily_series(db, kind=kind, crop=crop, state=state)
    fit = train_series(series, crop, horizon_days=horizon_days)
    name = model_key(kind, crop.name, state)
    registry = register_model(
        db, name=name, algorithm=fit.algorithm,
        metrics={**fit.metrics, "kind": kind, "confidence": fit.confidence},
        notes="; ".join(fit.notes),
    )
    audit.record(
        db, action="forecast.model.trained", entity_type="model_registry", entity_id=registry.id,
        actor=actor, after=audit.snapshot(registry), ip_address=ip_address, request_id=request_id,
    )
    return {
        "registry_id": registry.id,
        "name": registry.name,
        "version": registry.version,
        "algorithm": registry.algorithm,
        "trained_at": registry.trained_at.isoformat() if registry.trained_at else None,
        "metrics": registry.metrics,
        "rows": series.rows,
        "minimum_rows_for_training": MIN_TRAIN_ROWS,
        "is_estimate": fit.is_estimate,
        "notes": fit.notes,
        "feature_names": FEATURE_NAMES,
    }


def forecast_payload(db: Session, forecast: Forecast) -> dict[str, Any]:
    return {
        "id": forecast.id,
        "kind": forecast.kind,
        "crop_id": forecast.crop_id,
        "crop_name": forecast.crop_name,
        "state": forecast.state,
        "horizon_days": forecast.horizon_days,
        "target_date": forecast.target_date.isoformat() if forecast.target_date else None,
        "value": float(forecast.value),
        "unit": forecast.unit,
        "lower_bound": forecast.lower_bound,
        "upper_bound": forecast.upper_bound,
        "confidence": forecast.confidence,
        "model_name": forecast.model_name,
        "model_version": forecast.model_version,
        "metrics": forecast.metrics or {},
        "features": forecast.features or {},
        "generated_at": forecast.generated_at.isoformat() if forecast.generated_at else None,
        "is_demo": bool(forecast.is_demo),
        "is_estimate": (forecast.metrics or {}).get("algorithm_family") == "rule_based",
        "notes": forecast.notes,
    }


def list_query(*, kind: str | None = None, crop_id: str | None = None, state: str | None = None):
    stmt = select(Forecast)
    if kind:
        stmt = stmt.where(Forecast.kind == kind)
    if crop_id:
        stmt = stmt.where(Forecast.crop_id == crop_id)
    if state:
        stmt = stmt.where(Forecast.state == state)
    return stmt.order_by(Forecast.generated_at.desc())


def get_forecast(db: Session, forecast_id: str) -> Forecast:
    forecast = db.get(Forecast, forecast_id)
    if forecast is None:
        raise NotFoundError("Forecast not found", code="forecast_not_found")
    return forecast


# --------------------------------------------------------------------------- #
# drift monitoring
# --------------------------------------------------------------------------- #
def _actual_for(db: Session, kind: str, crop: Crop, state: str | None, day: date) -> float | None:
    if kind == "price":
        rows = db.execute(
            select(MarketPriceObservation).where(MarketPriceObservation.crop_id == crop.id)
        ).scalars().all()
        values = []
        for obs in rows:
            observed = _aware(obs.observed_at)
            if observed is None or abs((observed.date() - day).days) > 3:
                continue
            if state and obs.state != state:
                continue
            factor, _ = unit_service.kg_per_unit(db, obs.unit, crop.id, crop.name)
            if factor:
                values.append(float(obs.price_per_unit) / factor)
        return round(float(np.median(values)), 2) if values else None

    if kind in {"supply", "surplus", "food_loss"}:
        total = 0.0
        found = False
        for listing in db.execute(select(ProduceListing).where(ProduceListing.crop_id == crop.id)).scalars().all():
            listing_day = _day(listing.harvest_date) or _day(listing.created_at)
            if listing_day == day:
                total += float(listing.quantity_kg or 0)
                found = True
        if not found:
            return None
        if kind == "supply":
            return round(total, 3)
        demand = _actual_for(db, "demand", crop, state, day) or 0.0
        diff = total - demand
        return round(max(diff, 0.0) if kind == "food_loss" else diff, 3)

    if kind == "demand":
        total = 0.0
        found = False
        for row in db.execute(select(DemandRequest).where(DemandRequest.crop_id == crop.id)).scalars().all():
            if _day(row.created_at) == day:
                total += float(row.quantity_kg or 0)
                found = True
        for order in db.execute(select(Order).where(Order.crop_id == crop.id)).scalars().all():
            if _day(order.created_at) == day:
                total += float(order.quantity_kg or 0)
                found = True
        return round(total, 3) if found else None
    return None


def drift_report(db: Session, name: str, *, limit: int = 10) -> dict[str, Any]:
    rows = db.execute(
        select(Forecast).where(Forecast.model_name == name, Forecast.target_date.is_not(None))
        .order_by(Forecast.generated_at.desc()).limit(50)
    ).scalars().all()
    today = utcnow().date()
    comparisons: list[dict[str, Any]] = []
    errors: list[float] = []
    for forecast in rows:
        if forecast.target_date is None or forecast.target_date > today:
            continue
        crop = db.get(Crop, forecast.crop_id) if forecast.crop_id else None
        if crop is None:
            continue
        actual = _actual_for(db, forecast.kind, crop, forecast.state, forecast.target_date)
        if actual is None or actual == 0:
            continue
        error = abs(float(forecast.value) - actual) / abs(actual)
        errors.append(error)
        comparisons.append({
            "forecast_id": forecast.id,
            "target_date": forecast.target_date.isoformat(),
            "predicted": float(forecast.value),
            "actual": actual,
            "absolute_pct_error": round(error, 4),
        })
        if len(comparisons) >= limit:
            break
    if not errors:
        return {
            "model_name": name,
            "status": "insufficient_history",
            "samples": 0,
            "mape": None,
            "thresholds": {"warning": DRIFT_WARNING_MAPE, "drift": DRIFT_ALERT_MAPE},
            "comparisons": [],
            "notes": "No matured forecast has a matching actual yet.",
        }
    mape = float(np.mean(errors))
    status = "drift" if mape >= DRIFT_ALERT_MAPE else "warning" if mape >= DRIFT_WARNING_MAPE else "ok"
    return {
        "model_name": name,
        "status": status,
        "samples": len(errors),
        "mape": round(mape, 4),
        "thresholds": {"warning": DRIFT_WARNING_MAPE, "drift": DRIFT_ALERT_MAPE},
        "comparisons": comparisons,
        "notes": "MAPE compares matured forecasts with observed outcomes; drift is flagged, not auto-corrected.",
    }


def registry_payload(db: Session, entry: ModelRegistry, *, include_drift: bool = True) -> dict[str, Any]:
    payload = {
        "id": entry.id,
        "name": entry.name,
        "version": entry.version,
        "algorithm": entry.algorithm,
        "trained_at": entry.trained_at.isoformat() if entry.trained_at else None,
        "metrics": entry.metrics or {},
        "artifact_path": entry.artifact_path,
        "is_active": bool(entry.is_active),
        "notes": entry.notes,
    }
    if include_drift:
        payload["drift"] = drift_report(db, entry.name)
    return payload
