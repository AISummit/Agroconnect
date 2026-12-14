"""Forecast generation and persistence (serving layer).

``run_forecast`` builds a real daily series from the database, loads the
persisted model artifact when the series is unchanged (otherwise fits a new
seeded model), writes the prediction series, interval and caveats to a
``forecasts`` row, and returns a payload whose ``method`` field states plainly
whether a trained model (``trained_model``) or the documented rule baseline
(``baseline_rule``) produced it.

Reproducibility: every prediction payload carries the model coefficients (or
baseline rule memory) plus the training-data signature stored in the artifact,
so the same series and artifact reproduce the same numbers.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import NotFoundError, ValidationFailed
from app.ml import features, registry, train
from app.models import Crop, Forecast, User, utcnow
from app.services import audit

MAX_HORIZON_DAYS = features.MAX_HORIZON_DAYS
METHOD_TRAINED = train.METHOD_TRAINED
METHOD_BASELINE = train.METHOD_BASELINE


def _clamp_horizon(horizon_days: int) -> int:
    return max(1, min(int(horizon_days), MAX_HORIZON_DAYS))


def _load_or_fit(
    db: Session,
    *,
    series: features.Series,
    crop: Crop,
    name: str,
    horizon_days: int,
) -> tuple[train.FitResult, registry.ModelRegistry, str, dict[str, Any]]:
    """Return (fit, registry entry, data signature, artifact-ish parameters).

    A stored artifact is reused only when it belongs to the same daily series
    (matching signature) and can be reconstructed (linear families); otherwise
    the model is retrained and the registry row is upserted.
    """
    data_hash = series.signature()
    entry = registry.active_entry(db, name)
    artifact = registry.read_artifact(entry)

    if artifact and artifact.get("data_hash") == data_hash and entry is not None:
        algorithm = str(artifact.get("algorithm") or entry.algorithm)
        if algorithm in registry.LINEAR_ALGORITHMS:
            try:
                metrics = {
                    **(artifact.get("metrics") or {}),
                    "confidence": artifact.get("confidence"),
                    "sigma": artifact.get("sigma"),
                }
                fit = train.fit_from_parameters(
                    artifact.get("parameters") or {}, metrics,
                    artifact.get("feature_names") or [], algorithm,
                )
                fit.origin = series.dates[0] if series.points else None
                fit.months = features.season_months(crop)
                fit.baseline_value = None
                return fit, entry, data_hash, artifact.get("parameters") or {}
            except Exception:  # pragma: no cover - fall back to a fresh fit
                pass

    fit = train.fit_series(series, crop, horizon_days=horizon_days)
    parameters = train.model_parameters(fit)
    entry = registry.upsert_model(
        db,
        name=name,
        algorithm=fit.algorithm,
        metrics=fit.metrics,
        feature_names=fit.feature_names,
        method=fit.method,
        parameters=parameters,
        data_hash=data_hash,
        confidence=fit.confidence,
        sigma=fit.sigma,
        notes="; ".join(fit.notes),
        rows=series.rows,
        basis=series.basis,
    )
    return fit, entry, data_hash, parameters


def forecast_series(
    fit: train.FitResult,
    series: features.Series,
    crop: Crop,
    *,
    horizon_days: int,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Predicted value per future day with an 80% residual interval."""
    now = now or utcnow()
    start = series.last_date or now.date()
    origin = fit.origin or start
    months = fit.months or features.season_months(crop)
    history = list(series.values[-3:])
    previous = series.values[-1] if series.points else None

    rows: list[dict[str, Any]] = []
    for step in range(1, horizon_days + 1):
        day = start + timedelta(days=step)
        if fit.trained and fit.model is not None:
            matrix = features.future_features(
                day, origin, crop, months,
                use_lags=fit.use_lags, previous=previous, recent=history,
            )
            raw = float(fit.model.predict(matrix)[0])
        else:
            raw = float(fit.baseline_value or 0.0)
        value = round(max(raw, 0.0), 3)
        spread = train.INTERVAL_Z * max(float(fit.sigma or 0.0), 0.0)
        rows.append({
            "date": day.isoformat(),
            "value": value,
            "lower": round(max(value - spread, 0.0), 3),
            "upper": round(value + spread, 3),
            "is_estimate": True,
        })
        previous = value
        history.append(value)
    return rows


def _caveats(
    fit: train.FitResult,
    series: features.Series,
    *,
    horizon_days: int,
    state: str | None,
    loaded: bool,
) -> list[str]:
    caveats = [
        "Predictions are model outputs, not observations: treat them as estimates.",
        (
            f"Input: {series.rows} daily row(s) of {series.basis.get('source')} "
            f"({series.basis.get('first_date')} to {series.basis.get('last_date')})."
        ),
        f"Horizon: {horizon_days} day(s); the 80% interval comes from residual spread, "
        "which assumes future errors resemble past ones.",
    ]
    if not state:
        caveats.append("No state filter was applied, so the series spans all states.")
    if fit.method == METHOD_BASELINE:
        caveats.append(
            f"method=baseline_rule: fewer than {features.MIN_TRAIN_ROWS} rows, so a "
            "documented recent-mean rule was used instead of a trained model."
        )
    else:
        caveats.append(
            f"method=trained_model: {fit.algorithm} with out-of-sample metrics "
            f"(MAE={fit.metrics.get('mae')}, RMSE={fit.metrics.get('rmse')}, "
            f"MAPE={fit.metrics.get('mape')})."
        )
        if fit.use_lags:
            caveats.append(
                "Multi-step predictions are recursive: each predicted day feeds the "
                "lag-1 feature of the next, so uncertainty grows with the horizon."
            )
    if loaded:
        caveats.append("The model was reloaded from its persisted artifact (same training data).")
    if settings.demo_mode:
        caveats.append("Demo-labelled records may be part of the training series.")
    return caveats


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
    if kind not in features.FORECAST_KINDS:
        raise ValidationFailed(
            f"Unknown forecast kind '{kind}'", code="invalid_kind",
            details={"allowed": list(features.FORECAST_KINDS)},
        )
    crop = features.resolve_crop(db, crop_id=crop_id, crop_name=crop_name)
    horizon = _clamp_horizon(horizon_days)
    series = features.daily_series(db, kind=kind, crop=crop, state=state)
    name = registry.model_key(kind, crop.name, state)

    fit, entry, data_hash, parameters = _load_or_fit(
        db, series=series, crop=crop, name=name, horizon_days=horizon,
    )
    loaded = fit.reused
    rows = forecast_series(fit, series, crop, horizon_days=horizon)
    values = [row["value"] for row in rows] or [0.0]
    caveats = _caveats(fit, series, horizon_days=horizon, state=state, loaded=loaded)
    confidence_interval = {
        "level": 0.8,
        "lower": min((row["lower"] for row in rows), default=None),
        "upper": max((row["upper"] for row in rows), default=None),
        "basis": "residual standard deviation x 1.2816 (80% two-sided)",
    }
    metrics = {
        **fit.metrics,
        "method": fit.method,
        "algorithm": fit.algorithm,
        "algorithm_family": fit.algorithm_family,
        "confidence": fit.confidence,
        "sigma": fit.sigma,
        "kind": kind,
        "horizon_days": horizon,
        "data_hash": data_hash,
        "rows": series.rows,
    }

    forecast = Forecast(
        kind=kind,
        crop_id=crop.id,
        crop_name=crop.name,
        state=state,
        horizon_days=horizon,
        target_date=date.fromisoformat(rows[-1]["date"]) if rows else None,
        value=round(sum(values) / len(values), 3),
        unit=series.unit,
        lower_bound=confidence_interval["lower"],
        upper_bound=confidence_interval["upper"],
        confidence=fit.confidence,
        model_name=name,
        model_version=entry.version,
        metrics=metrics,
        features={
            "method": fit.method,
            "feature_names": fit.feature_names,
            "series": rows,
            "training": series.basis,
            "model": parameters,
            "data_hash": data_hash,
            "loaded_from_artifact": loaded,
            "caveats": caveats,
        },
        is_demo=bool(is_demo),
        notes="; ".join(caveats)[:900],
    )
    db.add(forecast)
    db.flush()
    audit.record(
        db,
        action="forecast.created",
        entity_type="forecast",
        entity_id=forecast.id,
        actor=actor,
        after=audit.snapshot(forecast),
        ip_address=ip_address,
        request_id=request_id,
    )
    return forecast, forecast_payload(forecast)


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
    """Retrain (never reuse) and upsert the registry row with real metrics."""
    if kind not in features.FORECAST_KINDS:
        raise ValidationFailed(
            f"Unknown forecast kind '{kind}'", code="invalid_kind",
            details={"allowed": list(features.FORECAST_KINDS)},
        )
    crop = features.resolve_crop(db, crop_id=crop_id, crop_name=crop_name)
    horizon = _clamp_horizon(horizon_days)
    series = features.daily_series(db, kind=kind, crop=crop, state=state)
    fit = train.fit_series(series, crop, horizon_days=horizon)
    parameters = train.model_parameters(fit)
    name = registry.model_key(kind, crop.name, state)
    entry = registry.upsert_model(
        db,
        name=name,
        algorithm=fit.algorithm,
        metrics=fit.metrics,
        feature_names=fit.feature_names,
        method=fit.method,
        parameters=parameters,
        data_hash=series.signature(),
        confidence=fit.confidence,
        sigma=fit.sigma,
        notes="; ".join(fit.notes),
        rows=series.rows,
        basis=series.basis,
    )
    audit.record(
        db,
        action="forecast.model.trained",
        entity_type="model_registry",
        entity_id=entry.id,
        actor=actor,
        after=audit.snapshot(entry),
        ip_address=ip_address,
        request_id=request_id,
    )
    insufficiency = None
    if not fit.trained:
        insufficiency = (
            f"insufficient data: {series.rows} daily row(s) available, "
            f"{features.MIN_TRAIN_ROWS} needed for a time-ordered train/holdout split; "
            "the labelled baseline_rule was registered instead."
        )
    return {
        "registry_id": entry.id,
        "name": entry.name,
        "version": entry.version,
        "algorithm": entry.algorithm,
        "method": fit.method,
        "trained": fit.trained,
        "trained_at": entry.trained_at.isoformat() if entry.trained_at else None,
        "metrics": entry.metrics or {},
        "rows": series.rows,
        "minimum_rows_for_training": features.MIN_TRAIN_ROWS,
        "insufficiency": insufficiency,
        "is_estimate": not fit.trained,
        "notes": fit.notes,
        "feature_names": fit.feature_names,
        "artifact_path": entry.artifact_path,
        "data_hash": series.signature(),
    }


def forecast_payload(forecast: Forecast) -> dict[str, Any]:
    metrics = forecast.metrics or {}
    stored_features = forecast.features or {}
    method = stored_features.get("method") or metrics.get("method") or METHOD_BASELINE
    series_rows = stored_features.get("series") or []
    confidence_interval = {
        "level": 0.8,
        "lower": forecast.lower_bound,
        "upper": forecast.upper_bound,
        "basis": "residual standard deviation x 1.2816 (80% two-sided)",
    }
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
        "confidence_interval": confidence_interval,
        "confidence": float(forecast.confidence or 0.0),
        "model_name": forecast.model_name,
        "model_version": forecast.model_version,
        "method": method,
        "metrics": metrics,
        "features": stored_features,
        "series": series_rows,
        "caveats": stored_features.get("caveats", []),
        "data_points": int(metrics.get("rows") or len(stored_features.get("training", {}).get("source_counts", {})) or 0),
        "data_hash": stored_features.get("data_hash"),
        "generated_at": forecast.generated_at.isoformat() if forecast.generated_at else None,
        "is_demo": bool(forecast.is_demo),
        "is_estimate": method != METHOD_TRAINED,
        "notes": forecast.notes,
    }


def list_query(*, kind: str | None = None, crop_id: str | None = None, state: str | None = None) -> Select:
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


def now_utc() -> datetime:  # pragma: no cover - small helper kept for symmetry
    return datetime.now(timezone.utc)
