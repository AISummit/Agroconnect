"""Real, database-backed tools used by the agents.

Each function is a thin, read-mostly query layer over the shared models and
services (``app.services.matching``, ``app.services.logistics``,
``app.services.market``, ``app.services.units``, ``app.services.risk``). Agents
call them through :class:`app.ai.orchestration.observability.ExecutionTracker` so
every call is persisted as a ``ToolInvocation`` with arguments and a bounded
result summary.

Rules baked in here (and asserted by the tests):

* A price can only come from a ``MarketPriceObservation`` row (source,
  observed_at, confidence, is_demo, stale are always returned) or from the
  listing's own asking price, labelled as such.
* Transport cost uses ``logistics.estimate_transport`` (documented formula) and
  never claims availability; availability is a separate query against confirmed
  ``VehicleAvailability`` windows.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.constants import DEMAND_OPEN, LISTING_SELLABLE, QUALITY_GRADES
from app.models import (
    BuyerProfile,
    Crop,
    DemandRequest,
    FarmerProfile,
    Match,
    ProduceListing,
    Reservation,
    User,
    VehicleAvailability,
    utcnow,
)
from app.services import logistics as logistics_service
from app.services import market as market_service
from app.services import matching as matching_service
from app.services import risk as risk_service
from app.services import units as unit_service
from app.services.geo import resolve_coordinates

_GRADE_RANK = {grade: index for index, grade in enumerate(QUALITY_GRADES)}


# --------------------------------------------------------------------------- #
# Lookups
# --------------------------------------------------------------------------- #
def find_crop(db: Session, name: str | None) -> Crop | None:
    if not name:
        return None
    return db.execute(select(Crop).where(func.lower(Crop.name) == name.strip().lower())).scalar_one_or_none()


def known_crops(db: Session) -> list[str]:
    return [row for row in db.execute(select(Crop.name).order_by(Crop.name)).scalars().all()]


def farmer_listings(db: Session, farmer_id: str, *, crop_name: str | None = None) -> list[ProduceListing]:
    stmt = select(ProduceListing).where(
        ProduceListing.farmer_id == farmer_id,
        ProduceListing.status.in_(LISTING_SELLABLE),
    )
    if crop_name:
        stmt = stmt.where(func.lower(ProduceListing.crop_name) == crop_name.strip().lower())
    return list(db.execute(stmt.order_by(ProduceListing.expires_at.asc())).scalars().all())


def hours_to_expiry(listing: ProduceListing) -> float | None:
    if listing.expires_at is None:
        return None
    expires = listing.expires_at
    if expires.tzinfo is None:
        from datetime import timezone

        expires = expires.replace(tzinfo=timezone.utc)
    return round(max((expires - utcnow()).total_seconds() / 3600.0, 0.0), 2)


def supply_snapshot(db: Session, *, user_id: str, crop_name: str | None) -> dict[str, Any]:
    """Own stock that is genuinely unreserved, with the numbers behind it."""
    listings = farmer_listings(db, user_id, crop_name=crop_name)
    rows: list[dict[str, Any]] = []
    for listing in listings:
        available = round(float(listing.quantity or 0) - float(listing.quantity_reserved or 0), 3)
        if available <= 0:
            continue
        rows.append(
            {
                "listing_id": listing.id,
                "reference": listing.reference,
                "farmer_id": listing.farmer_id,
                "crop_id": listing.crop_id,
                "crop_name": listing.crop_name,
                "quantity": float(listing.quantity or 0),
                "quantity_reserved": float(listing.quantity_reserved or 0),
                "available_quantity": available,
                "unit": listing.unit,
                "quantity_kg": float(listing.quantity_kg or 0),
                "unit_price": float(listing.unit_price) if listing.unit_price is not None else None,
                "currency": listing.currency,
                "quality_grade": listing.quality_grade,
                "status": listing.status,
                "state": listing.state,
                "lga": listing.lga,
                "latitude": listing.latitude,
                "longitude": listing.longitude,
                "expires_at": listing.expires_at.isoformat() if listing.expires_at else None,
                "hours_to_expiry": hours_to_expiry(listing),
                "is_demo": bool(listing.is_demo),
                "photos": len(listing.photos or []),
            }
        )
    total_available = round(sum(row["available_quantity"] for row in rows), 3)
    total_kg = round(
        sum(
            float(row["available_quantity"])
            * unit_service.default_kg_per_unit(row["unit"], row["crop_name"])[0]
            for row in rows
        ),
        3,
    )
    return {
        "listing_count": len(rows),
        "listings": rows,
        "available_units": total_available,
        "available_kg": total_kg,
        "unit": rows[0]["unit"] if rows else (crop_name or "kg"),
        "hours_to_expiry": rows[0]["hours_to_expiry"] if rows else None,
        "crop_name": rows[0]["crop_name"] if rows else crop_name,
    }


def open_demands(db: Session, *, crop_id: str | None, state: str | None = None,
                 limit: int = 20) -> list[dict[str, Any]]:
    if not crop_id:
        return []
    stmt = select(DemandRequest).where(
        DemandRequest.crop_id == crop_id,
        DemandRequest.status == DEMAND_OPEN,
    )
    if state:
        stmt = stmt.where(DemandRequest.state == state)
    demands = list(
        db.execute(stmt.order_by(DemandRequest.required_by.asc()).limit(limit)).scalars().all()
    )
    rows: list[dict[str, Any]] = []
    for demand in demands:
        buyer = db.get(User, demand.buyer_id)
        profile = db.execute(
            select(BuyerProfile).where(BuyerProfile.user_id == demand.buyer_id)
        ).scalar_one_or_none()
        rows.append(
            {
                "demand_id": demand.id,
                "reference": demand.reference,
                "buyer_id": demand.buyer_id,
                "buyer_name": buyer.full_name if buyer else None,
                "business_name": profile.business_name if profile else None,
                "quantity": float(demand.quantity or 0),
                "unit": demand.unit,
                "quantity_kg": float(demand.quantity_kg or 0),
                "max_unit_price": float(demand.max_unit_price) if demand.max_unit_price is not None else None,
                "quality_grade_min": demand.quality_grade_min,
                "state": demand.state,
                "lga": demand.lga,
                "latitude": demand.latitude,
                "longitude": demand.longitude,
                "delivery_address": demand.delivery_address,
                "required_by": demand.required_by.isoformat() if demand.required_by else None,
                "status": demand.status,
                "is_demo": bool(demand.is_demo),
            }
        )
    return rows


# --------------------------------------------------------------------------- #
# Market
# --------------------------------------------------------------------------- #
def verified_market_series(db: Session, *, crop_id: str | None, crop_name: str | None,
                           state: str | None, max_age_hours: int | None = None) -> dict[str, Any]:
    """Verified observations only, with full provenance per row."""
    points = market_service.loads(
        db,
        crop_id=crop_id,
        crop_name=crop_name,
        state=state,
        max_age_hours=max_age_hours,
        verified_only=True,
        limit=60,
    )
    stats = market_service.price_stats(points)
    if not points:
        return {
            "available": False,
            "verification": "no_verified_observation",
            "points": [],
            "stats": stats,
            "disclosure": (
                "No verified MarketPriceObservation exists for this crop/state; "
                "the agents assert no price."
            ),
        }
    return {
        "available": True,
        "verification": "verified_observation",
        "points": points,
        "stats": stats,
        "disclosure": (
            "Every price below is a stored MarketPriceObservation with source, observed_at, "
            "confidence and is_demo flags; stale rows are labelled."
        ),
    }


# --------------------------------------------------------------------------- #
# Matching
# --------------------------------------------------------------------------- #
def rank_and_persist_matches(
    db: Session,
    *,
    listing: ProduceListing,
    demand_ids: list[str] | None = None,
    task_id: str | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    demands = [db.get(DemandRequest, demand_id) for demand_id in (demand_ids or [])]
    demands = [demand for demand in demands if demand is not None]
    if not demands:
        demands = matching_service.candidate_demands(db, listing)
    scored_rows: list[dict[str, Any]] = []
    for demand in demands:
        scored = matching_service.score_pair(db, listing, demand)
        match = matching_service.upsert_match(
            db, listing=listing, demand=demand, scored=scored, created_by="agent", agent_task_id=task_id
        )
        buyer = db.get(User, demand.buyer_id)
        scored_rows.append(
            {
                "match_id": match.id,
                "listing_id": listing.id,
                "listing_reference": listing.reference,
                "demand_id": demand.id,
                "demand_reference": demand.reference,
                "buyer_id": demand.buyer_id,
                "buyer_name": buyer.full_name if buyer else None,
                "score": scored["score"],
                "feasible": scored["feasible"],
                "blockers": scored["blockers"],
                "distance_km": scored["distance_km"],
                "components": scored["components"],
                "weights": scored["weights"],
                "explanation": scored["explanation"],
                "requested_quantity": float(demand.quantity or 0),
                "unit": demand.unit,
                "max_unit_price": float(demand.max_unit_price) if demand.max_unit_price is not None else None,
                "status": match.status,
            }
        )
    scored_rows.sort(key=lambda row: (row["feasible"], row["score"]), reverse=True)
    return scored_rows[:limit]


# --------------------------------------------------------------------------- #
# Logistics
# --------------------------------------------------------------------------- #
def _coords(*, latitude: float | None, longitude: float | None, state: str | None,
            lga: str | None) -> tuple[float, float, str] | None:
    if latitude is not None and longitude is not None:
        return float(latitude), float(longitude), "row_coordinates"
    resolved = resolve_coordinates(state, lga)
    if resolved is not None:
        return resolved[0], resolved[1], f"state_centroid:{state}"
    return None


def transport_estimate(db: Session, *, listing: ProduceListing, demand: DemandRequest | None,
                       weight_kg: float, refrigerated: bool = False) -> dict[str, Any]:
    pickup = _coords(latitude=listing.latitude, longitude=listing.longitude,
                     state=listing.state, lga=listing.lga)
    dropoff = None
    if demand is not None:
        dropoff = _coords(latitude=demand.latitude, longitude=demand.longitude,
                          state=demand.state, lga=demand.lga)
    if dropoff is None:
        profile = None
        if demand is not None:
            profile = db.execute(
                select(BuyerProfile).where(BuyerProfile.user_id == demand.buyer_id)
            ).scalar_one_or_none()
        if profile is not None:
            dropoff = _coords(latitude=profile.latitude, longitude=profile.longitude,
                              state=profile.state, lga=profile.lga)
    if pickup is None or dropoff is None:
        return {
            "estimate_available": False,
            "reason": "pickup/dropoff coordinates could not be resolved",
            "weight_kg": weight_kg,
            "availability_claim": False,
        }
    estimate = logistics_service.estimate_transport(
        db, pickup=pickup, dropoff=dropoff, weight_kg=weight_kg, refrigerated=refrigerated
    )
    estimate["estimate_available"] = True
    estimate["pickup_label"] = pickup[2]
    estimate["dropoff_label"] = dropoff[2]
    return estimate


def confirmed_availability(
    db: Session,
    *,
    origin_state: str | None,
    destination_state: str | None,
    weight_kg: float,
    required_on=None,
    refrigerated: bool | None = None,
) -> dict[str, Any]:
    required_on = required_on or (utcnow() + timedelta(hours=24))
    vehicles = logistics_service.available_vehicles(
        db,
        required_on=required_on,
        origin_state=origin_state,
        destination_state=destination_state,
        weight_kg=weight_kg,
        refrigerated=refrigerated,
    )
    total_windows = int(
        db.execute(select(func.count()).select_from(VehicleAvailability)).scalar() or 0
    )
    return {
        "confirmed_availability": bool(vehicles),
        "vehicles": vehicles,
        "vehicle_count": len(vehicles),
        "vehicle_availability_rows": total_windows,
        "required_on": required_on.isoformat(),
        "basis": (
            "vehicle_availability row with status=available covering required_on, capacity >= weight "
            "and no committed delivery"
        ),
        "claim": (
            f"{len(vehicles)} confirmed vehicle window(s) cover the requested date"
            if vehicles
            else "no confirmed VehicleAvailability window covers this request; availability is NOT claimed"
        ),
        "availability_claim": bool(vehicles),
    }


# --------------------------------------------------------------------------- #
# Quality (metadata heuristic - no vision provider in the demo environment)
# --------------------------------------------------------------------------- #
def quality_heuristic(db: Session, *, listing: ProduceListing) -> dict[str, Any]:
    crop = db.get(Crop, listing.crop_id) if listing.crop_id else None
    shelf_days = float(crop.default_shelf_life_days) if crop and crop.default_shelf_life_days else None
    perishability_hours = int(crop.perishability_hours) if crop and crop.perishability_hours else None
    hours_left = hours_to_expiry(listing)
    photos = len(listing.photos or [])
    grade = listing.quality_grade
    score = 0.55
    indicators: dict[str, Any] = {
        "declared_grade": grade,
        "photo_count": photos,
        "hours_to_expiry": hours_left,
        "perishability_hours": perishability_hours,
    }
    if grade and grade.upper() in _GRADE_RANK:
        score = 0.9 - 0.12 * _GRADE_RANK[grade.upper()]
        indicators["grade_rank"] = _GRADE_RANK[grade.upper()]
    if photos:
        score = min(0.95, score + 0.05)
        indicators["photo_evidence"] = True
    else:
        indicators["photo_evidence"] = False
        indicators["note"] = "no listing photo available; grade relies on the declared value only"
    if hours_left is not None and perishability_hours:
        ratio = min(float(hours_left) / float(perishability_hours), 1.5)
        indicators["remaining_perishability_ratio"] = round(ratio, 3)
        score = max(0.2, score - max(0.0, 0.35 - ratio * 0.35))
    suggestion = "A"
    if score < 0.45:
        suggestion = "D"
    elif score < 0.6:
        suggestion = "C"
    elif score < 0.78:
        suggestion = "B"
    shelf_estimate = None
    if hours_left is not None:
        shelf_estimate = round(max(min(hours_left / 24.0, shelf_days or hours_left / 24.0), 0.0), 1)
    return {
        "grade_suggestion": suggestion,
        "declared_grade": grade,
        "confidence": round(score, 2),
        "shelf_life_estimate_days": shelf_estimate,
        "damage_detected": False,
        "damage_notes": None,
        "visible_indicators": indicators,
        "method": "metadata_heuristic",
        "provider": "heuristic",
        "vision_provider_configured": False,
        "label": (
            "Labelled heuristic: derived from listing metadata (declared grade, photos, expiry "
            "and crop perishability). No vision/ML provider was called."
        ),
    }


# --------------------------------------------------------------------------- #
# Negotiation
# --------------------------------------------------------------------------- #
def fair_price_range(
    db: Session,
    *,
    series: dict[str, Any],
    unit: str,
    crop_name: str | None,
    asking_price: float | None,
) -> dict[str, Any]:
    factor, factor_source = unit_service.default_kg_per_unit(unit, crop_name)
    stats = series.get("stats", {})
    median_kg = stats.get("median_price_per_kg")
    if not series.get("available") or median_kg is None:
        return {
            "range_available": False,
            "unit": unit,
            "kg_per_unit": factor,
            "asking_price": asking_price,
            "proposed_unit_price": asking_price,
            "basis": "listing asking price only - no verified observation backs a range",
            "observation_count": 0,
            "observations": [],
            "disclosure": "No verified observation: only the stored asking price is quoted.",
        }
    p25, p75 = stats.get("p25_price_per_kg"), stats.get("p75_price_per_kg")
    low = round(float(p25 if p25 is not None else median_kg) * factor, 2)
    high = round(float(p75 if p75 is not None else median_kg) * factor, 2)
    if high < low:
        low, high = high, low
    median_unit = round(float(median_kg) * factor, 2)
    proposed = asking_price if asking_price is not None else median_unit
    proposed = round(float(proposed), 2)
    within_range = bool(low <= proposed <= high)
    deviation_pct = round(((proposed - median_unit) / median_unit) * 100, 2) if median_unit else None
    observations = [
        {
            "observation_id": point.get("id"),
            "market_name": point.get("market_name"),
            "source": point.get("source"),
            "observed_at": point.get("observed_at"),
            "confidence": point.get("confidence"),
            "is_demo": point.get("is_demo"),
            "stale": point.get("stale"),
            "price_per_unit": point.get("price_per_unit"),
            "unit": point.get("unit"),
        }
        for point in series.get("points", [])
    ]
    return {
        "range_available": True,
        "unit": unit,
        "kg_per_unit": factor,
        "unit_factor_source": factor_source,
        "median_price_per_kg": median_kg,
        "fair_low": low,
        "fair_high": high,
        "proposed_unit_price": proposed,
        "median_unit_price": median_unit,
        "within_fair_range": within_range,
        "deviation_from_median_pct": deviation_pct,
        "asking_price": asking_price,
        "observation_count": len(observations),
        "observations": observations,
        "confidence": stats.get("mean_confidence"),
        "basis": "p25..p75 of verified observations converted to the listing unit",
        "disclosure": "Derived only from stored verified observations; demo rows are labelled.",
    }


# --------------------------------------------------------------------------- #
# Risk
# --------------------------------------------------------------------------- #
def evaluate_flags(
    *,
    listing: dict[str, Any],
    demands: list[dict[str, Any]],
    market: dict[str, Any],
    negotiation: dict[str, Any],
    logistics: dict[str, Any],
    quality: dict[str, Any],
    farmer_verified: bool | None,
) -> list[dict[str, Any]]:
    """Review flags derived from other agents' facts. Flags, never accusations."""
    flags: list[dict[str, Any]] = []
    entity = {"entity_type": "produce_listing", "entity_id": listing.get("listing_id")}

    hours_left = listing.get("hours_to_expiry")
    if hours_left is not None and hours_left <= 48:
        flags.append(
            {
                **entity,
                "risk_type": "perishable_expiry",
                "code": "expiry_within_48h",
                "level": "high" if hours_left <= 24 else "medium",
                "score": 0.75 if hours_left <= 24 else 0.6,
                "message": (
                    f"Listing stock expires in {hours_left} hour(s); confirm transport before "
                    "committing the allocation."
                ),
                "evidence": {"hours_to_expiry": hours_left, "expires_at": listing.get("expires_at")},
            }
        )
    if market.get("available") and negotiation.get("range_available") and listing.get("unit_price"):
        median_unit = float(negotiation.get("median_price_per_kg") or 0) * float(
            negotiation.get("kg_per_unit") or 1
        )
        asking = float(listing["unit_price"])
        if median_unit > 0:
            deviation = (asking - median_unit) / median_unit
            if abs(deviation) >= 0.10:
                flags.append(
                    {
                        **entity,
                        "risk_type": "price_deviation",
                        "code": "asking_price_outside_market",
                        "level": "medium" if abs(deviation) < 0.25 else "high",
                        "score": 0.55 if abs(deviation) < 0.25 else 0.7,
                        "message": (
                            f"Asking price is {round(deviation * 100, 1)}% versus the verified median; "
                            "review the buyer ceilings before approval."
                        ),
                        "evidence": {"asking_price": asking,
                                     "market_median_unit_price": round(median_unit, 2)},
                    }
                )
    if not market.get("available"):
        flags.append(
            {
                **entity,
                "risk_type": "market_evidence_gap",
                "code": "no_verified_observation",
                "level": "low",
                "score": 0.3,
                "message": "No verified market observation exists; pricing relies on the listing asking price.",
                "evidence": {"crop_name": listing.get("crop_name")},
            }
        )
    if logistics.get("estimate_available") and not logistics.get("availability_confirmed"):
        flags.append(
            {
                **entity,
                "risk_type": "transport_availability_gap",
                "code": "no_confirmed_vehicle_window",
                "level": "medium",
                "score": 0.5,
                "message": (
                    "Transport cost is estimated but no confirmed VehicleAvailability window matches "
                    "the pickup date."
                ),
                "evidence": {"distance_km": logistics.get("distance_km")},
            }
        )
    if farmer_verified is False:
        flags.append(
            {
                "entity_type": "user",
                "entity_id": str(listing.get("farmer_id") or ""),
                "risk_type": "account_verification",
                "code": "farmer_not_verified",
                "level": "low",
                "score": 0.3,
                "message": "Farmer account is not verified yet; review before high-volume allocation.",
                "evidence": {"is_verified": False},
            }
        )
    demand_grade = {(demand.get("quality_grade_min") or "D") for demand in demands if demand.get("quality_grade_min")}
    listing_grade = listing.get("quality_grade")
    if demand_grade and listing_grade:
        worst_required = max(demand_grade, key=lambda grade: _GRADE_RANK.get(grade.upper(), 9))
        if _GRADE_RANK.get(listing_grade.upper(), 9) > _GRADE_RANK.get(worst_required.upper(), 0):
            flags.append(
                {
                    **entity,
                    "risk_type": "quality_mismatch",
                    "code": "grade_below_buyer_minimum",
                    "level": "medium",
                    "score": 0.5,
                    "message": (
                        f"Listing grade {listing_grade} is below a buyer minimum of {worst_required}."
                    ),
                    "evidence": {"listing_grade": listing_grade, "buyer_minimums": sorted(demand_grade)},
                }
            )
    if quality.get("confidence") is not None and float(quality["confidence"]) < 0.6:
        flags.append(
            {
                **entity,
                "risk_type": "quality_uncertainty",
                "code": "low_quality_confidence",
                "level": "low",
                "score": 0.35,
                "message": "Quality is a metadata-only heuristic with low confidence; request photos.",
                "evidence": {"confidence": quality.get("confidence"), "method": quality.get("method")},
            }
        )
    return flags


def persist_flags(db: Session, *, flags: list[dict[str, Any]], agent_execution_id: str | None,
                  is_demo: bool = True) -> list[dict[str, Any]]:
    persisted: list[dict[str, Any]] = []
    for flag in flags:
        alert, created = risk_service.upsert_alert(
            db,
            entity_type=flag["entity_type"],
            entity_id=flag["entity_id"],
            risk_type=flag["risk_type"],
            score=float(flag["score"]),
            signals={
                "code": flag["code"],
                "message": flag["message"],
                "evidence": flag.get("evidence", {}),
                "source": "ai_risk_agent",
            },
            recommendation=flag["message"],
            agent_execution_id=agent_execution_id,
            is_demo=is_demo,
        )
        persisted.append(
            {
                "alert_id": alert.id,
                "risk_type": alert.risk_type,
                "level": alert.level,
                "score": alert.score,
                "status": alert.status,
                "created": created,
                "entity_type": alert.entity_type,
                "entity_id": alert.entity_id,
            }
        )
    return persisted


def reservations_for_listing(db: Session, listing_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        select(Reservation).where(Reservation.listing_id == listing_id, Reservation.status == "active")
    ).scalars().all()
    return [
        {
            "id": row.id,
            "order_id": row.order_id,
            "quantity": float(row.quantity or 0),
            "status": row.status,
            "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        }
        for row in rows
    ]


def match_rows_for_task(db: Session, task_id: str) -> list[Match]:
    return list(db.execute(select(Match).where(Match.agent_task_id == task_id)).scalars().all())


def farmer_verified(db: Session, farmer_id: str | None) -> bool | None:
    if not farmer_id:
        return None
    user = db.get(User, farmer_id)
    if user is None:
        return None
    profile = db.execute(
        select(FarmerProfile).where(FarmerProfile.user_id == farmer_id)
    ).scalar_one_or_none()
    if profile is not None and profile.verification_status == "verified":
        return True
    return bool(user.is_verified)
