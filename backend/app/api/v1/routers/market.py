"""Market price intelligence API.

Read endpoints serve persisted, sourced observations with provenance and a
freshness flag computed against ``settings.market_data_max_age_hours``; the
write endpoint requires the ``market:write`` permission and refuses an
observation without a source or ``observed_at``.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import client_meta, get_optional_user, require_permissions
from app.core.pagination import Page, PageParams, page_meta, paginate_query
from app.models import MarketPriceObservation, User
from app.schemas.market import (
    ComparisonOut,
    PriceObservationCreate,
    PriceObservationOut,
    RecommendationOut,
    SourceRegistryEntryOut,
    StalenessOut,
    TrendOut,
)
from app.services import market_intel

router = APIRouter()

_SORTABLE = {
    "observed_at": MarketPriceObservation.observed_at,
    "created_at": MarketPriceObservation.created_at,
    "price_per_unit": MarketPriceObservation.price_per_unit,
    "confidence": MarketPriceObservation.confidence,
    "crop_name": MarketPriceObservation.crop_name,
    "market_name": MarketPriceObservation.market_name,
}


@router.get("/prices", response_model=Page[PriceObservationOut],
            summary="List observed market prices with provenance and freshness")
def list_prices(
    crop_id: str | None = Query(default=None),
    crop_name: str | None = Query(default=None),
    state: str | None = Query(default=None),
    market: str | None = Query(default=None),
    unit: str | None = Query(default=None),
    max_age_hours: int | None = Query(default=None, ge=1, le=8760),
    verified: bool | None = Query(default=None, description="Only platform-verified observations"),
    params: PageParams = Depends(),
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
):
    stmt = market_intel.observation_query(
        crop_id=crop_id, crop_name=crop_name, state=state, market=market, unit=unit,
        max_age_hours=max_age_hours, verified=verified,
    )
    sort_key = params.sort if params.sort in _SORTABLE else "observed_at"
    column = _SORTABLE[sort_key]
    stmt = stmt.order_by(column.asc() if params.order == "asc" else column.desc())
    rows, total = paginate_query(db, stmt, params)
    items = [
        PriceObservationOut(**market_intel.observation_payload(
            db, row, requested_window_hours=max_age_hours,
        ))
        for row in rows
    ]
    return Page[PriceObservationOut](
        items=items,
        meta=page_meta(total, params),
        filters={
            "crop_id": crop_id, "state": state, "market": market,
            "max_age_hours": max_age_hours, "verified": verified,
            "freshness_policy_hours": market_intel.policy_hours(),
        },
    )


@router.post("/prices", response_model=PriceObservationOut, status_code=201,
             summary="Record a sourced market price observation (market:write)")
def create_price(
    payload: PriceObservationCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("market:write")),
    meta=Depends(client_meta),
):
    _, out = market_intel.record_observation(
        db,
        crop_id=payload.crop_id,
        crop_name=payload.crop_name,
        market=payload.market,
        state=payload.state,
        lga=payload.lga,
        unit=payload.unit,
        price_naira=payload.price_naira,
        min_price=payload.min_price,
        max_price=payload.max_price,
        source=payload.source,
        source_url=payload.source_url,
        observed_at=payload.observed_at,
        confidence=payload.confidence,
        verified=payload.verified,
        is_demo=payload.is_demo,
        actor=user,
        ip_address=meta.ip,
        request_id=meta.request_id,
    )
    db.commit()
    return PriceObservationOut(**out)


@router.get("/compare", response_model=ComparisonOut,
            summary="Compare markets for a crop (best/worst spread from observations)")
def compare_markets(
    crop_id: str | None = Query(default=None),
    crop_name: str | None = Query(default=None),
    state: str | None = Query(default=None),
    max_age_hours: int | None = Query(default=None, ge=1, le=8760),
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
):
    return ComparisonOut(**market_intel.compare_markets(
        db, crop_id=crop_id, crop_name=crop_name, state=state, max_age_hours=max_age_hours,
    ))


@router.get("/recommendation", response_model=RecommendationOut,
            summary="Price recommendation justified by observation ids and provenance")
def recommendation(
    crop_id: str | None = Query(default=None),
    crop_name: str | None = Query(default=None),
    state: str | None = Query(default=None),
    grade: str | None = Query(default=None, description="A, B, C or D"),
    quantity_kg: float | None = Query(default=None, ge=0),
    unit: str = Query(default="kg", description="Output unit (kg, crate, bag_100 ...)"),
    max_age_hours: int | None = Query(default=None, ge=1, le=8760),
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
):
    return RecommendationOut(**market_intel.recommend_price(
        db, crop_id=crop_id, crop_name=crop_name, state=state, grade=grade,
        quantity_kg=quantity_kg, out_unit=unit, max_age_hours=max_age_hours,
    ))


@router.get("/sources", response_model=list[SourceRegistryEntryOut],
            summary="Observation sources aggregated by source")
def sources(
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
):
    return [SourceRegistryEntryOut(**row) for row in market_intel.source_registry(db)]


@router.get("/staleness", response_model=StalenessOut,
            summary="Freshness report aggregated by source (and by crop)")
def staleness(
    max_age_hours: int | None = Query(default=None, ge=1, le=8760),
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
):
    return StalenessOut(**market_intel.staleness_report(db, max_age_hours=max_age_hours))


@router.get("/prices/{crop_id}/trend", response_model=TrendOut,
            summary="Observed price series with computed change and slope")
def trend(
    crop_id: str,
    days: int = Query(default=30, ge=1, le=365),
    state: str | None = Query(default=None),
    bucket_hours: int = Query(default=24, ge=1, le=168),
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
):
    return TrendOut(**market_intel.price_trend(
        db, crop_id=crop_id, state=state, days=days, bucket_hours=bucket_hours,
    ))
