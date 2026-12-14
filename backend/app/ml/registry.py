"""Model registry: versioned, queryable records of every fitted model.

A registry row is the reproducibility anchor for a forecast: the version, the
algorithm, the out-of-sample metrics, the exact feature list, the training data
signature and (for linear families) the fitted coefficients are all persisted in
a JSON artifact next to the row. ``/forecast/models`` reads these rows, and
``/forecast/run`` can reload the artifact instead of retraining when the daily
series has not changed.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import ModelRegistry, utcnow

ARTIFACT_VERSION = "agro-ml-1"
LINEAR_ALGORITHMS = ("linear_regression", "ridge")


def model_key(kind: str, crop_name: str, state: str | None) -> str:
    """Stable registry name: one active model per (kind, crop, state)."""
    return f"{kind}:{crop_name}:{state or 'all'}"


def _safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name)


def artifact_dir() -> Path:
    return Path(settings.upload_dir) / "models"


def _next_version(existing: list[ModelRegistry]) -> str:
    if not existing:
        return "1.0.1"
    def patch(version: str) -> int:
        match = re.match(r"^1\.0\.(\d+)$", version or "")
        return int(match.group(1)) if match else 0
    return f"1.0.{max(patch(row.version) for row in existing) + 1}"


def active_entry(db: Session, name: str) -> ModelRegistry | None:
    return db.execute(
        select(ModelRegistry)
        .where(ModelRegistry.name == name, ModelRegistry.is_active.is_(True))
        .order_by(ModelRegistry.trained_at.desc())
    ).scalars().first()


def history(db: Session, name: str) -> list[ModelRegistry]:
    return list(db.execute(
        select(ModelRegistry).where(ModelRegistry.name == name).order_by(ModelRegistry.trained_at.desc())
    ).scalars().all())


def write_artifact(name: str, payload: dict[str, Any]) -> str | None:
    """Persist the model description as JSON; best effort, never fatal."""
    try:
        directory = artifact_dir()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{_safe_name(name)}.json"
        path.write_text(json.dumps(payload, indent=2, sort_keys=True, default=str), encoding="utf-8")
        return str(path)
    except Exception:  # pragma: no cover - read-only or missing upload dir
        return None


def read_artifact(entry: ModelRegistry | None) -> dict[str, Any] | None:
    if entry is None or not entry.artifact_path:
        return None
    path = Path(entry.artifact_path)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # pragma: no cover - corrupt artifact
        return None


def upsert_model(
    db: Session,
    *,
    name: str,
    algorithm: str,
    metrics: dict[str, Any],
    feature_names: list[str],
    method: str,
    parameters: dict[str, Any] | None = None,
    data_hash: str | None = None,
    confidence: float | None = None,
    sigma: float | None = None,
    notes: str | None = None,
    rows: int = 0,
    basis: dict[str, Any] | None = None,
) -> ModelRegistry:
    """Insert or update the active registry row for ``name``.

    The previous versions stay in the table (unique on ``name``+``version``) but
    only one row per name is active; a retrain therefore bumps the patch version
    in place instead of creating a duplicate logical model.
    """
    existing = history(db, name)
    version = _next_version(existing)
    entry = next((row for row in existing if row.is_active), None)
    trained_at = utcnow()

    artifact = {
        "artifact_version": ARTIFACT_VERSION,
        "name": name,
        "version": version,
        "algorithm": algorithm,
        "method": method,
        "trained_at": trained_at.isoformat(),
        "feature_names": list(feature_names),
        "metrics": metrics,
        "parameters": parameters or {},
        "data_hash": data_hash,
        "confidence": confidence,
        "sigma": sigma,
        "rows": rows,
        "training_basis": basis or {},
        "notes": notes,
    }
    artifact_path = write_artifact(name, artifact)
    stored_metrics = {
        **metrics,
        "method": method,
        "feature_names": list(feature_names),
        "data_hash": data_hash,
        "confidence": confidence,
        "sigma": sigma,
        "rows": int(rows),
        "artifact_version": ARTIFACT_VERSION,
    }

    if entry is not None:
        entry.version = version
        entry.algorithm = algorithm
        entry.metrics = stored_metrics
        entry.trained_at = trained_at
        entry.artifact_path = artifact_path or entry.artifact_path
        entry.notes = notes
        entry.is_active = True
        db.add(entry)
        db.flush()
        return entry

    for row in existing:
        if row.is_active:
            row.is_active = False
            db.add(row)
    entry = ModelRegistry(
        name=name,
        version=version,
        algorithm=algorithm,
        metrics=stored_metrics,
        trained_at=trained_at,
        artifact_path=artifact_path,
        is_active=True,
        notes=notes,
    )
    db.add(entry)
    db.flush()
    return entry


def registry_payload(entry: ModelRegistry) -> dict[str, Any]:
    metrics = entry.metrics or {}
    return {
        "id": entry.id,
        "name": entry.name,
        "version": entry.version,
        "algorithm": entry.algorithm,
        "method": metrics.get("method"),
        "trained": bool(metrics.get("method") == "trained_model"),
        "trained_at": entry.trained_at.isoformat() if entry.trained_at else None,
        "metrics": metrics,
        "feature_names": metrics.get("feature_names", []),
        "data_hash": metrics.get("data_hash"),
        "rows": int(metrics.get("rows") or 0),
        "artifact_path": entry.artifact_path,
        "artifact_version": metrics.get("artifact_version"),
        "is_active": bool(entry.is_active),
        "notes": entry.notes,
        "as_of": datetime.now(timezone.utc).isoformat(),
    }
