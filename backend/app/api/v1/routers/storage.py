"""Storage router: provider registry and atomic capacity reservation.

Reservation uses a single conditional ``UPDATE ... WHERE available_capacity_kg >= :qty``
and checks ``rowcount`` before writing the audit ledger row, so two concurrent
reservations can never overbook a facility.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import client_meta, get_current_user, get_optional_user, require_permissions
from app.core.errors import NotFoundError, PermissionDenied
from app.core.pagination import PageParams, page_meta, paginate_query
from app.models import StorageProvider, User
from app.schemas.storage import StorageProviderCreate, StorageReserveRequest
from app.services import logistics as logistics_service
from app.services import orders as order_service

router = APIRouter()


def get_provider(db: Session, provider_id: str) -> StorageProvider:
    provider = db.get(StorageProvider, provider_id)
    if provider is None:
        raise NotFoundError(f"Storage provider '{provider_id}' not found")
    return provider


@router.post("/providers", status_code=201, summary="Register a storage provider facility")
def create_provider(
    payload: StorageProviderCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("storage:manage")),
) -> dict:
    provider = logistics_service.create_storage_provider(db, actor=user, data=payload.model_dump())
    view = logistics_service.storage_provider_view(provider)
    view["capacity_basis"] = "capacity_kg becomes available_capacity_kg at registration"
    return view


@router.get("/providers", summary="List storage providers with live available capacity")
def list_providers(
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
    params: PageParams = Depends(),
    state: str | None = Query(default=None),
    temperature_controlled: bool | None = Query(default=None),
    min_capacity_kg: float | None = Query(default=None, gt=0),
) -> dict:
    stmt = logistics_service.list_storage_providers(
        db, state=state, temperature_controlled=temperature_controlled, min_capacity_kg=min_capacity_kg
    )
    rows, total = paginate_query(db, stmt, params)
    return {
        "items": [logistics_service.storage_provider_view(row) for row in rows],
        "meta": page_meta(total, params).model_dump(),
        "filters": {"state": state, "temperature_controlled": temperature_controlled,
                    "min_capacity_kg": min_capacity_kg},
        "capacity_basis": "available_capacity_kg is decremented atomically per reservation",
    }


@router.get("/providers/{provider_id}", summary="Storage provider detail")
def provider_detail(
    provider_id: str,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
) -> dict:
    return logistics_service.storage_provider_view(get_provider(db, provider_id))


@router.post("/providers/{provider_id}/reserve", summary="Reserve storage capacity (atomic, no overbooking)")
def reserve_capacity(
    provider_id: str,
    payload: StorageReserveRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    meta=Depends(client_meta),
) -> dict:
    provider = get_provider(db, provider_id)
    order = None
    if payload.order_id:
        order = order_service.get_order(db, payload.order_id)
        if not order_service.can_view_order(order, user, db):
            raise PermissionDenied("You cannot reserve storage for this order", code="order_not_visible")
    result = logistics_service.reserve_capacity(
        db, provider=provider, quantity_kg=payload.quantity_kg, days=payload.days,
        actor=user, order_id=order.id if order is not None else None,
    )
    result["reserved_by"] = user.id
    result["request_id"] = meta.request_id
    result["is_estimate"] = False
    return result
