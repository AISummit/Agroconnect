"""Model fitting for AGROCONNECT forecasting.

A scikit-learn regression is trained on a **time-ordered** split: the holdout is
always the most recent days, so the reported MAE/RMSE/MAPE are out-of-sample and
honest. When there is not enough history (or every candidate model fails) the
engine returns a documented rule-based baseline explicitly labelled
``method="baseline_rule"``; it never presents an untrained guess as a model.

All models are seeded, so a fit over the same daily series produces the same
numbers (reproducibility is also recorded as a data signature on the artifact).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np

from app.ml import features

MIN_HOLDOUT = 2
MIN_TRAIN_AFTER_HOLDOUT = 4
FOREST_MIN_ROWS = 12
INTERVAL_Z = 1.2816  # 80% two-sided normal interval (documented constant)
METHOD_TRAINED = "trained_model"
METHOD_BASELINE = "baseline_rule"


@dataclass
class FitResult:
    method: str
    algorithm: str
    algorithm_family: str
    metrics: dict[str, Any]
    feature_names: list[str]
    confidence: float
    sigma: float
    notes: list[str]
    model: Any | None = None
    origin: date | None = None
    use_lags: bool = False
    months: set[int] = field(default_factory=set)
    baseline_value: float | None = None
    reused: bool = False

    @property
    def trained(self) -> bool:
        return self.method == METHOD_TRAINED


# --------------------------------------------------------------------------- #
# metrics
# --------------------------------------------------------------------------- #
def evaluate(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, Any]:
    """Holdout metrics: MAE, RMSE, MAPE (%) and R² (None where undefined)."""
    y_true = np.asarray(y_true, dtype=float)
    y_pred = np.asarray(y_pred, dtype=float)
    if y_true.size == 0:
        return {"mae": None, "rmse": None, "mape": None, "r2": None, "holdout_rows": 0}
    errors = np.abs(y_true - y_pred)
    mae = float(np.mean(errors))
    rmse = float(np.sqrt(np.mean((y_true - y_pred) ** 2)))
    non_zero = y_true != 0
    mape = float(np.mean(errors[non_zero] / np.abs(y_true[non_zero])) * 100) if non_zero.any() else None
    ss_res = float(np.sum((y_true - y_pred) ** 2))
    ss_tot = float(np.sum((y_true - np.mean(y_true)) ** 2))
    r2 = float(1 - ss_res / ss_tot) if ss_tot > 0 and y_true.size > 1 else None
    return {
        "mae": round(mae, 4),
        "rmse": round(rmse, 4),
        "mape": round(mape, 4) if mape is not None else None,
        "r2": round(r2, 4) if r2 is not None else None,
        "holdout_rows": int(y_true.size),
    }


def _confidence(metrics: dict[str, Any], rows: int) -> float:
    """Confidence from out-of-sample R² and how much history exists.

    confidence = 0.35 + 0.40 x clip(r2, 0, 1) + min(0.15, rows / 400),
    capped at 0.90 and floored at 0.30. Undefined R² contributes 0.
    """
    r2 = float(metrics.get("r2") or 0.0)
    score = 0.35 + 0.40 * min(max(r2, 0.0), 1.0) + min(0.15, rows / 400.0)
    return round(min(max(score, 0.30), 0.90), 3)


# --------------------------------------------------------------------------- #
# rule-based baseline
# --------------------------------------------------------------------------- #
def baseline_rule(
    series: features.Series, crop: features.Crop, *, horizon_days: int, reason: str | None = None
) -> FitResult:
    """Documented fallback: recent mean, seasonally nudged, wide band.

    Rules (all stated in ``notes`` and in the payload):
      * base = mean of the last up to 14 observed values
      * seasonal nudge x1.08 in a crop's season months, x0.92 outside, applied
        only to ``supply`` and ``price`` kinds
      * sigma = standard deviation of that window (10% of base when it is 0)
      * confidence 0.30 (0.35 for price), never presented as a trained model
    """
    values = series.values
    months = features.season_months(crop)
    last = series.last_date
    target_month = last.month if last else None
    in_season = bool(target_month in months) if target_month else False
    notes = [
        f"baseline_rule fallback: {len(values)} row(s) available, "
        f"{features.MIN_TRAIN_ROWS} needed to train a model."
    ]
    if reason:
        notes.append(reason)
    if values:
        window = values[-14:]
        base = float(np.mean(window))
        if series.kind in {"supply", "price"}:
            base *= 1.08 if in_season else 0.92
            notes.append(
                f"Seasonal nudge applied ({'in' if in_season else 'out of'} season for {crop.name})."
            )
        value = max(base, 0.0)
        sigma = float(np.std(window)) if len(window) > 1 else 0.0
        if sigma == 0.0:
            sigma = max(value * 0.10, 0.5)
        confidence = 0.35 if series.kind == "price" else 0.30
    else:
        value = 0.0
        sigma = 0.0
        confidence = 0.10
        notes.append("No record in the window; the baseline is zero, not an observation.")
    return FitResult(
        method=METHOD_BASELINE,
        algorithm="baseline_rule_recent_mean",
        algorithm_family="rule_based",
        metrics={
            "mae": None,
            "rmse": None,
            "mape": None,
            "r2": None,
            "train_rows": len(values),
            "holdout_rows": 0,
            "memory_window": min(len(values), 14),
            "in_season": in_season,
            "minimum_rows_for_training": features.MIN_TRAIN_ROWS,
            "method": METHOD_BASELINE,
        },
        feature_names=[],
        confidence=confidence,
        sigma=round(float(sigma), 4),
        notes=notes,
        model=None,
        origin=series.dates[0] if series.points else None,
        use_lags=False,
        months=months,
        baseline_value=round(float(value), 4),
    )


# --------------------------------------------------------------------------- #
# trained fit
# --------------------------------------------------------------------------- #
def _candidates(rows: int) -> list[tuple[str, str, Any]]:
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.linear_model import LinearRegression, Ridge

    candidates: list[tuple[str, str, Any]] = [
        ("linear_regression", "sklearn.linear_model", LinearRegression()),
        ("ridge", "sklearn.linear_model", Ridge(alpha=1.0)),
    ]
    if rows >= FOREST_MIN_ROWS:
        candidates.append((
            "random_forest",
            "sklearn.ensemble",
            RandomForestRegressor(
                n_estimators=64, max_depth=4, min_samples_leaf=1, random_state=0, n_jobs=1
            ),
        ))
    return candidates


def fit_series(
    series: features.Series,
    crop: features.Crop,
    *,
    horizon_days: int = 7,
    min_train_rows: int = features.MIN_TRAIN_ROWS,
) -> FitResult:
    """Fit the best seeded sklearn model, or return the labelled baseline."""
    rows = series.rows
    if rows < min_train_rows:
        return baseline_rule(
            series, crop, horizon_days=horizon_days,
            reason=f"Only {rows} row(s); a time-ordered holdout needs at least {min_train_rows}.",
        )

    X, y, origin, months, names = features.training_matrix(series, crop)
    use_lags = len(names) > len(features.BASE_FEATURE_NAMES)
    holdout = max(MIN_HOLDOUT, rows // 5)
    if rows - holdout < MIN_TRAIN_AFTER_HOLDOUT:
        return baseline_rule(
            series, crop, horizon_days=horizon_days,
            reason=(
                f"{rows} row(s) cannot supply both a training set of "
                f"{MIN_TRAIN_AFTER_HOLDOUT} and a holdout of {holdout}."
            ),
        )

    X_train, X_test = X[:-holdout], X[-holdout:]
    y_train, y_test = y[:-holdout], y[-holdout:]

    best: dict[str, Any] | None = None
    fitted: list[dict[str, Any]] = []
    failures: list[str] = []
    for name, module, model in _candidates(rows):
        try:
            model.fit(X_train, y_train)
            predicted = np.asarray(model.predict(X_test), dtype=float)
            metrics = evaluate(y_test, predicted)
            score = metrics["rmse"] if metrics["rmse"] is not None else float("inf")
            candidate = {
                "name": name, "module": module, "model": model,
                "metrics": metrics, "score": score,
            }
            fitted.append(candidate)
            if best is None or score < best["score"]:
                best = candidate
        except Exception as exc:  # pragma: no cover - defensive against solver errors
            failures.append(f"{name}: {exc}")

    # Parsimony rule (documented): when a linear model is within 15% of the best
    # holdout RMSE, prefer it. Its coefficients are inspectable and can be
    # reloaded from the artifact, which keeps predictions reproducible.
    if best is not None and best["name"] not in ("linear_regression", "ridge"):
        linear = next(
            (item for item in fitted if item["name"] in ("linear_regression", "ridge")), None
        )
        if linear is not None and linear["score"] <= best["score"] * 1.15:
            best = linear
            best["parsimony_choice"] = True

    if best is None:
        return baseline_rule(
            series, crop, horizon_days=horizon_days,
            reason="Model training failed for every candidate: " + "; ".join(failures),
        )

    model = best["model"]
    train_pred = np.asarray(model.predict(X_train), dtype=float)
    test_pred = np.asarray(model.predict(X_test), dtype=float)
    residuals = np.concatenate([y_train - train_pred, y_test - test_pred])
    sigma = float(np.std(residuals)) if residuals.size else 0.0
    if sigma < 1e-9:
        # A perfect fit still needs a non-degenerate band; fall back to 5% of the mean.
        sigma = max(abs(float(np.mean(y))) * 0.05, 0.5)
    metrics = best["metrics"]
    confidence = _confidence(metrics, rows)
    notes = [
        f"Trained {best['name']} on {rows - holdout} row(s) with a time-ordered "
        f"holdout of {holdout} row(s) (metrics are out-of-sample).",
        f"80% interval = +/-{INTERVAL_Z} x residual standard deviation ({round(sigma, 4)}).",
    ]
    if metrics.get("mape") is None:
        notes.append("MAPE unavailable because the holdout contains zero-valued targets.")
    if metrics.get("r2") is None:
        notes.append("R² unavailable because the holdout has no variance.")
    if best.get("parsimony_choice"):
        notes.append(
            "A linear model was preferred because its holdout RMSE was within 15% of the "
            "best candidate: the coefficients are inspectable and reloadable."
        )
    if use_lags:
        notes.append(
            f"Lag features ({', '.join(features.LAG_FEATURE_NAMES)}) are used because the "
            f"series has at least {features.LAG_MIN_ROWS} points."
        )
    return FitResult(
        method=METHOD_TRAINED,
        algorithm=best["name"],
        algorithm_family=best["module"],
        metrics={
            **metrics,
            "train_rows": int(rows - holdout),
            "total_rows": int(rows),
            "sigma": round(sigma, 4),
            "interval": "80% residual interval (z=1.2816)",
            "method": METHOD_TRAINED,
            "minimum_rows_for_training": min_train_rows,
        },
        feature_names=names,
        confidence=confidence,
        sigma=round(float(sigma), 4),
        notes=notes,
        model=model,
        origin=origin,
        use_lags=use_lags,
        months=months,
    )


def model_parameters(fit: FitResult) -> dict[str, Any]:
    """Serialisable description of the fitted model (for reproducibility)."""
    if fit.model is None:
        return {"baseline_value": fit.baseline_value}
    params: dict[str, Any] = {"algorithm": fit.algorithm, "family": fit.algorithm_family}
    coef = getattr(fit.model, "coef_", None)
    if coef is not None:
        params["coefficients"] = [round(float(value), 10) for value in np.ravel(coef)]
        params["intercept"] = round(float(getattr(fit.model, "intercept_", 0.0)), 10)
    if hasattr(fit.model, "get_params"):
        try:
            raw = fit.model.get_params()
            params["hyperparameters"] = {
                key: (float(value) if isinstance(value, (int, float, np.floating)) else value)
                for key, value in raw.items()
                if isinstance(value, (str, int, float, bool, type(None), np.floating))
            }
        except Exception:  # pragma: no cover - defensive
            params["hyperparameters"] = {}
    return params


def fit_from_parameters(
    params: dict[str, Any], metrics: dict[str, Any], feature_names: list[str], algorithm: str
) -> FitResult:
    """Rebuild a fitted linear model from persisted coefficients (model load)."""
    from sklearn.linear_model import LinearRegression, Ridge

    coefficients = params.get("coefficients")
    if not coefficients:
        raise ValueError("artifact has no coefficients")
    if algorithm == "ridge":
        model: Any = Ridge(alpha=1.0)
    else:
        model = LinearRegression()
    model.coef_ = np.array([float(value) for value in coefficients], dtype=float)
    model.intercept_ = float(params.get("intercept", 0.0))
    model.n_features_in_ = len(coefficients)
    return FitResult(
        method=METHOD_TRAINED,
        algorithm=algorithm,
        algorithm_family=str(params.get("family") or "sklearn.linear_model"),
        metrics={**metrics, "method": METHOD_TRAINED},
        feature_names=list(feature_names),
        confidence=float(metrics.get("confidence") or 0.5),
        sigma=float(metrics.get("sigma") or 0.0),
        notes=["Loaded the persisted model artifact instead of retraining."],
        model=model,
        use_lags=len(feature_names) > len(features.BASE_FEATURE_NAMES),
        reused=True,
    )
