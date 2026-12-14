"""Tools the agents call.

Every tool is a real database/domain operation, and every call is recorded with
its arguments, a bounded result digest, duration and status so the resulting
``ToolInvocation`` rows are an auditable trace of what the agents actually did.

Tools are plain functions ``(db, **kwargs) -> dict`` registered in
``TOOL_REGISTRY``; :class:`Toolbox` executes and records them.
"""
from __future__ import annotations

import inspect
import time
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.constants import (
    CURRENCY,
    DEMAND_CANCELLED,
    DEMAND_FULFILLED,
    LISTING_SELLABLE,
)
from app.core.config import settings
from app.core.errors import NotFoundError
from app.models import (
    DemandRequest,
    ProduceListing,
    Vehicle,
    VehicleAvailability,
    utcnow,
)
from app.services import matching as matching_service
from app.services import market as market_service
from app.services import units as unit_service
from app.services.geo import road_distance_km, resolve_coordinates


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _price_per_kg(db: Session, listing: ProduceListing) -> float | None:
    if listing.unit_price is None:
        return None
    factor, _ = unit_service.kg_per_unit(db, listing.unit or "kg", listing.crop_id, listing.crop_name)
    if not factor:
        return None
    return round(float(listing.unit_price) / factor, 2)


def _available_units(db: Session, listing: ProduceListing, available_kg: float) -> float | None:
    if not listing.quantity or not listing.quantity_kg:
        return None
    factor, _ = unit_service.kg_per_unit(db, listing.unit or "kg", listing.crop_id, listing.crop_name)
    if not factor:
        return None
    return round(available_kg / factor, 3)


def listing_summary(db: Session, listing: ProduceListing) -> dict[str, Any]:
    available = max(float(listing.quantity_kg or 0) - float(listing.quantity_reserved or 0), 0.0)
    expires = _aware(listing.expires_at)
    return {
        "id": listing.id,
        "reference": listing.reference,
        "farmer_id": listing.farmer_id,
        "crop_id": listing.crop_id,
        "crop_name": listing.crop_name,
        "crop_variety": listing.crop_variety,
        "quantity": float(listing.quantity or 0),
        "unit": listing.unit,
        "quantity_kg": float(listing.quantity_kg or 0),
        "quantity_reserved": float(listing.quantity_reserved or 0),
        "available_kg": round(available, 3),
        "available_units": _available_units(db, listing, available),
        "unit_price": float(listing.unit_price) if listing.unit_price is not None else None,
        "price_per_kg": _price_per_kg(db, listing),
        "currency": listing.currency or CURRENCY,
        "quality_grade": listing.quality_grade,
        "status": listing.status,
        "state": listing.state,
        "lga": listing.lga,
        "latitude": listing.latitude,
        "longitude": listing.longitude,
        "harvest_date": listing.harvest_date.isoformat() if listing.harvest_date else None,
        "available_from": listing.available_from.isoformat() if listing.available_from else None,
        "available_until": listing.available_until.isoformat() if listing.available_until else None,
        "expires_at": expires.isoformat() if expires else None,
        "primary_photo_url": listing.primary_photo_url,
        "is_demo": bool(listing.is_demo),
    }


def demand_summary(demand: DemandRequest) -> dict[str, Any]:
    unmet = max(float(demand.quantity_kg or 0) - float(demand.quantity_fulfilled_kg or 0), 0.0)
    return {
        "id": demand.id,
        "reference": demand.reference,
        "buyer_id": demand.buyer_id,
        "crop_id": demand.crop_id,
        "crop_name": demand.crop_name,
        "quantity": float(demand.quantity or 0),
        "unit": demand.unit,
        "quantity_kg": float(demand.quantity_kg or 0),
        "quantity_fulfilled_kg": float(demand.quantity_fulfilled_kg or 0),
        "unmet_kg": round(unmet, 3),
        "quality_grade_min": demand.quality_grade_min,
        "max_unit_price": float(demand.max_unit_price) if demand.max_unit_price is not None else None,
        "status": demand.status,
        "state": demand.state,
        "lga": demand.lga,
        "required_by": demand.required_by.isoformat() if demand.required_by else None,
        "is_recurring": bool(demand.is_recurring),
        "latitude": demand.latitude,
        "longitude": demand.longitude,
        "is_demo": bool(demand.is_demo),
    }


def get_listing(db: Session, listing_id: str) -> ProduceListing:
    listing = db.get(ProduceListing, listing_id)
    if listing is None:
        listing = db.execute(
            select(ProduceListing).where(ProduceListing.reference == listing_id)
        ).scalar_one_or_none()
    if listing is None:
        raise NotFoundError("Listing not found", code="listing_not_found", details={"listing_id": listing_id})
    return listing


def get_demand(db: Session, demand_id: str) -> DemandRequest:
    demand = db.get(DemandRequest, demand_id)
    if demand is None:
        demand = db.execute(
            select(DemandRequest).where(DemandRequest.reference == demand_id)
        ).scalar_one_or_none()
    if demand is None:
        raise NotFoundError("Demand not found", code="demand_not_found", details={"demand_id": demand_id})
    return demand


# --------------------------------------------------------------------------- #
# tools
# --------------------------------------------------------------------------- #
def open_listings(
    db: Session,
    *,
    crop_id: str | None = None,
    crop_name: str | None = None,
    state: str | None = None,
    exclude_listing_id: str | None = None,
    limit: int = 25,
) -> dict[str, Any]:
    stmt = select(ProduceListing).where(
        ProduceListing.status.in_(LISTING_SELLABLE),
        ProduceListing.quantity_kg > ProduceListing.quantity_reserved,
    )
    if crop_id:
        stmt = stmt.where(ProduceListing.crop_id == crop_id)
    if crop_name:
        stmt = stmt.where(ProduceListing.crop_name.ilike(crop_name))
    if state:
        stmt = stmt.where(ProduceListing.state == state)
    if exclude_listing_id:
        stmt = stmt.where(ProduceListing.id != exclude_listing_id)
    rows = db.execute(stmt.limit(max(1, min(limit, 100)))).scalars().all()
    items = [listing_summary(db, row) for row in rows]
    return {
        "count": len(items),
        "open_listings": items,
        "total_available_kg": round(sum(item["available_kg"] for item in items), 3),
        "basis": "produce_listings with status active/partially_reserved and unreserved stock",
    }


def open_demands(
    db: Session,
    *,
    crop_id: str | None = None,
    crop_name: str | None = None,
    state: str | None = None,
    exclude_demand_id: str | None = None,
    limit: int = 25,
) -> dict[str, Any]:
    stmt = select(DemandRequest).where(
        DemandRequest.status.not_in([DEMAND_FULFILLED, DEMAND_CANCELLED])
    )
    if crop_id:
        stmt = stmt.where(DemandRequest.crop_id == crop_id)
    if crop_name:
        stmt = stmt.where(DemandRequest.crop_name.ilike(crop_name))
    if state:
        stmt = stmt.where(DemandRequest.state == state)
    if exclude_demand_id:
        stmt = stmt.where(DemandRequest.id != exclude_demand_id)
    rows = db.execute(stmt.limit(max(1, min(limit, 100)))).scalars().all()
    items = [demand_summary(row) for row in rows]
    return {
        "count": len(items),
        "open_demands": items,
        "total_unmet_kg": round(sum(item["unmet_kg"] for item in items), 3),
        "recurring_count": sum(1 for item in items if item["is_recurring"]),
        "basis": "demand_requests not fulfilled or cancelled, with unmet quantity",
    }


def market_series(
    db: Session,
    *,
    crop_id: str | None = None,
    crop_name: str | None = None,
    state: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    series = market_service.verified_series(
        db, crop_id=crop_id, crop_name=crop_name, state=state, limit=max(1, min(limit, 200)),
    )
    points = series["points"][:limit]
    return {
        "available": series["available"],
        "verification": series["verification"],
        "source_scope": series["source_scope"],
        "stats": series["stats"],
        "points": points,
        "disclosure": series.get("disclosure"),
        "basis": "market_price_observations (verified rows preferred, unverified fallback labelled)",
    }


def market_recommendation(
    db: Session,
    *,
    crop_id: str | None = None,
    crop_name: str | None = None,
    state: str | None = None,
    grade: str | None = None,
    quantity_kg: float | None = None,
    unit: str = "kg",
) -> dict[str, Any]:
    return market_service.recommend_price(
        db, crop_id=crop_id, crop_name=crop_name, state=state, grade=grade,
        quantity_kg=quantity_kg, out_unit=unit,
    )


def market_comparison(
    db: Session,
    *,
    crop_id: str | None = None,
    crop_name: str | None = None,
    state: str | None = None,
) -> dict[str, Any]:
    return market_service.compare_markets(db, crop_id=crop_id, crop_name=crop_name, state=state)


def market_trend(
    db: Session,
    *,
    crop_id: str | None = None,
    crop_name: str | None = None,
    state: str | None = None,
    days: int = 30,
) -> dict[str, Any]:
    return market_service.price_trend(db, crop_id=crop_id, crop_name=crop_name, state=state, days=days)


def _serialise_ranked(db: Session, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        listing = row["listing"]
        demand = row["demand"]
        out.append({
            "listing_id": listing.id,
            "listing_reference": listing.reference,
            "demand_id": demand.id,
            "demand_reference": demand.reference,
            "buyer_id": demand.buyer_id,
            "farmer_id": listing.farmer_id,
            "score": row["score"],
            "feasible": row["feasible"],
            "distance_km": row["distance_km"],
            "components": row["components"],
            "weights": row["weights"],
            "blockers": row["blockers"],
            "explanation": row["explanation"],
            "listing": listing_summary(db, listing),
            "demand": demand_summary(demand),
        })
    return out


def rank_listing_matches(db: Session, *, listing_id: str, limit: int = 10) -> dict[str, Any]:
    listing = get_listing(db, listing_id)
    rows = matching_service.rank_matches(db, listing=listing, limit=max(1, min(limit, 25)))
    matches = _serialise_ranked(db, rows)
    return {
        "anchor": {"type": "listing", "id": listing.id, "reference": listing.reference},
        "count": len(matches),
        "feasible_count": sum(1 for m in matches if m["feasible"]),
        "matches": matches,
        "insufficient": len(matches) < 2,
        "basis": "app.services.matching.rank_matches (explainable weighted score)",
    }


def rank_demand_matches(db: Session, *, demand_id: str, limit: int = 10) -> dict[str, Any]:
    demand = get_demand(db, demand_id)
    rows = matching_service.rank_matches(db, demand=demand, limit=max(1, min(limit, 25)))
    matches = _serialise_ranked(db, rows)
    return {
        "anchor": {"type": "demand", "id": demand.id, "reference": demand.reference},
        "count": len(matches),
        "feasible_count": sum(1 for m in matches if m["feasible"]),
        "matches": matches,
        "insufficient": len(matches) < 2,
        "basis": "app.services.matching.rank_matches (explainable weighted score)",
    }


def persist_match(
    db: Session,
    *,
    listing_id: str,
    demand_id: str,
    agent_task_id: str | None = None,
) -> dict[str, Any]:
    from app.models import Match

    listing = get_listing(db, listing_id)
    demand = get_demand(db, demand_id)
    scored = matching_service.score_pair(db, listing, demand)
    existing = db.execute(
        select(Match).where(Match.listing_id == listing.id, Match.demand_id == demand.id)
    ).scalar_one_or_none()
    match = matching_service.upsert_match(
        db, listing=listing, demand=demand, scored=scored,
        created_by="agent", agent_task_id=agent_task_id,
    )
    return {
        "match_id": match.id,
        "created": existing is None,
        "listing_id": listing.id,
        "demand_id": demand.id,
        "score": match.score,
        "status": match.status,
        "distance_km": match.distance_km,
        "basis": "match row upserted with the full score breakdown",
    }


def transport_estimate(
    db: Session,
    *,
    listing_id: str | None = None,
    demand_id: str | None = None,
    weight_kg: float | None = None,
    refrigerated: bool = True,
) -> dict[str, Any]:
    listing = get_listing(db, listing_id) if listing_id else None
    demand = get_demand(db, demand_id) if demand_id else None
    weight = float(weight_kg or 0.0)
    if weight <= 0 and listing is not None:
        weight = max(float(listing.quantity_kg or 0) - float(listing.quantity_reserved or 0), 0.0)
    if weight <= 0:
        weight = 1000.0

    origin = resolve_coordinates(listing.state, listing.lga) if listing else None
    pickup = (listing.latitude, listing.longitude) if listing and listing.latitude is not None else origin
    dropoff = (demand.latitude, demand.longitude) if demand and demand.latitude is not None else (
        resolve_coordinates(demand.state, demand.lga) if demand else None
    )
    distance = None
    if pickup and dropoff:
        distance = road_distance_km(pickup[0], pickup[1], dropoff[0], dropoff[1])

    delegated = _call_optional(
        "app.services.logistics", "estimate_transport",
        db=db, listing_id=listing.id if listing else None,
        demand_id=demand.id if demand else None,
        pickup_latitude=pickup[0] if pickup else None,
        pickup_longitude=pickup[1] if pickup else None,
        dropoff_latitude=dropoff[0] if dropoff else None,
        dropoff_longitude=dropoff[1] if dropoff else None,
        pickup_state=listing.state if listing else None,
        dropoff_state=demand.state if demand else None,
        weight_kg=weight, refrigerated=refrigerated,
    )
    if isinstance(delegated, dict) and delegated.get("cost") is not None:
        return {
            "source": "app.services.logistics.estimate_transport",
            "distance_km": delegated.get("distance_km", distance),
            "weight_kg": weight,
            "refrigerated": refrigerated,
            "cost": float(delegated["cost"]),
            "cost_breakdown": delegated.get("cost_breakdown") or delegated.get("breakdown") or {},
            "provenance": delegated.get("provenance") or "logistics service rule",
            "is_estimate": True,
            "note": "Cost estimate only; no transporter availability is implied.",
        }

    distance = distance or 0.0
    tonnes = max(weight / 1000.0, 0.1)
    base_fee = float(settings.logistics_base_fee)
    distance_cost = round(float(settings.logistics_cost_per_km_per_tonne) * distance * tonnes, 2)
    refrigeration = round(distance_cost * 0.15, 2) if refrigerated else 0.0
    total = round(base_fee + distance_cost + refrigeration, 2)
    return {
        "source": "app.ai.toolkit.transport_estimate (documented fallback rule)",
        "distance_km": round(distance, 2),
        "distance_basis": "road distance estimate (haversine x 1.28 road factor)"
        if distance else "distance unavailable; cost uses the base fee only",
        "weight_kg": round(weight, 3),
        "weight_tonnes": round(tonnes, 3),
        "refrigerated": refrigerated,
        "cost": total,
        "cost_breakdown": {
            "base_fee_ngn": base_fee,
            "distance_cost_ngn": distance_cost,
            "refrigeration_surcharge_ngn": refrigeration,
            "rate_per_km_per_tonne_ngn": float(settings.logistics_cost_per_km_per_tonne),
            "refrigeration_surcharge_rate": 0.15,
        },
        "currency": CURRENCY,
        "provenance": "platform logistics cost rule (app.core.config.logistics_base_fee / logistics_cost_per_km_per_tonne)",
        "is_estimate": True,
        "note": "Cost estimate only; no transporter availability is implied.",
    }


def available_vehicles(
    db: Session,
    *,
    origin_state: str | None = None,
    destination_state: str | None = None,
    weight_kg: float | None = None,
    required_on: datetime | None = None,
) -> dict[str, Any]:
    required_on = _aware(required_on) or utcnow()
    delegated = _call_optional(
        "app.services.logistics", "find_available_vehicles",
        db=db, required_on=required_on, origin_state=origin_state,
        destination_state=destination_state, weight_kg=weight_kg,
    )
    if isinstance(delegated, (list, tuple)):
        items = [item if isinstance(item, dict) else {"vehicle": str(item)} for item in delegated]
        return {
            "confirmed": bool(items),
            "count": len(items),
            "vehicles": items,
            "source": "app.services.logistics.find_available_vehicles",
            "basis": "confirmed availability from the logistics module",
        }
    if isinstance(delegated, dict) and "vehicles" in delegated:
        items = delegated.get("vehicles") or []
        return {
            "confirmed": bool(items),
            "count": len(items),
            "vehicles": items,
            "source": "app.services.logistics.find_available_vehicles",
            "basis": "confirmed availability from the logistics module",
        }

    stmt = (
        select(VehicleAvailability, Vehicle)
        .join(Vehicle, Vehicle.id == VehicleAvailability.vehicle_id)
        .where(
            VehicleAvailability.status == "available",
            Vehicle.is_active.is_(True),
            or_(VehicleAvailability.available_from <= required_on, VehicleAvailability.available_from.is_(None)),
            or_(VehicleAvailability.available_to.is_(None), VehicleAvailability.available_to >= required_on),
        )
    )
    if origin_state:
        stmt = stmt.where(VehicleAvailability.origin_state == origin_state)
    if weight_kg:
        stmt = stmt.where(Vehicle.capacity_kg >= float(weight_kg))
    rows = db.execute(stmt.limit(20)).all()
    items = [
        {
            "availability_id": availability.id,
            "vehicle_id": vehicle.id,
            "plate_number": vehicle.plate_number,
            "vehicle_type": vehicle.vehicle_type,
            "capacity_kg": float(vehicle.capacity_kg),
            "refrigerated": bool(vehicle.refrigerated),
            "origin_state": availability.origin_state,
            "destination_states": availability.destination_states or [],
            "available_from": _aware(availability.available_from).isoformat() if availability.available_from else None,
            "available_to": _aware(availability.available_to).isoformat() if availability.available_to else None,
            "rate_per_km": float(availability.rate_per_km) if availability.rate_per_km is not None else None,
            "rate_per_trip": float(availability.rate_per_trip) if availability.rate_per_trip is not None else None,
        }
        for availability, vehicle in rows
    ]
    return {
        "confirmed": bool(items),
        "count": len(items),
        "vehicles": items,
        "source": "app.ai.toolkit.available_vehicles (VehicleAvailability query)",
        "basis": "only rows declared by transporters count as confirmed availability",
        "disclosure": None if items else (
            "No vehicle availability row confirms a transporter for this route/weight/time; "
            "do not claim a transporter is available."
        ),
    }


def offer_range(
    db: Session,
    *,
    crop_id: str | None = None,
    crop_name: str | None = None,
    state: str | None = None,
    grade: str | None = None,
    quantity_kg: float | None = None,
    unit: str = "kg",
) -> dict[str, Any]:
    recommendation = market_service.recommend_price(
        db, crop_id=crop_id, crop_name=crop_name, state=state, grade=grade,
        quantity_kg=quantity_kg, out_unit=unit,
    )
    verified_only: dict[str, Any] | None = None
    if crop_id or crop_name:
        series = market_service.verified_series(
            db, crop_id=crop_id, crop_name=crop_name, state=state, include_unverified=False,
        )
        verified_only = {
            "available": series["available"],
            "verification": series["verification"],
            "stats": series["stats"] if series["available"] else None,
        }
    return {
        "recommendation": recommendation,
        "verified_only": verified_only,
        "verified_only_available": bool(verified_only and verified_only["available"]),
        "basis": "observed median/p25/p75 per kg with documented grade + volume rules",
        "non_binding": True,
    }


def listing_evidence(db: Session, *, listing_id: str) -> dict[str, Any]:
    """Evidence a risk/quality agent needs about one listing."""
    listing = get_listing(db, listing_id)
    duplicates = db.execute(
        select(ProduceListing).where(
            ProduceListing.crop_name == listing.crop_name,
            ProduceListing.quantity_kg == listing.quantity_kg,
            ProduceListing.unit_price == listing.unit_price,
            ProduceListing.id != listing.id,
            ProduceListing.status.in_(LISTING_SELLABLE),
        )
    ).scalars().all()
    return {
        "listing": listing_summary(db, listing),
        "duplicate_candidates": [
            {
                "id": row.id,
                "reference": row.reference,
                "farmer_id": row.farmer_id,
                "state": row.state,
                "created_at": _aware(row.created_at).isoformat() if row.created_at else None,
            }
            for row in duplicates
        ],
        "image_available": bool(listing.primary_photo_url or listing.photos),
        "basis": "identical crop_name + quantity_kg + unit_price among live listings",
    }


def risk_scan(
    db: Session,
    *,
    listing_id: str | None = None,
    limit: int = 200,
    agent_execution_id: str | None = None,
) -> dict[str, Any]:
    from app.services import risk as risk_service

    if listing_id:
        listing = get_listing(db, listing_id)
        return risk_service.scan(
            db, entity_type="produce_listing", entity_id=listing.id, limit=max(10, min(limit, 400)),
            agent_execution_id=agent_execution_id,
        )
    return risk_service.scan(db, limit=max(10, min(limit, 400)), agent_execution_id=agent_execution_id)


def storage_and_buyers(db: Session, *, listing_id: str) -> dict[str, Any]:
    from app.services import foodloss as foodloss_service

    listing = get_listing(db, listing_id)
    profile = foodloss_service.perishability_profile(db, listing)
    return {
        "perishability": profile,
        "storage": foodloss_service.storage_recommendations(db, listing, profile),
        "urgent_buyers": foodloss_service.nearby_buyers(db, listing),
        "alternative_markets": foodloss_service.alternative_markets(db, listing),
        "basis": "crop perishability profile + StorageProvider capacity + open demands within radius",
    }


def quality_image_stats(db: Session, *, listing_id: str) -> dict[str, Any]:
    from app.services import quality as quality_service

    listing = get_listing(db, listing_id)
    url = listing.primary_photo_url
    if not url and listing.photos:
        first = listing.photos[0]
        url = first.get("url") if isinstance(first, dict) else str(first)
    if not url:
        return {"available": False, "reason": "listing has no photo", "listing_id": listing.id}
    try:
        data, resolved = quality_service.load_image_bytes(image_url=url)
        stats = quality_service.image_statistics(data)
        return {"available": True, "image_url": resolved, "statistics": stats,
                "basis": "Pillow image statistics (deterministic heuristic)"}
    except Exception as exc:  # image may not exist on disk in a seeded demo
        return {"available": False, "reason": str(exc), "image_url": url, "listing_id": listing.id}


# --------------------------------------------------------------------------- #
# optional imports (other owners' modules may not exist yet)
# --------------------------------------------------------------------------- #
def _call_optional(module_path: str, function_name: str, **kwargs: Any) -> Any:
    try:
        module = __import__(module_path, fromlist=[function_name])
        function = getattr(module, function_name)
    except Exception:
        return None
    try:
        signature = inspect.signature(function)
        accepts_kwargs = any(p.kind == p.VAR_KEYWORD for p in signature.parameters.values())
        accepted = kwargs if accepts_kwargs else {
            key: value for key, value in kwargs.items() if key in signature.parameters
        }
        return function(**accepted)
    except Exception:
        return None


TOOL_REGISTRY: dict[str, dict[str, Any]] = {
    "open_listings": {"func": open_listings, "description": "Open listings with unreserved stock"},
    "open_demands": {"func": open_demands, "description": "Open demands with unmet quantity"},
    "market_series": {"func": market_series, "description": "Verified price observations + stats"},
    "market_recommendation": {"func": market_recommendation, "description": "Grade/quantity aware price recommendation"},
    "market_comparison": {"func": market_comparison, "description": "Market comparison with spread"},
    "market_trend": {"func": market_trend, "description": "Time-bucketed trend with slope and r-squared"},
    "rank_listing_matches": {"func": rank_listing_matches, "description": "Ranked buyer matches for a listing"},
    "rank_demand_matches": {"func": rank_demand_matches, "description": "Ranked supplier matches for a demand"},
    "persist_match": {"func": persist_match, "description": "Score and upsert a match row"},
    "transport_estimate": {"func": transport_estimate, "description": "Transport cost estimate (no availability claim)"},
    "available_vehicles": {"func": available_vehicles, "description": "Confirmed vehicle availability rows"},
    "offer_range": {"func": offer_range, "description": "Fair offer range from verified observations"},
    "listing_evidence": {"func": listing_evidence, "description": "Duplicate/pricing evidence for a listing"},
    "risk_scan": {"func": risk_scan, "description": "Risk signal scan with deduplicated alerts"},
    "storage_and_buyers": {"func": storage_and_buyers, "description": "Storage, urgent buyers and alternative markets"},
    "quality_image_stats": {"func": quality_image_stats, "description": "Deterministic image statistics"},
}


def tool_catalog() -> list[dict[str, str]]:
    return [{"name": name, "description": spec["description"]} for name, spec in TOOL_REGISTRY.items()]


# --------------------------------------------------------------------------- #
# recording
# --------------------------------------------------------------------------- #
def _digest(value: Any, *, depth: int = 0) -> Any:
    """Bound a tool result so the trace stays small but faithful."""
    if depth > 4:
        return "…"
    if isinstance(value, dict):
        return {str(key): _digest(item, depth=depth + 1) for key, item in list(value.items())[:40]}
    if isinstance(value, (list, tuple)):
        items = [_digest(item, depth=depth + 1) for item in list(value)[:10]]
        if len(value) > 10:
            items.append(f"… {len(value) - 10} more")
        return items
    if isinstance(value, str) and len(value) > 800:
        return value[:800] + "…"
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)


class Toolbox:
    """Executes registered tools and records every call."""

    def __init__(self, db: Session, *, agent: str) -> None:
        self.db = db
        self.agent = agent
        self.calls: list[dict[str, Any]] = []

    def call(self, name: str, arguments: dict[str, Any], func: Callable[..., Any] | None = None) -> Any:
        spec = TOOL_REGISTRY.get(name)
        function = func or (spec or {}).get("func")
        if function is None:
            raise KeyError(f"unknown tool '{name}'")
        started = time.perf_counter()
        try:
            result = function(self.db, **arguments) if func is None else func()
        except Exception as exc:
            self.calls.append({
                "tool_name": name,
                "arguments": _digest(arguments),
                "result": {"error": str(exc)},
                "status": "failed",
                "duration_ms": int((time.perf_counter() - started) * 1000),
                "error": str(exc),
            })
            raise
        self.calls.append({
            "tool_name": name,
            "arguments": _digest(arguments),
            "result": _digest(result),
            "status": "success",
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "error": None,
        })
        return result

    def total_duration_ms(self) -> int:
        return sum(call.get("duration_ms") or 0 for call in self.calls)
