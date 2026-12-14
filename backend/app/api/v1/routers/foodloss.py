"""Food-loss API: perishability ranking, urgency, alerts, dashboard and verified rescue."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.constants import ROLE_FARMER
from app.core.db import get_db
from app.core.deps import client_meta, require_permissions
from app.core.errors import PermissionDenied
from app.core.pagination import Page, PageParams, page_meta
from app.models import User
from app.schemas.foodloss import (
    AlertRunResultOut,
    FoodLossDashboardOut,
    FoodLossRiskOut,
    RescueVerifyOut,
)
from app.services import foodloss as foodloss_service

router = APIRouter()

LEVEL_PATTERN = "^(critical|urgent|watch|stable)$"


def _viewer_farmer_id(user: User) -> str | None:
    """A farmer only sees their own stock in the risk/dashboard views.

    Staff, buyers, cooperative managers and other marketplace roles see the whole
    platform, so a farmer's spoilage dashboard never exposes another farmer's listings.
    """
    return user.id if user.role == ROLE_FARMER else None


@router.get("/risks", response_model=Page[FoodLossRiskOut],
            summary="Perishability ranking with urgency class and recommendations")
def risks(
    state: str | None = Query(default=None, max_length=60),
    crop_id: str | None = Query(default=None),
    min_score: float = Query(default=0.0, ge=0, le=100),
    min_level: str | None = Query(default=None, pattern=LEVEL_PATTERN),
    params: PageParams = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("market:read")),
):
    farmer_id = _viewer_farmer_id(user)
    rows = foodloss_service.risk_rows(db, state=state, crop_id=crop_id, min_score=min_score,
                                      limit=foodloss_service.MAX_LISTINGS_SCANNED,
                                      farmer_id=farmer_id)
    if min_level:
        threshold = foodloss_service.URGENCY_ORDER[min_level]
        rows = [row for row in rows if foodloss_service.URGENCY_ORDER[row["urgency"]["class"]] >= threshold]
    total = len(rows)
    window = rows[params.offset: params.offset + params.limit]
    return Page[FoodLossRiskOut](
        items=[FoodLossRiskOut(**row) for row in window],
        meta=page_meta(total, params),
        filters={"state": state, "crop_id": crop_id, "min_score": min_score, "min_level": min_level,
                 "farmer_id": farmer_id},
    )


@router.get("/dashboard", response_model=FoodLossDashboardOut,
            summary="Food-loss dashboard aggregates (urgency, state, crop)")
def dashboard(
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("market:read")),
):
    return FoodLossDashboardOut(**foodloss_service.dashboard(db, farmer_id=_viewer_farmer_id(user)))


@router.post("/alerts/run", response_model=AlertRunResultOut,
             summary="Send spoilage/surplus alerts (deduplicated per listing, level and day)")
def run_alerts(
    min_level: str = Query(default="urgent", pattern=LEVEL_PATTERN),
    limit: int = Query(default=200, ge=1, le=500),
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("risk:review")),
    meta=Depends(client_meta),
):
    result = foodloss_service.run_alerts(db, actor=user, min_level=min_level, limit=limit)
    db.commit()
    return AlertRunResultOut(**result)


@router.post("/rescue/{order_id}/verify", response_model=RescueVerifyOut,
             summary="Verify rescued volume (only after delivery is completed)")
def verify_rescue(
    order_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("risk:review")),
    meta=Depends(client_meta),
):
    result = foodloss_service.verify_rescue(
        db, order_id, actor=user, ip_address=meta.ip, request_id=meta.request_id,
    )
    db.commit()
    return RescueVerifyOut(**result)


@router.get("/urgency/{listing_id}", response_model=FoodLossRiskOut,
            summary="Urgency detail for one listing")
def urgency(
    listing_id: str,
    radius_km: float = Query(default=150.0, ge=1, le=1000),
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("market:read")),
):
    listing = foodloss_service.get_listing(db, listing_id)
    if user.role == ROLE_FARMER and listing.farmer_id != user.id:
        raise PermissionDenied("This listing belongs to another farmer", code="listing_not_visible")
    payload = foodloss_service.assess_listing(db, listing, radius_km=radius_km)
    return FoodLossRiskOut(**payload)
