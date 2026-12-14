"""Logistics router: transporters, vehicles, availability, estimation, dispatch."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.constants import ROLE_COOPERATIVE_MANAGER, ROLE_TRANSPORTER, STAFF_ROLES
from app.core.db import get_db
from app.core.deps import client_meta, get_current_user, get_optional_user, require_permissions
from app.core.errors import NotFoundError, PermissionDenied
from app.core.pagination import PageParams, page_meta, paginate_query
from app.models import Delivery, Transporter, User
from app.schemas.logistics import (
    AssignVehicleRequest,
    AvailabilityCreate,
    ConsolidateRequest,
    EstimateRequest,
    TransporterCreate,
    TransporterUpdate,
    VehicleCreate,
    VehicleUpdate,
)
from app.services import logistics as logistics_service
from app.services import orders as order_service

router = APIRouter()


def _own_transporter(db: Session, user: User) -> Transporter:
    transporter = logistics_service._transporter_for(db, user)
    if transporter is None:
        raise NotFoundError("No transporter profile for this account; create one first",
                            details={"hint": "POST /logistics/transporters"})
    return transporter


def _transporter_or_staff(db: Session, user: User) -> Transporter:
    if user.role in STAFF_ROLES:
        raise PermissionDenied("Staff must pass an explicit transporter context", code="transporter_context_required")
    return _own_transporter(db, user)


DISPATCH_ROLES = tuple(STAFF_ROLES) + (ROLE_COOPERATIVE_MANAGER,)


def require_dispatcher(user: User = Depends(get_current_user)) -> User:
    """Only staff or a cooperative manager may assign transport to an order."""
    if user.role not in DISPATCH_ROLES:
        raise PermissionDenied(
            "Only staff or a cooperative manager may assign transport",
            code="dispatcher_only",
            details={"allowed_roles": list(DISPATCH_ROLES)},
        )
    return user


def tracking_code(delivery: Delivery) -> str:
    return f"TRK-{delivery.id.replace('-', '')[:10].upper()}"


def _rules_payload(db: Session) -> dict:
    rules, provenance = order_service.logistics_rules(db)
    return {"values": rules, "provenance": provenance, "provider": "internal"}


@router.post("/transporters", status_code=201, summary="Register the caller's transporter profile")
def create_transporter(payload: TransporterCreate, request: Request, db: Session = Depends(get_db),
                       user: User = Depends(require_permissions("logistics:manage"))) -> dict:
    transporter = logistics_service.create_transporter(db, user=user, data=payload.model_dump())
    return logistics_service.transporter_view(transporter)


@router.get("/transporters", summary="List transporters")
def list_transporters(
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
    params: PageParams = Depends(),
    state: str | None = Query(default=None),
    verification_status: str | None = Query(default=None),
) -> dict:
    stmt = logistics_service.list_transporters(db, state=state, verification_status=verification_status)
    rows, total = paginate_query(db, stmt, params)
    return {"items": [logistics_service.transporter_view(row) for row in rows],
            "meta": page_meta(total, params).model_dump(),
            "filters": {"state": state, "verification_status": verification_status}}


@router.get("/transporters/me", summary="The caller's transporter profile")
def my_transporter(db: Session = Depends(get_db),
                   user: User = Depends(require_permissions("logistics:manage"))) -> dict:
    transporter = _own_transporter(db, user)
    data = logistics_service.transporter_view(transporter)
    vehicles = db.execute(logistics_service.list_vehicles(db, transporter_id=transporter.id)).scalars().all()
    data["vehicles"] = [logistics_service.vehicle_view(vehicle) for vehicle in vehicles]
    return data


@router.patch("/transporters/me", summary="Update the caller's transporter profile")
def update_my_transporter(payload: TransporterUpdate, db: Session = Depends(get_db),
                          user: User = Depends(require_permissions("logistics:manage"))) -> dict:
    transporter = _own_transporter(db, user)
    updated = logistics_service.update_transporter(db, transporter, actor=user,
                                                   data=payload.model_dump(exclude_unset=True))
    return logistics_service.transporter_view(updated)


@router.post("/vehicles", status_code=201, summary="Add a vehicle to the caller's fleet")
def create_vehicle(payload: VehicleCreate, db: Session = Depends(get_db),
                   user: User = Depends(require_permissions("logistics:manage"))) -> dict:
    transporter = _own_transporter(db, user)
    data = payload.model_dump()
    # Normalise the plate before the uniqueness check so case-only duplicates are
    # reported as a clean 409 (plate_exists) instead of a raw constraint violation.
    data["plate_number"] = data["plate_number"].strip().upper()
    vehicle = logistics_service.create_vehicle(db, transporter=transporter, actor=user, data=data)
    return logistics_service.vehicle_view(vehicle)


@router.get("/vehicles", summary="List vehicles")
def list_vehicles(
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
    params: PageParams = Depends(),
    transporter_id: str | None = Query(default=None),
    active_only: bool = Query(default=True),
) -> dict:
    if transporter_id is None and user is not None and user.role == ROLE_TRANSPORTER:
        own = logistics_service._transporter_for(db, user)
        transporter_id = own.id if own else None
    stmt = logistics_service.list_vehicles(db, transporter_id=transporter_id, active_only=active_only)
    rows, total = paginate_query(db, stmt, params)
    return {"items": [logistics_service.vehicle_view(row) for row in rows],
            "meta": page_meta(total, params).model_dump(),
            "filters": {"transporter_id": transporter_id, "active_only": active_only}}


@router.get("/vehicles/available", summary="Vehicles with confirmed availability for a window")
def available_vehicles(
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
    required_on: datetime = Query(..., description="Pickup date/time (ISO 8601)"),
    origin_state: str | None = Query(default=None),
    destination_state: str | None = Query(default=None),
    weight_kg: float | None = Query(default=None, gt=0),
    refrigerated: bool | None = Query(default=None),
) -> dict:
    items = logistics_service.available_vehicles(
        db, required_on=required_on, origin_state=origin_state, destination_state=destination_state,
        weight_kg=weight_kg, refrigerated=refrigerated,
    )
    return {
        "items": items,
        "meta": {"total": len(items), "required_on": required_on.isoformat(),
                 "filters": {"origin_state": origin_state, "destination_state": destination_state,
                             "weight_kg": weight_kg, "refrigerated": refrigerated}},
        "basis": "Only confirmed vehicle_availability rows covering required_on with no committed delivery. "
                 "POST /logistics/estimate makes no availability claim; this endpoint does.",
    }


@router.patch("/vehicles/{vehicle_id}", summary="Update a vehicle")
def update_vehicle(vehicle_id: str, payload: VehicleUpdate, db: Session = Depends(get_db),
                   user: User = Depends(require_permissions("logistics:manage"))) -> dict:
    vehicle = logistics_service.get_vehicle(db, vehicle_id)
    if user.role == ROLE_TRANSPORTER:
        own = _own_transporter(db, user)
        if vehicle.transporter_id != own.id:
            raise PermissionDenied("Vehicle does not belong to this transporter", code="vehicle_not_owned")
    updated = logistics_service.update_vehicle(db, vehicle, actor=user,
                                               data=payload.model_dump(exclude_unset=True))
    return logistics_service.vehicle_view(updated)


@router.post("/availability", status_code=201, summary="Declare a vehicle availability window")
def create_availability(payload: AvailabilityCreate, db: Session = Depends(get_db),
                        user: User = Depends(require_permissions("logistics:manage"))) -> dict:
    transporter = _own_transporter(db, user)
    row = logistics_service.create_availability(db, transporter=transporter, actor=user,
                                                data=payload.model_dump())
    return logistics_service.availability_view(row)


@router.get("/availability", summary="List availability windows")
def list_availability(
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("logistics:read")),
    params: PageParams = Depends(),
    vehicle_id: str | None = Query(default=None),
    origin_state: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> dict:
    stmt = logistics_service.list_availability(db, vehicle_id=vehicle_id, origin_state=origin_state, status=status)
    rows, total = paginate_query(db, stmt, params)
    return {"items": [logistics_service.availability_view(row) for row in rows],
            "meta": page_meta(total, params).model_dump(),
            "filters": {"vehicle_id": vehicle_id, "origin_state": origin_state, "status": status}}


@router.post("/estimate", summary="Transport cost estimate with itemised rules (no availability claim)")
def estimate(payload: EstimateRequest, db: Session = Depends(get_db),
             user: User = Depends(get_current_user)) -> dict:
    result = logistics_service.estimate_for_request(
        db,
        pickup_state=payload.pickup_state, pickup_lga=payload.pickup_lga,
        pickup_latitude=payload.pickup_latitude, pickup_longitude=payload.pickup_longitude,
        dropoff_state=payload.dropoff_state, dropoff_lga=payload.dropoff_lga,
        dropoff_latitude=payload.dropoff_latitude, dropoff_longitude=payload.dropoff_longitude,
        weight_kg=payload.weight_kg, refrigerated=payload.refrigerated,
    )
    result["provenance"] = {**result.get("provenance", {}), "provider": "internal"}
    result["rules"] = _rules_payload(db)
    return result


@router.post("/assign", summary="Assign a vehicle to a paid order (creates the delivery)")
def assign(payload: AssignVehicleRequest, request: Request, db: Session = Depends(get_db),
           user: User = Depends(require_dispatcher)) -> dict:
    order = order_service.get_order(db, payload.order_id)
    if not order_service.can_view_order(order, user, db):
        raise PermissionDenied("You cannot assign transport to this order", code="order_not_visible")
    vehicle = logistics_service.get_vehicle(db, payload.vehicle_id)
    if user.role == ROLE_TRANSPORTER:
        own = _own_transporter(db, user)
        if vehicle.transporter_id != own.id:
            raise PermissionDenied("Transporters may only assign their own vehicles", code="vehicle_not_owned")
    data = payload.model_dump(exclude={"order_id", "vehicle_id"})
    meta = client_meta(request)
    result = logistics_service.assign_vehicle(db, order=order, vehicle=vehicle, actor=user, data=data,
                                              request_id=meta.request_id)
    delivery = logistics_service.get_delivery(db, result["delivery"]["id"])
    code = tracking_code(delivery)
    if (delivery.cost_breakdown or {}).get("tracking_code") != code:
        delivery.cost_breakdown = {**(delivery.cost_breakdown or {}), "tracking_code": code}
        db.commit()
        db.refresh(delivery)
    result["delivery"] = {**result["delivery"], "tracking_code": code}
    result["tracking_code"] = code
    if result.get("estimate"):
        result["estimate"]["provenance"] = {**result["estimate"].get("provenance", {}),
                                             "provider": "internal"}
        result["estimate"]["rules"] = _rules_payload(db)
    return result


@router.post("/consolidate", summary="Check load consolidation feasibility across orders")
def consolidate(payload: ConsolidateRequest, db: Session = Depends(get_db),
                user: User = Depends(get_current_user)) -> dict:
    orders = [order_service.get_order(db, order_id) for order_id in payload.order_ids]
    for order in orders:
        if not order_service.can_view_order(order, user, db):
            raise PermissionDenied(f"You cannot view order {order.order_number}", code="order_not_visible")
    return logistics_service.consolidate(db, orders=orders, actor=user)
