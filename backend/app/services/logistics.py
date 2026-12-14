"""Logistics & storage service: transport costing, availability, delivery tracking.

Costing rules (documented, versioned)
-------------------------------------
``road_distance_km`` (haversine x the platform's road factor, default 1.28) is
the distance basis. The payable transport cost is::

    base_fee                       (settings.logistics_base_fee, or platform_config.logistics.base_fee_ngn)
  + distance_km * weight_tonnes * cost_per_km_per_tonne
  + refrigeration surcharge        (rate x (base + distance component), when refrigerated)
  + loading fee                    (loading_minutes / 60 * loading_hourly_rate_ngn)

Every returned estimate carries ``rules_version``, per-line ``basis`` and a
``provenance`` block naming where each rule came from, and states explicitly
that it makes **no vehicle availability claim** - availability comes only from
confirmed ``vehicle_availability`` rows.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Iterable

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.constants import (
    CURRENCY,
    DELIVERY_ASSIGNED,
    DELIVERY_CANCELLED,
    DELIVERY_DELIVERED,
    DELIVERY_DISPUTED,
    DELIVERY_EN_ROUTE,
    DELIVERY_FAILED,
    DELIVERY_IN_TRANSIT,
    DELIVERY_PICKED_UP,
    ORDER_AWAITING_PICKUP,
    ORDER_COMPLETED,
    ORDER_DELIVERED,
    ORDER_IN_TRANSIT,
    ORDER_PAID,
    ORDER_TRANSITIONS,
    ROLE_TRANSPORTER,
    STAFF_ROLES,
    VERIFICATION_VERIFIED,
)
from app.core.errors import ConflictError, NotFoundError, PermissionDenied, ValidationFailed
from app.models import (
    Delivery,
    FarmerProfile,
    Order,
    ProduceListing,
    StorageProvider,
    Transporter,
    User,
    Vehicle,
    VehicleAvailability,
    utcnow,
)
from app.services import orders as order_service
from app.services.audit import record as audit_record
from app.services.audit import snapshot
from app.services.geo import resolve_coordinates, road_distance_km
from app.services.ids import business_reference
from app.services.notifications import notify
from app.services.realtime import TOPIC_DELIVERIES, manager

RULES_VERSION = "logistics-v1.0"
CONSOLIDATION_DROPOFF_RADIUS_KM = 60.0
DELIVERY_TRANSITIONS: dict[str, list[str]] = {
    DELIVERY_ASSIGNED: [DELIVERY_EN_ROUTE, DELIVERY_PICKED_UP, DELIVERY_FAILED, DELIVERY_CANCELLED],
    DELIVERY_EN_ROUTE: [DELIVERY_PICKED_UP, DELIVERY_FAILED, DELIVERY_CANCELLED],
    DELIVERY_PICKED_UP: [DELIVERY_IN_TRANSIT, DELIVERY_FAILED, DELIVERY_CANCELLED],
    DELIVERY_IN_TRANSIT: [DELIVERY_DELIVERED, DELIVERY_FAILED],
    DELIVERY_DELIVERED: [DELIVERY_DISPUTED],
    DELIVERY_FAILED: [DELIVERY_DISPUTED, DELIVERY_CANCELLED, DELIVERY_ASSIGNED],
    DELIVERY_DISPUTED: [],
    DELIVERY_CANCELLED: [],
}
COMMITTED_DELIVERY_STATUSES = (DELIVERY_ASSIGNED, DELIVERY_EN_ROUTE, DELIVERY_PICKED_UP, DELIVERY_IN_TRANSIT)


def _is_staff(user: User) -> bool:
    return user.role in STAFF_ROLES


def _transporter_for(db: Session, user: User) -> Transporter | None:
    return db.execute(select(Transporter).where(Transporter.user_id == user.id)).scalar_one_or_none()


# --------------------------------------------------------------------------- #
# Transporters & vehicles
# --------------------------------------------------------------------------- #
def transporter_view(transporter: Transporter) -> dict:
    return {
        "id": transporter.id,
        "user_id": transporter.user_id,
        "company_name": transporter.company_name,
        "state": transporter.state,
        "lga": transporter.lga,
        "verification_status": transporter.verification_status,
        "rating": transporter.rating,
        "completed_deliveries": transporter.completed_deliveries,
        "created_at": transporter.created_at.isoformat() if transporter.created_at else None,
    }


def vehicle_view(vehicle: Vehicle) -> dict:
    return {
        "id": vehicle.id,
        "transporter_id": vehicle.transporter_id,
        "plate_number": vehicle.plate_number,
        "vehicle_type": vehicle.vehicle_type,
        "capacity_kg": float(vehicle.capacity_kg or 0),
        "capacity_crates": vehicle.capacity_crates,
        "refrigerated": vehicle.refrigerated,
        "length_m": vehicle.length_m,
        "is_active": vehicle.is_active,
    }


def availability_view(row: VehicleAvailability) -> dict:
    return {
        "id": row.id,
        "vehicle_id": row.vehicle_id,
        "available_from": row.available_from.isoformat() if row.available_from else None,
        "available_to": row.available_to.isoformat() if row.available_to else None,
        "origin_state": row.origin_state,
        "destination_states": row.destination_states or [],
        "rate_per_km": float(row.rate_per_km) if row.rate_per_km is not None else None,
        "rate_per_trip": float(row.rate_per_trip) if row.rate_per_trip is not None else None,
        "status": row.status,
        "confirmed": row.status == "available",
    }


def create_transporter(db: Session, *, user: User, data: dict) -> Transporter:
    if user.role not in (ROLE_TRANSPORTER,) + tuple(STAFF_ROLES):
        raise PermissionDenied("Only transporters or staff may register a transporter profile", code="role_not_allowed")
    existing = _transporter_for(db, user)
    if existing is not None:
        raise ConflictError("A transporter profile already exists for this user", code="transporter_exists",
                            details={"transporter_id": existing.id})
    transporter = Transporter(
        user_id=user.id,
        company_name=data["company_name"],
        state=data.get("state") or "Kwara",
        lga=data.get("lga"),
        bank_name=data.get("bank_name"),
        account_number=data.get("account_number"),
        verification_status=VERIFICATION_VERIFIED if _is_staff(user) else "pending",
    )
    db.add(transporter)
    db.flush()
    audit_record(db, action="transporter.created", entity_type="transporter", entity_id=transporter.id,
                 actor=user, after=snapshot(transporter))
    db.commit()
    db.refresh(transporter)
    return transporter


def list_transporters(db: Session, *, state: str | None = None, verification_status: str | None = None):
    stmt = select(Transporter)
    if state:
        stmt = stmt.where(Transporter.state == state)
    if verification_status:
        stmt = stmt.where(Transporter.verification_status == verification_status)
    return stmt.order_by(Transporter.created_at.desc())


def update_transporter(db: Session, transporter: Transporter, *, actor: User, data: dict) -> Transporter:
    before = snapshot(transporter)
    for field in ("company_name", "state", "lga", "bank_name", "account_number"):
        if field in data and data[field] is not None:
            setattr(transporter, field, data[field])
    audit_record(db, action="transporter.updated", entity_type="transporter", entity_id=transporter.id,
                 actor=actor, before=before, after=snapshot(transporter))
    db.commit()
    db.refresh(transporter)
    return transporter


def create_vehicle(db: Session, *, transporter: Transporter, actor: User, data: dict) -> Vehicle:
    duplicate = db.execute(select(Vehicle).where(Vehicle.plate_number == data["plate_number"])).scalar_one_or_none()
    if duplicate is not None:
        raise ConflictError("A vehicle with this plate number already exists", code="plate_exists",
                            details={"vehicle_id": duplicate.id})
    vehicle = Vehicle(
        transporter_id=transporter.id,
        plate_number=data["plate_number"].upper(),
        vehicle_type=data.get("vehicle_type") or "pickup",
        capacity_kg=float(data["capacity_kg"]),
        capacity_crates=data.get("capacity_crates"),
        refrigerated=bool(data.get("refrigerated", False)),
        length_m=data.get("length_m"),
        is_active=True,
    )
    db.add(vehicle)
    db.flush()
    audit_record(db, action="vehicle.created", entity_type="vehicle", entity_id=vehicle.id, actor=actor,
                 after=snapshot(vehicle))
    db.commit()
    db.refresh(vehicle)
    return vehicle


def list_vehicles(db: Session, *, transporter_id: str | None = None, active_only: bool = True):
    stmt = select(Vehicle)
    if transporter_id:
        stmt = stmt.where(Vehicle.transporter_id == transporter_id)
    if active_only:
        stmt = stmt.where(Vehicle.is_active.is_(True))
    return stmt.order_by(Vehicle.created_at.desc())


def get_vehicle(db: Session, vehicle_id: str) -> Vehicle:
    vehicle = db.get(Vehicle, vehicle_id)
    if vehicle is None:
        raise NotFoundError(f"Vehicle '{vehicle_id}' not found")
    return vehicle


def update_vehicle(db: Session, vehicle: Vehicle, *, actor: User, data: dict) -> Vehicle:
    before = snapshot(vehicle)
    for field in ("vehicle_type", "capacity_kg", "capacity_crates", "refrigerated", "length_m", "is_active"):
        if field in data and data[field] is not None:
            setattr(vehicle, field, data[field])
    audit_record(db, action="vehicle.updated", entity_type="vehicle", entity_id=vehicle.id, actor=actor,
                 before=before, after=snapshot(vehicle))
    db.commit()
    db.refresh(vehicle)
    return vehicle


def create_availability(db: Session, *, transporter: Transporter, actor: User, data: dict) -> VehicleAvailability:
    vehicle = get_vehicle(db, data["vehicle_id"])
    if vehicle.transporter_id != transporter.id:
        raise PermissionDenied("Vehicle does not belong to this transporter", code="vehicle_not_owned")
    row = VehicleAvailability(
        vehicle_id=vehicle.id,
        available_from=data["available_from"],
        available_to=data.get("available_to"),
        origin_state=data.get("origin_state") or transporter.state,
        destination_states=data.get("destination_states") or [],
        rate_per_km=data.get("rate_per_km"),
        rate_per_trip=data.get("rate_per_trip"),
        status=data.get("status") or "available",
    )
    db.add(row)
    db.flush()
    audit_record(db, action="vehicle_availability.created", entity_type="vehicle_availability", entity_id=row.id,
                 actor=actor, after=snapshot(row))
    db.commit()
    db.refresh(row)
    return row


def list_availability(db: Session, *, vehicle_id: str | None = None, origin_state: str | None = None,
                      status: str | None = None):
    stmt = select(VehicleAvailability)
    if vehicle_id:
        stmt = stmt.where(VehicleAvailability.vehicle_id == vehicle_id)
    if origin_state:
        stmt = stmt.where(VehicleAvailability.origin_state == origin_state)
    if status:
        stmt = stmt.where(VehicleAvailability.status == status)
    return stmt.order_by(VehicleAvailability.available_from.asc())


# --------------------------------------------------------------------------- #
# Cost estimation
# --------------------------------------------------------------------------- #
def _coords(lat: float | None, lon: float | None, state: str | None, lga: str | None) -> tuple[float, float, str] | None:
    if lat is not None and lon is not None:
        return float(lat), float(lon), "request_coordinates"
    resolved = resolve_coordinates(state, lga)
    if resolved is not None:
        return resolved[0], resolved[1], f"state_centroid:{state}"
    return None


def estimate_transport(db: Session, *, pickup: tuple[float, float, str], dropoff: tuple[float, float, str],
                       weight_kg: float, refrigerated: bool = False) -> dict:
    """Itemised transport cost breakdown (no availability claim)."""
    weight_kg = float(weight_kg)
    if weight_kg <= 0:
        raise ValidationFailed("weight_kg must be greater than zero")
    rules, provenance = order_service.logistics_rules(db)
    distance = road_distance_km(pickup[0], pickup[1], dropoff[0], dropoff[1], road_factor=rules["road_factor"])
    if distance is None:
        raise ValidationFailed(
            "Could not resolve pickup/dropoff coordinates",
            code="distance_unresolved",
            details={"hint": "supply coordinates or a supported state/lga"},
        )
    tonnes = round(weight_kg / 1000.0, 3)
    base_fee = round(rules["base_fee_ngn"], 2)
    distance_component = round(distance * tonnes * rules["cost_per_km_per_tonne_ngn"], 2)
    refrigeration = round((base_fee + distance_component) * rules["refrigeration_surcharge_rate"], 2) if refrigerated else 0.0
    loading = round((rules["loading_minutes"] / 60.0) * rules["loading_hourly_rate_ngn"], 2)
    total = round(base_fee + distance_component + refrigeration + loading, 2)

    breakdown = [
        {"item": "base_fee", "amount": base_fee, "unit_rate": base_fee, "unit": "trip",
         "basis": "Fixed dispatch fee per trip (settings.logistics_base_fee / platform_config.logistics.base_fee_ngn)"},
        {"item": "distance", "amount": distance_component, "unit_rate": rules["cost_per_km_per_tonne_ngn"],
         "unit": "NGN/km/tonne",
         "basis": f"{distance} km x {tonnes} tonnes x NGN {rules['cost_per_km_per_tonne_ngn']}/km/tonne"},
        {"item": "refrigeration", "amount": refrigeration,
         "unit_rate": rules["refrigeration_surcharge_rate"], "unit": "rate",
         "basis": "Cold-chain surcharge rate applied to base + distance component" if refrigerated else "Not refrigerated"},
        {"item": "loading", "amount": loading, "unit_rate": rules["loading_hourly_rate_ngn"], "unit": "NGN/hour",
         "basis": f"{rules['loading_minutes']} minutes loading time at the platform hourly rate"},
    ]
    return {
        "distance_km": distance,
        "weight_kg": weight_kg,
        "weight_tonnes": tonnes,
        "refrigerated": refrigerated,
        "breakdown": breakdown,
        "total_cost_ngn": total,
        "currency": CURRENCY,
        "rules_version": RULES_VERSION,
        "is_estimate": True,
        "availability_claim": False,
        "provenance": {
            "distance_method": "haversine x road_factor (app.services.geo.road_distance_km)",
            "road_factor": rules["road_factor"],
            "pickup_source": pickup[2],
            "dropoff_source": dropoff[2],
            **provenance,
        },
        "note": "Cost estimate only - it does not confirm that a vehicle is available for the window.",
    }


def estimate_for_request(db: Session, *, pickup_state: str | None, pickup_lga: str | None,
                         pickup_latitude: float | None, pickup_longitude: float | None,
                         dropoff_state: str | None, dropoff_lga: str | None,
                         dropoff_latitude: float | None, dropoff_longitude: float | None,
                         weight_kg: float, refrigerated: bool) -> dict:
    pickup = _coords(pickup_latitude, pickup_longitude, pickup_state, pickup_lga)
    dropoff = _coords(dropoff_latitude, dropoff_longitude, dropoff_state, dropoff_lga)
    if pickup is None or dropoff is None:
        raise ValidationFailed(
            "Could not resolve pickup/dropoff coordinates",
            code="distance_unresolved",
            details={"pickup_resolved": pickup is not None, "dropoff_resolved": dropoff is not None},
        )
    return estimate_transport(db, pickup=pickup, dropoff=dropoff, weight_kg=weight_kg, refrigerated=refrigerated)


# --------------------------------------------------------------------------- #
# Confirmed availability search
# --------------------------------------------------------------------------- #
def available_vehicles(db: Session, *, required_on: datetime, origin_state: str | None = None,
                       destination_state: str | None = None, weight_kg: float | None = None,
                       refrigerated: bool | None = None) -> list[dict]:
    """Only vehicles with a confirmed availability row covering the window."""
    stmt = (
        select(Vehicle, VehicleAvailability, Transporter)
        .join(VehicleAvailability, VehicleAvailability.vehicle_id == Vehicle.id)
        .join(Transporter, Transporter.id == Vehicle.transporter_id)
        .where(
            Vehicle.is_active.is_(True),
            VehicleAvailability.status == "available",
            VehicleAvailability.available_from <= required_on,
            or_(VehicleAvailability.available_to.is_(None), VehicleAvailability.available_to >= required_on),
        )
    )
    if origin_state:
        stmt = stmt.where(VehicleAvailability.origin_state == origin_state)
    if weight_kg is not None:
        stmt = stmt.where(Vehicle.capacity_kg >= float(weight_kg))
    if refrigerated:
        stmt = stmt.where(Vehicle.refrigerated.is_(True))

    committed = select(Delivery.vehicle_id).where(
        Delivery.status.in_(COMMITTED_DELIVERY_STATUSES),
        or_(Delivery.eta.is_(None), Delivery.eta >= required_on),
    )
    stmt = stmt.where(Vehicle.id.not_in(committed))

    rows = db.execute(stmt).all()
    results = []
    for vehicle, availability, transporter in rows:
        destinations = availability.destination_states or []
        if destination_state and destinations and destination_state not in destinations:
            continue
        results.append({
            "vehicle": vehicle_view(vehicle),
            "transporter": transporter_view(transporter),
            "availability": availability_view(availability),
            "confirmed_availability": True,
            "basis": "vehicle_availability row covers required_on with status=available and no committed delivery",
            "capacity_ok": weight_kg is None or float(vehicle.capacity_kg or 0) >= float(weight_kg),
        })
    return results


# --------------------------------------------------------------------------- #
# Assignment & consolidation
# --------------------------------------------------------------------------- #
def _order_pickup(db: Session, order: Order) -> tuple[float, float, str] | None:
    listing = db.get(ProduceListing, order.listing_id) if order.listing_id else None
    if listing is not None and listing.latitude is not None and listing.longitude is not None:
        return float(listing.latitude), float(listing.longitude), f"listing:{listing.reference}"
    return None


def _order_dropoff(order: Order) -> tuple[float, float, str] | None:
    if order.delivery_latitude is not None and order.delivery_longitude is not None:
        return float(order.delivery_latitude), float(order.delivery_longitude), "order_delivery_coordinates"
    return None


def _fallback_coords_from_users(db: Session, order: Order) -> tuple[tuple | None, tuple | None]:
    farmer = db.get(User, order.farmer_id)
    buyer = db.get(User, order.buyer_id)
    pickup = _order_pickup(db, order)
    dropoff = _order_dropoff(order)
    if pickup is None and farmer is not None:
        pickup = _coords(None, None, farmer.state, farmer.lga)
    if dropoff is None and buyer is not None:
        dropoff = _coords(None, None, buyer.state, buyer.lga)
    return pickup, dropoff


def _gmaps_url(lat: float | None, lon: float | None) -> str | None:
    if lat is None or lon is None:
        return None
    return f"https://www.google.com/maps?q={lat},{lon}"


def delivery_view(delivery: Delivery) -> dict:
    return {
        "id": delivery.id,
        "order_id": delivery.order_id,
        "transporter_id": delivery.transporter_id,
        "vehicle_id": delivery.vehicle_id,
        "pickup_address": delivery.pickup_address,
        "dropoff_address": delivery.dropoff_address,
        "distance_km": delivery.distance_km,
        "cost": float(delivery.cost) if delivery.cost is not None else None,
        "currency": delivery.currency,
        "cost_breakdown": delivery.cost_breakdown or {},
        "status": delivery.status,
        "consolidation_group": delivery.consolidation_group,
        "assigned_at": delivery.assigned_at.isoformat() if delivery.assigned_at else None,
        "picked_up_at": delivery.picked_up_at.isoformat() if delivery.picked_up_at else None,
        "delivered_at": delivery.delivered_at.isoformat() if delivery.delivered_at else None,
        "eta": delivery.eta.isoformat() if delivery.eta else None,
        "proof_url": delivery.proof_url,
        "proof_notes": delivery.proof_notes,
        "signature_name": delivery.signature_name,
        "tracking_events": len(delivery.tracking or []),
        "pickup_map": _gmaps_url(delivery.pickup_latitude, delivery.pickup_longitude),
        "dropoff_map": _gmaps_url(delivery.dropoff_latitude, delivery.dropoff_longitude),
        "allowed_transitions": list(DELIVERY_TRANSITIONS.get(delivery.status, [])),
    }


def assign_vehicle(db: Session, *, order: Order, vehicle: Vehicle, actor: User,
                   data: dict | None = None, request_id: str | None = None) -> dict:
    data = data or {}
    transporter = db.get(Transporter, vehicle.transporter_id)
    if transporter is None:
        raise NotFoundError("Vehicle has no transporter profile")
    if actor.role == ROLE_TRANSPORTER:
        own = _transporter_for(db, actor)
        if own is None or own.id != transporter.id:
            raise PermissionDenied("Transporters may only assign their own vehicles", code="vehicle_not_owned")

    if order.status not in (ORDER_PAID,):
        raise ConflictError(
            f"Order {order.order_number} is {order.status}; transport can be assigned once payment is verified",
            code="order_not_ready_for_transport",
            details={"order_status": order.status},
        )
    existing = db.execute(select(Delivery).where(Delivery.order_id == order.id)).scalars().first()
    if existing is not None:
        if existing.status in (DELIVERY_CANCELLED, DELIVERY_FAILED):
            raise ConflictError(
                "An earlier delivery exists for this order; create a new assignment explicitly",
                code="delivery_exists",
                details={"delivery_id": existing.id, "status": existing.status},
            )
        return {"delivery": delivery_view(existing), "replayed": True,
                "message": "Order already has an active delivery"}

    weight_kg = float(order.quantity_kg or order.quantity or 0)
    if float(vehicle.capacity_kg or 0) < weight_kg:
        raise ConflictError(
            f"Vehicle capacity {vehicle.capacity_kg}kg is below the order weight {weight_kg}kg",
            code="insufficient_capacity",
            details={"vehicle_capacity_kg": float(vehicle.capacity_kg or 0), "order_weight_kg": weight_kg},
        )

    pickup, dropoff = _fallback_coords_from_users(db, order)
    estimate = None
    if pickup and dropoff:
        estimate = estimate_transport(db, pickup=pickup, dropoff=dropoff, weight_kg=weight_kg,
                                      refrigerated=bool(vehicle.refrigerated))
    now = utcnow()
    delivery = Delivery(
        order_id=order.id,
        transporter_id=transporter.id,
        vehicle_id=vehicle.id,
        pickup_address=data.get("pickup_address") or (order.meta or {}).get("pickup_address"),
        pickup_latitude=pickup[0] if pickup else None,
        pickup_longitude=pickup[1] if pickup else None,
        dropoff_address=data.get("dropoff_address") or order.delivery_address,
        dropoff_latitude=dropoff[0] if dropoff else None,
        dropoff_longitude=dropoff[1] if dropoff else None,
        distance_km=estimate["distance_km"] if estimate else None,
        cost=estimate["total_cost_ngn"] if estimate else 0.0,
        currency=CURRENCY,
        cost_breakdown=estimate or {},
        status=DELIVERY_ASSIGNED,
        assigned_at=now,
        eta=now + timedelta(hours=float(data.get("eta_hours") or 12)),
        tracking=[{
            "status": DELIVERY_ASSIGNED,
            "at": now.isoformat(),
            "note": f"Vehicle {vehicle.plate_number} assigned to order {order.order_number}",
            "by": actor.id,
        }],
    )
    db.add(delivery)
    db.flush()

    if estimate:
        totals = order_service.compute_totals(db, unit_price=float(order.unit_price or 0),
                                              quantity=float(order.quantity or 0),
                                              logistics_fee=estimate["total_cost_ngn"])
        order.logistics_fee = totals["logistics_fee"]
        order.platform_fee = totals["platform_fee"]
        order.total_amount = totals["total_amount"]
        order.meta = {**(order.meta or {}), "price_breakdown": totals,
                      "transport": {"distance_km": estimate["distance_km"],
                                    "rules_version": estimate["rules_version"]}}

    if ORDER_AWAITING_PICKUP in ORDER_TRANSITIONS.get(order.status, []):
        order_service.transition(db, order, ORDER_AWAITING_PICKUP, actor=actor,
                                 note=f"transport assigned ({vehicle.plate_number})", request_id=request_id)

    audit_record(db, action="delivery.assigned", entity_type="delivery", entity_id=delivery.id, actor=actor,
                 after={**snapshot(delivery), "order_id": order.id, "vehicle_id": vehicle.id}, request_id=request_id)
    for user_id, title, body in (
        (order.buyer_id, "Transport assigned", f"Order {order.order_number} is awaiting pickup by {transporter.company_name}."),
        (order.farmer_id, "Transport assigned", f"{transporter.company_name} will pick up order {order.order_number}."),
    ):
        notify(db, user=user_id, title=title, body=body, category="deliveries", channels=("in_app",),
               template="delivery.assigned",
               payload={"order_id": order.id, "delivery_id": delivery.id, "vehicle_id": vehicle.id},
               dedupe_key=f"delivery:{delivery.id}:assigned:{user_id}")
    notify(db, user=transporter.user_id, title="New delivery assignment",
           body=f"Order {order.order_number} is assigned to vehicle {vehicle.plate_number}.",
           category="deliveries", channels=("in_app",), template="delivery.assigned.transporter",
           payload={"order_id": order.id, "delivery_id": delivery.id},
           dedupe_key=f"delivery:{delivery.id}:assigned:transporter")
    manager.publish(TOPIC_DELIVERIES, {"type": "delivery.assigned", "delivery_id": delivery.id,
                                      "order_id": order.id, "status": delivery.status})
    db.commit()
    db.refresh(delivery)
    return {"delivery": delivery_view(delivery), "replayed": False, "estimate": estimate,
            "order": {"id": order.id, "status": order.status, "logistics_fee": float(order.logistics_fee or 0),
                      "total_amount": float(order.total_amount or 0)}}


def consolidate(db: Session, *, orders: list[Order], actor: User) -> dict:
    if len(orders) < 2:
        raise ValidationFailed("Consolidation needs at least two orders")
    if len({order.buyer_id for order in orders}) > 1:
        raise ValidationFailed("Consolidation requires orders from the same buyer", code="mixed_buyers")
    eligible = [order for order in orders if order.status in (ORDER_PAID, ORDER_AWAITING_PICKUP, ORDER_IN_TRANSIT)]
    if len(eligible) != len(orders):
        raise ConflictError(
            "All orders must be paid (or awaiting pickup) to consolidate",
            code="orders_not_consolidatable",
            details={"statuses": {o.order_number: o.status for o in orders}},
        )

    total_weight = round(sum(float(o.quantity_kg or o.quantity or 0) for o in orders), 3)
    dropoffs = []
    pickups = []
    for order in orders:
        pickup, dropoff = _fallback_coords_from_users(db, order)
        if pickup:
            pickups.append(pickup)
        if dropoff:
            dropoffs.append(dropoff)
    if not dropoffs or not pickups:
        raise ValidationFailed("Could not resolve pickup/dropoff coordinates for consolidation",
                               code="distance_unresolved")

    base_dropoff = dropoffs[0]
    spread = [
        road_distance_km(base_dropoff[0], base_dropoff[1], d[0], d[1]) or 0.0 for d in dropoffs[1:]
    ]
    same_corridor = all(distance <= CONSOLIDATION_DROPOFF_RADIUS_KM for distance in spread)

    combined = estimate_transport(db, pickup=pickups[0], dropoff=base_dropoff, weight_kg=total_weight,
                                  refrigerated=False)
    individual_total = 0.0
    per_order = []
    for order, pickup, dropoff in zip(orders, pickups, dropoffs):
        weight = float(order.quantity_kg or order.quantity or 0)
        single = estimate_transport(db, pickup=pickup, dropoff=dropoff, weight_kg=weight, refrigerated=False)
        individual_total += single["total_cost_ngn"]
        per_order.append({"order_id": order.id, "order_number": order.order_number, "weight_kg": weight,
                          "standalone_cost_ngn": single["total_cost_ngn"],
                          "distance_km": single["distance_km"]})
    individual_total = round(individual_total, 2)
    saving = round(individual_total - combined["total_cost_ngn"], 2)

    candidates = available_vehicles(db, required_on=utcnow(), weight_kg=total_weight, origin_state=None)
    feasible = bool(same_corridor and saving > 0)
    reasons = []
    if not same_corridor:
        reasons.append(f"drop-off points are more than {CONSOLIDATION_DROPOFF_RADIUS_KM} km apart (max {max(spread, default=0)} km)")
    if saving <= 0:
        reasons.append("a combined trip is not cheaper than the standalone trips")
    if not candidates:
        reasons.append("no vehicle with confirmed availability covers the combined weight")

    return {
        "feasible": feasible,
        "reasons": reasons,
        "orders": per_order,
        "total_weight_kg": total_weight,
        "required_capacity_kg": total_weight,
        "corridor": {
            "pickup": {"latitude": pickups[0][0], "longitude": pickups[0][1], "source": pickups[0][2]},
            "dropoff": {"latitude": base_dropoff[0], "longitude": base_dropoff[1], "source": base_dropoff[2]},
            "max_dropoff_spread_km": round(max(spread, default=0.0), 2),
            "same_corridor": same_corridor,
            "radius_km": CONSOLIDATION_DROPOFF_RADIUS_KM,
        },
        "individual_total_ngn": individual_total,
        "combined_trip": combined,
        "saving_ngn": saving,
        "saving_pct": round((saving / individual_total) * 100, 2) if individual_total else 0.0,
        "candidate_vehicles": candidates,
        "rules_version": RULES_VERSION,
        "is_estimate": True,
    }


# --------------------------------------------------------------------------- #
# Storage providers
# --------------------------------------------------------------------------- #
def storage_provider_view(provider: StorageProvider) -> dict:
    capacity = float(provider.capacity_kg or 0)
    available = float(provider.available_capacity_kg or 0)
    return {
        "id": provider.id,
        "user_id": provider.user_id,
        "name": provider.name,
        "state": provider.state,
        "lga": provider.lga,
        "latitude": provider.latitude,
        "longitude": provider.longitude,
        "capacity_kg": capacity,
        "available_capacity_kg": available,
        "utilisation_pct": round((1 - (available / capacity)) * 100, 2) if capacity else 0.0,
        "temperature_controlled": provider.temperature_controlled,
        "temperature_range": provider.temperature_range,
        "price_per_kg_day": float(provider.price_per_kg_day) if provider.price_per_kg_day is not None else None,
        "verified": provider.verified,
        "created_at": provider.created_at.isoformat() if provider.created_at else None,
    }


def create_storage_provider(db: Session, *, actor: User, data: dict) -> StorageProvider:
    provider = StorageProvider(
        user_id=actor.id,
        name=data["name"],
        state=data.get("state") or "Kwara",
        lga=data.get("lga"),
        latitude=data.get("latitude"),
        longitude=data.get("longitude"),
        capacity_kg=float(data["capacity_kg"]),
        available_capacity_kg=float(data["capacity_kg"]),
        temperature_controlled=bool(data.get("temperature_controlled", False)),
        temperature_range=data.get("temperature_range"),
        price_per_kg_day=data.get("price_per_kg_day"),
        verified=_is_staff(actor),
    )
    db.add(provider)
    db.flush()
    audit_record(db, action="storage_provider.created", entity_type="storage_provider", entity_id=provider.id,
                 actor=actor, after=snapshot(provider))
    db.commit()
    db.refresh(provider)
    return provider


def list_storage_providers(db: Session, *, state: str | None = None, temperature_controlled: bool | None = None,
                           min_capacity_kg: float | None = None):
    stmt = select(StorageProvider)
    if state:
        stmt = stmt.where(StorageProvider.state == state)
    if temperature_controlled is not None:
        stmt = stmt.where(StorageProvider.temperature_controlled.is_(temperature_controlled))
    if min_capacity_kg is not None:
        stmt = stmt.where(StorageProvider.available_capacity_kg >= float(min_capacity_kg))
    return stmt.order_by(StorageProvider.created_at.desc())


def reserve_capacity(db: Session, *, provider: StorageProvider, quantity_kg: float, days: int,
                     actor: User, order_id: str | None = None) -> dict:
    quantity_kg = float(quantity_kg)
    if quantity_kg <= 0:
        raise ValidationFailed("quantity_kg must be greater than zero")
    result = db.execute(
        update(StorageProvider)
        .where(StorageProvider.id == provider.id,
               StorageProvider.available_capacity_kg >= quantity_kg)
        .values(available_capacity_kg=StorageProvider.available_capacity_kg - quantity_kg)
    )
    if result.rowcount != 1:
        db.refresh(provider)
        raise ConflictError(
            "Insufficient storage capacity",
            code="insufficient_storage_capacity",
            details={"requested_kg": quantity_kg, "available_kg": float(provider.available_capacity_kg or 0)},
        )
    db.refresh(provider)
    now = utcnow()
    price = float(provider.price_per_kg_day or 0.0)
    cost = round(quantity_kg * days * price, 2)
    entry = audit_record(
        db,
        action="storage.capacity_reserved",
        entity_type="storage_provider",
        entity_id=provider.id,
        actor=actor,
        after={"quantity_kg": quantity_kg, "days": days, "cost_ngn": cost, "order_id": order_id,
               "available_capacity_kg": float(provider.available_capacity_kg or 0)},
    )
    db.commit()
    db.refresh(provider)
    return {
        "reservation_id": entry.id,
        "provider": storage_provider_view(provider),
        "quantity_kg": quantity_kg,
        "days": days,
        "price_per_kg_day": price,
        "cost_ngn": cost,
        "currency": CURRENCY,
        "starts_at": now.isoformat(),
        "ends_at": (now + timedelta(days=days)).isoformat(),
        "order_id": order_id,
        "ledger": "capacity decrement + audit_log entry (no dedicated reservation table in the shared schema)",
    }


# --------------------------------------------------------------------------- #
# Deliveries
# --------------------------------------------------------------------------- #
def get_delivery(db: Session, delivery_id: str) -> Delivery:
    delivery = db.get(Delivery, delivery_id)
    if delivery is None:
        raise NotFoundError(f"Delivery '{delivery_id}' not found")
    return delivery


def deliveries_query(db: Session, user: User, *, status: str | None = None):
    stmt = select(Delivery)
    if user.role not in STAFF_ROLES:
        if user.role == ROLE_TRANSPORTER:
            own = _transporter_for(db, user)
            stmt = stmt.where(Delivery.transporter_id == (own.id if own else ""))
        else:
            stmt = stmt.where(Delivery.order_id.in_(select(Order.id).where(
                or_(Order.buyer_id == user.id, Order.farmer_id == user.id)
            )))
    if status:
        stmt = stmt.where(Delivery.status == status)
    return stmt.order_by(Delivery.created_at.desc())


def _can_manage_delivery(db: Session, delivery: Delivery, user: User) -> bool:
    if user.role in STAFF_ROLES:
        return True
    if user.role == ROLE_TRANSPORTER:
        own = _transporter_for(db, user)
        return own is not None and own.id == delivery.transporter_id
    return False


def update_delivery_status(db: Session, delivery: Delivery, *, new_status: str, actor: User,
                           note: str | None = None, latitude: float | None = None,
                           longitude: float | None = None, request_id: str | None = None) -> dict:
    if not _can_manage_delivery(db, delivery, actor):
        raise PermissionDenied("Only the assigned transporter or staff may update this delivery",
                              code="not_delivery_owner")
    if new_status == delivery.status:
        return {"delivery": delivery_view(delivery), "replayed": True}
    allowed = DELIVERY_TRANSITIONS.get(delivery.status, [])
    if new_status not in allowed:
        raise ConflictError(
            f"Illegal delivery transition {delivery.status} -> {new_status}",
            code="illegal_delivery_transition",
            details={"from": delivery.status, "to": new_status, "allowed": allowed},
        )

    before = snapshot(delivery)
    delivery.status = new_status
    now = utcnow()
    if new_status in (DELIVERY_PICKED_UP,):
        delivery.picked_up_at = now
    if new_status == DELIVERY_DELIVERED:
        delivery.delivered_at = now

    event = {"status": new_status, "at": now.isoformat(), "note": note, "by": actor.id}
    if latitude is not None and longitude is not None:
        event["location"] = {"latitude": latitude, "longitude": longitude}
    delivery.tracking = [*(delivery.tracking or []), event]

    order = db.get(Order, delivery.order_id)
    synced_order_status = order.status
    if new_status in (DELIVERY_PICKED_UP, DELIVERY_IN_TRANSIT) and order.status == ORDER_AWAITING_PICKUP:
        order_service.transition(db, order, ORDER_IN_TRANSIT, actor=actor,
                                 note=f"delivery {delivery.id} {new_status}", request_id=request_id)
        synced_order_status = order.status
    elif new_status == DELIVERY_DELIVERED:
        if ORDER_DELIVERED in ORDER_TRANSITIONS.get(order.status, []):
            order_service.transition(db, order, ORDER_DELIVERED, actor=actor,
                                     note=f"delivery {delivery.id} delivered", request_id=request_id)
        order.delivered_at = order.delivered_at or now
        synced_order_status = order.status
        transporter = db.get(Transporter, delivery.transporter_id) if delivery.transporter_id else None
        if transporter is not None:
            transporter.completed_deliveries = int(transporter.completed_deliveries or 0) + 1

    audit_record(db, action=f"delivery.{new_status}", entity_type="delivery", entity_id=delivery.id,
                 actor=actor, before=before, after=snapshot(delivery), request_id=request_id)
    for user_id in {order.buyer_id, order.farmer_id}:
        notify(db, user=user_id, title="Delivery update",
               body=f"Delivery for order {order.order_number} is now {new_status.replace('_', ' ')}.",
               category="deliveries", channels=("in_app",), template=f"delivery.{new_status}",
               payload={"order_id": order.id, "delivery_id": delivery.id, "status": new_status},
               dedupe_key=f"delivery:{delivery.id}:{new_status}:{user_id}")
    manager.publish(TOPIC_DELIVERIES, {"type": "delivery.status", "delivery_id": delivery.id,
                                      "order_id": order.id, "status": new_status})
    db.commit()
    db.refresh(delivery)
    db.refresh(order)
    return {"delivery": delivery_view(delivery),
            "order": {"id": order.id, "status": synced_order_status},
            "tracking_event": event}


def attach_proof(db: Session, delivery: Delivery, *, actor: User, signature_name: str,
                 notes: str | None = None, proof_url: str | None = None) -> dict:
    if not _can_manage_delivery(db, delivery, actor):
        raise PermissionDenied("Only the assigned transporter or staff may upload proof", code="not_delivery_owner")
    if delivery.status not in (DELIVERY_IN_TRANSIT, DELIVERY_DELIVERED):
        raise ConflictError(
            f"Proof of delivery requires an in-transit or delivered shipment (currently {delivery.status})",
            code="delivery_not_ready_for_proof",
        )
    before = snapshot(delivery)
    delivery.signature_name = signature_name
    delivery.proof_notes = notes
    if proof_url:
        delivery.proof_url = proof_url
    now = utcnow()
    delivery.tracking = [*(delivery.tracking or []), {
        "status": "proof_of_delivery", "at": now.isoformat(), "note": notes or "Proof of delivery captured",
        "signature_name": signature_name, "proof_url": delivery.proof_url, "by": actor.id,
    }]
    audit_record(db, action="delivery.proof_uploaded", entity_type="delivery", entity_id=delivery.id,
                 actor=actor, before=before, after=snapshot(delivery))
    db.commit()
    db.refresh(delivery)
    return delivery_view(delivery)


def confirm_delivery(db: Session, delivery: Delivery, *, actor: User, notes: str | None = None,
                     request_id: str | None = None) -> dict:
    order = db.get(Order, delivery.order_id)
    if actor.id != order.buyer_id and actor.role not in STAFF_ROLES:
        raise PermissionDenied("Only the buyer (or staff) may confirm receipt", code="not_buyer")
    if delivery.status != DELIVERY_DELIVERED:
        raise ConflictError(
            f"Delivery is {delivery.status}; confirm receipt after the transporter marks it delivered",
            code="delivery_not_delivered",
            details={"delivery_status": delivery.status},
        )
    now = utcnow()
    if order.status != ORDER_COMPLETED:
        if ORDER_COMPLETED in ORDER_TRANSITIONS.get(order.status, []):
            order_service.transition(db, order, ORDER_COMPLETED, actor=actor,
                                     note=notes or "buyer confirmed receipt", request_id=request_id)
        else:
            raise ConflictError(
                f"Order {order.order_number} is {order.status} and cannot be completed",
                code="illegal_transition",
                details={"order_status": order.status},
            )
    order.delivered_at = order.delivered_at or delivery.delivered_at or now
    delivery.tracking = [*(delivery.tracking or []), {
        "status": "buyer_confirmed", "at": now.isoformat(), "note": notes, "by": actor.id,
    }]

    profile = db.execute(select(FarmerProfile).where(FarmerProfile.user_id == order.farmer_id)).scalar_one_or_none()
    if profile is not None:
        profile.total_completed_orders = int(profile.total_completed_orders or 0) + 1
        profile.total_volume_kg = float(profile.total_volume_kg or 0) + float(order.quantity_kg or 0)

    if order.listing_id:
        listing = db.get(ProduceListing, order.listing_id)
        # quantity_reserved is tracked in kg (see services/inventory.reserve and the
        # listed_supply_kg metrics), so compare it with quantity_kg, not the unit count.
        capacity_kg = float(listing.quantity_kg or 0) if listing is not None else 0.0
        if listing is not None and capacity_kg > 0 and float(listing.quantity_reserved or 0) >= capacity_kg:
            listing.status = "sold"
            listing.sold_at = listing.sold_at or now

    audit_record(db, action="delivery.confirmed", entity_type="delivery", entity_id=delivery.id, actor=actor,
                 after={"order_id": order.id, "order_status": order.status, "confirmed_at": now.isoformat()},
                 request_id=request_id)
    for user_id in {order.buyer_id, order.farmer_id}:
        notify(db, user=user_id, title="Delivery confirmed",
               body=f"Order {order.order_number} is complete.",
               category="orders", channels=("in_app",), template="order.completed",
               payload={"order_id": order.id, "delivery_id": delivery.id},
               dedupe_key=f"order:{order.id}:completed:{user_id}")
    db.commit()
    db.refresh(order)
    db.refresh(delivery)
    return {"delivery": delivery_view(delivery), "order": order_service.order_summary(db, order)}


def tracking(db: Session, delivery: Delivery) -> dict:
    return {
        "delivery_id": delivery.id,
        "order_id": delivery.order_id,
        "status": delivery.status,
        "eta": delivery.eta.isoformat() if delivery.eta else None,
        "events": delivery.tracking or [],
        "proof": {"url": delivery.proof_url, "signature_name": delivery.signature_name,
                  "notes": delivery.proof_notes},
    }
