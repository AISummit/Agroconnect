"""Risk API: signal scanning, alert review and dashboard."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import client_meta, require_permissions
from app.core.pagination import Page, PageParams, page_meta, paginate_query
from app.models import RiskAlert, User
from app.schemas.risk import (
    RiskAlertOut,
    RiskDashboardOut,
    RiskReviewRequest,
    RiskScanRequest,
    RiskScanResultOut,
)
from app.services import risk as risk_service

router = APIRouter()


@router.get("/alerts", response_model=Page[RiskAlertOut], summary="List risk alerts")
def list_alerts(
    status: str | None = Query(default=None),
    level: str | None = Query(default=None),
    risk_type: str | None = Query(default=None),
    entity_type: str | None = Query(default=None),
    entity_id: str | None = Query(default=None),
    params: PageParams = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("risk:read")),
):
    stmt = risk_service.list_query(status=status, level=level, risk_type=risk_type,
                                   entity_type=entity_type, entity_id=entity_id)
    rows, total = paginate_query(db, stmt, params)
    items = [RiskAlertOut(**risk_service.alert_payload(db, row)) for row in rows]
    return Page[RiskAlertOut](
        items=items, meta=page_meta(total, params),
        filters={"status": status, "level": level, "risk_type": risk_type,
                 "entity_type": entity_type, "entity_id": entity_id},
    )


@router.get("/dashboard", response_model=RiskDashboardOut, summary="Risk dashboard aggregates")
def dashboard(
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("risk:read")),
):
    return RiskDashboardOut(**risk_service.dashboard(db))


@router.post("/scan", response_model=RiskScanResultOut,
             summary="Scan platform signals and (de)duplicate alerts")
def scan(
    payload: RiskScanRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("risk:review")),
    meta=Depends(client_meta),
):
    result = risk_service.scan(
        db, entity_type=payload.entity_type, entity_id=payload.entity_id,
        limit=payload.limit, actor=user, ip_address=meta.ip, request_id=meta.request_id,
    )
    db.commit()
    return RiskScanResultOut(**result)


@router.post("/alerts/{alert_id}/review", response_model=RiskAlertOut,
             summary="Review, dismiss or escalate a risk alert")
def review(
    alert_id: str,
    payload: RiskReviewRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("risk:review")),
    meta=Depends(client_meta),
):
    alert: RiskAlert = risk_service.review_alert(
        db, alert_id, status=payload.status, note=payload.note, actor=user,
        ip_address=meta.ip, request_id=meta.request_id,
    )
    db.commit()
    return RiskAlertOut(**risk_service.alert_payload(db, alert))
