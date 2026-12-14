"""Forecast API: run, list, inspect, model registry and retraining.

Predictions are served from persisted ``forecasts`` rows; the ``method`` field
always says whether a trained sklearn model (``trained_model``) or the documented
``baseline_rule`` fallback produced the numbers.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import client_meta, require_permissions
from app.core.pagination import Page, PageParams, page_meta, paginate_query
from app.ml import predict as forecast_engine
from app.ml import registry as model_registry
from app.models import Forecast, ModelRegistry, User
from app.schemas.forecasting import (
    ForecastOut,
    ForecastRunRequest,
    ForecastTrainRequest,
    ModelRegistryOut,
    TrainResultOut,
)

router = APIRouter()

_SORTABLE = {
    "generated_at": Forecast.generated_at,
    "target_date": Forecast.target_date,
    "value": Forecast.value,
    "confidence": Forecast.confidence,
}


@router.post("/run", response_model=ForecastOut, status_code=201,
             summary="Run a forecast over real database records")
def run_forecast(
    payload: ForecastRunRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("forecast:run")),
    meta=Depends(client_meta),
):
    _, out = forecast_engine.run_forecast(
        db,
        kind=payload.kind,
        crop_id=payload.crop_id,
        crop_name=payload.crop_name,
        state=payload.state,
        horizon_days=payload.horizon_days,
        actor=user,
        ip_address=meta.ip,
        request_id=meta.request_id,
    )
    db.commit()
    return ForecastOut(**out)


@router.get("", response_model=Page[ForecastOut], summary="List stored forecasts")
def list_forecasts(
    kind: str | None = Query(default=None),
    crop_id: str | None = Query(default=None),
    state: str | None = Query(default=None),
    params: PageParams = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("forecast:read")),
):
    stmt = forecast_engine.list_query(kind=kind, crop_id=crop_id, state=state)
    column = _SORTABLE.get(params.sort or "", Forecast.generated_at)
    stmt = stmt.order_by(column.asc() if params.order == "asc" else column.desc())
    rows, total = paginate_query(db, stmt, params)
    return Page[ForecastOut](
        items=[ForecastOut(**forecast_engine.forecast_payload(row)) for row in rows],
        meta=page_meta(total, params),
        filters={"kind": kind, "crop_id": crop_id, "state": state},
    )


@router.get("/models", response_model=list[ModelRegistryOut],
            summary="Model registry with versions and evaluation metrics")
def models(
    name: str | None = Query(default=None),
    active_only: bool = Query(default=False),
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("forecast:read")),
):
    stmt = select(ModelRegistry).order_by(ModelRegistry.trained_at.desc()).limit(200)
    if name:
        stmt = stmt.where(ModelRegistry.name == name)
    if active_only:
        stmt = stmt.where(ModelRegistry.is_active.is_(True))
    rows = db.execute(stmt).scalars().all()
    return [ModelRegistryOut(**model_registry.registry_payload(row)) for row in rows]


@router.post("/train", response_model=TrainResultOut, status_code=201,
             summary="Retrain a model and upsert its registry row")
def train(
    payload: ForecastTrainRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("forecast:run")),
    meta=Depends(client_meta),
):
    result = forecast_engine.train_forecast(
        db,
        kind=payload.kind,
        crop_id=payload.crop_id,
        crop_name=payload.crop_name,
        state=payload.state,
        horizon_days=payload.horizon_days,
        actor=user,
        ip_address=meta.ip,
        request_id=meta.request_id,
    )
    db.commit()
    return TrainResultOut(**result)


@router.get("/{forecast_id}", response_model=ForecastOut, summary="Stored forecast detail")
def get_forecast(
    forecast_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("forecast:read")),
):
    forecast = forecast_engine.get_forecast(db, forecast_id)
    return ForecastOut(**forecast_engine.forecast_payload(forecast))
