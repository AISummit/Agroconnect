"""Transparent, explainable match scoring between supply and demand.

Weighted additive model with hard blockers. Every component contributes a
0..1 value and the breakdown is persisted with the match so a farmer or buyer
can see *why* a pairing was recommended. No component is presented as fact:
distance is a documented road estimate and reliability is platform history.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.constants import (
    DEMAND_CANCELLED,
    DEMAND_FULFILLED,
    LISTING_SELLABLE,
    QUALITY_GRADES,
)
from app.models import DemandRequest, Match, ProduceListing, User
from app.services import units
from app.services.geo import road_distance_km

WEIGHTS: dict[str, float] = {
    "crop": 0.28,
    "quantity": 0.22,
    "distance": 0.18,
    "price": 0.12,
    "quality": 0.08,
    "timing": 0.07,
    "reliability": 0.05,
}

MAX_SENSIBLE_DISTANCE_KM = 500.0
MIN_SCORE = 35.0

_GRADE_RANK = {grade: i for i, grade in enumerate(QUALITY_GRADES)}


def _grade_rank(grade: str | None) -> int | None:
    if not grade:
        return None
    return _GRADE_RANK.get(grade.upper())


def _as_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    return value


def available_kg(listing: ProduceListing) -> float:
    return max(float(listing.quantity_kg or 0) - float(listing.quantity_reserved or 0), 0.0)


def _price_component(listing: ProduceListing, demand: DemandRequest) -> tuple[float, dict]:
    factor, _ = units.default_kg_per_unit(listing.unit or "kg", listing.crop_name)
    listing_price_kg = None
    if listing.unit_price is not None and factor:
        listing_price_kg = float(listing.unit_price) / float(factor)
    demand_max = demand.max_unit_price
    if demand_max is not None and demand.unit and demand.unit != "kg":
        d_factor, _ = units.default_kg_per_unit(demand.unit, demand.crop_name)
        demand_max = float(demand_max) / float(d_factor) if d_factor else float(demand_max)
    if listing_price_kg is None:
        return 0.55, {"basis": "no asking price; neutral score", "listing_price_per_kg": None,
                      "buyer_max_price_per_kg": demand_max}
    if demand_max is None or float(demand_max) <= 0:
        return 0.8, {"basis": "no buyer ceiling; fair-price check pending",
                      "listing_price_per_kg": round(listing_price_kg, 2), "buyer_max_price_per_kg": None}
    ratio = listing_price_kg / float(demand_max)
    if ratio <= 1.0:
        component = 1.0
    else:
        component = max(0.0, 1.0 - (ratio - 1.0) * 1.6)
    return round(component, 4), {
        "basis": "asking price vs buyer ceiling",
        "listing_price_per_kg": round(listing_price_kg, 2),
        "buyer_max_price_per_kg": round(float(demand_max), 2),
        "ratio": round(ratio, 3),
    }


def score_pair(
    db: Session,
    listing: ProduceListing,
    demand: DemandRequest,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    blockers: list[str] = []
    components: dict[str, float] = {}
    detail: dict[str, Any] = {}

    # Crop compatibility -------------------------------------------------- #
    same_crop = bool(listing.crop_id and listing.crop_id == demand.crop_id)
    if not same_crop and listing.crop_name and demand.crop_name:
        same_crop = listing.crop_name.strip().lower() == demand.crop_name.strip().lower()
    variety_match = bool(
        listing.crop_variety and demand.crop_variety
        and listing.crop_variety.strip().lower() == demand.crop_variety.strip().lower()
    )
    if not same_crop:
        components["crop"] = 0.0
        blockers.append("different crop")
    else:
        components["crop"] = 1.0
    detail["crop"] = {"same_crop": same_crop, "variety_match": variety_match}

    # Quantity compatibility --------------------------------------------- #
    avail = available_kg(listing)
    demand_remaining_kg = max(float(demand.quantity_kg or 0) - float(demand.quantity_fulfilled_kg or 0), 0.0)
    if demand_remaining_kg <= 0:
        components["quantity"] = 0.0
        blockers.append("demand already fulfilled")
    elif avail <= 0:
        components["quantity"] = 0.0
        blockers.append("no unreserved stock")
    else:
        components["quantity"] = round(min(avail, demand_remaining_kg) / demand_remaining_kg, 4)
    detail["quantity"] = {
        "available_kg": round(avail, 2),
        "demand_remaining_kg": round(demand_remaining_kg, 2),
        "covers_demand": avail >= demand_remaining_kg > 0,
    }

    # Distance ------------------------------------------------------------ #
    distance = road_distance_km(listing.latitude, listing.longitude, demand.latitude, demand.longitude)
    if distance is None and listing.state and demand.state:
        detail["distance"] = {"basis": "location missing; state comparison only",
                              "same_state": listing.state == demand.state}
        components["distance"] = 0.6 if listing.state == demand.state else 0.25
    elif distance is None:
        components["distance"] = 0.5
        detail["distance"] = {"basis": "distance unavailable; neutral score"}
    else:
        components["distance"] = round(max(0.0, 1.0 - (distance / MAX_SENSIBLE_DISTANCE_KM)), 4)
        detail["distance"] = {"distance_km": distance, "basis": "road estimate (haversine x 1.28)"}

    # Price --------------------------------------------------------------- #
    components["price"], detail["price"] = _price_component(listing, demand)

    # Quality ------------------------------------------------------------- #
    listing_rank = _grade_rank(listing.quality_grade)
    required_rank = _grade_rank(demand.quality_grade_min)
    if required_rank is None:
        components["quality"] = 0.85 if listing_rank is None else 1.0
    elif listing_rank is None:
        components["quality"] = 0.5
    elif listing_rank <= required_rank:
        components["quality"] = 1.0
    else:
        gap = listing_rank - required_rank
        components["quality"] = round(max(0.0, 1.0 - gap * 0.4), 4)
    detail["quality"] = {
        "listing_grade": listing.quality_grade,
        "minimum_grade": demand.quality_grade_min,
        "meets_minimum": required_rank is None or (listing_rank is not None and listing_rank <= required_rank),
    }

    # Timing -------------------------------------------------------------- #
    required_by = _as_date(demand.required_by)
    available_from = _as_date(listing.available_from)
    available_until = _as_date(listing.available_until) or _as_date(listing.expires_at)
    timing = 1.0
    timing_notes: list[str] = []
    if listing.expires_at and listing.expires_at.replace(tzinfo=listing.expires_at.tzinfo or timezone.utc) < now:
        timing = 0.0
        blockers.append("listing expired")
        timing_notes.append("listing past expiry")
    if required_by and available_from and available_from > required_by:
        timing = min(timing, 0.2)
        timing_notes.append("available after required date")
    if required_by and available_until and available_until < required_by:
        timing = min(timing, 0.3)
        timing_notes.append("stock expires before required date")
    components["timing"] = round(timing, 4)
    detail["timing"] = {"required_by": required_by.isoformat() if required_by else None,
                        "available_from": available_from.isoformat() if available_from else None,
                        "available_until": available_until.isoformat() if available_until else None,
                        "notes": timing_notes}

    # Supplier reliability ------------------------------------------------ #
    farmer = db.get(User, listing.farmer_id)
    reliability = 0.6
    if farmer and farmer.extra and isinstance(farmer.extra, dict):
        reliability = float(farmer.extra.get("reliability_score", reliability))
    if farmer:
        from app.models import FarmerProfile

        profile = db.execute(select(FarmerProfile).where(FarmerProfile.user_id == listing.farmer_id)).scalar_one_or_none()
        if profile and profile.reliability_score is not None:
            reliability = float(profile.reliability_score)
        if farmer.is_verified:
            reliability = min(1.0, reliability + 0.05)
    components["reliability"] = round(min(max(reliability, 0.0), 1.0), 4)
    detail["reliability"] = {"score": components["reliability"],
                             "basis": "farmer profile reliability + verification"}

    if listing.status not in LISTING_SELLABLE:
        blockers.append(f"listing status '{listing.status}' is not sellable")
    if demand.status in {DEMAND_FULFILLED, DEMAND_CANCELLED}:
        blockers.append(f"demand status '{demand.status}' is closed")

    weighted = sum(WEIGHTS[key] * components.get(key, 0.0) for key in WEIGHTS)
    score = round(weighted * 100, 1)
    feasible = not blockers

    explanation = _explain(score, components, detail, blockers, feasible)
    return {
        "score": score,
        "feasible": feasible,
        "distance_km": distance,
        "components": components,
        "weights": WEIGHTS,
        "detail": detail,
        "blockers": blockers,
        "explanation": explanation,
    }


def _explain(score: float, components: dict[str, float], detail: dict[str, Any],
             blockers: list[str], feasible: bool) -> str:
    parts = []
    for key in ("crop", "quantity", "distance", "price", "quality", "timing", "reliability"):
        parts.append(f"{key} {components.get(key, 0.0):.2f}x{WEIGHTS[key]:.2f}")
    head = f"Compatibility {score:.1f}/100" + ("" if feasible else " (blocked)")
    note = "; ".join(f"{k}: {v}" for k, v in detail.items() if isinstance(v, dict) and v.get("basis"))
    tail = f"Blockers: {', '.join(blockers)}." if blockers else "No blockers found."
    return f"{head}. Weighted contributions: {', '.join(parts)}. {note}. {tail}".strip()


def candidate_listings(db: Session, demand: DemandRequest, *, limit: int = 40) -> list[ProduceListing]:
    stmt = (
        select(ProduceListing)
        .where(
            ProduceListing.crop_id == demand.crop_id,
            ProduceListing.status.in_(LISTING_SELLABLE),
            ProduceListing.quantity_kg > ProduceListing.quantity_reserved,
        )
        .limit(limit)
    )
    return list(db.execute(stmt).scalars().all())


def candidate_demands(db: Session, listing: ProduceListing, *, limit: int = 40) -> list[DemandRequest]:
    stmt = (
        select(DemandRequest)
        .where(
            DemandRequest.crop_id == listing.crop_id,
            DemandRequest.status.in_(["open", "matched"]),
        )
        .limit(limit)
    )
    return list(db.execute(stmt).scalars().all())


def rank_matches(
    db: Session,
    *,
    listing: ProduceListing | None = None,
    demand: DemandRequest | None = None,
    limit: int = 10,
    min_score: float = MIN_SCORE,
) -> list[dict[str, Any]]:
    """Rank pairings from either side of the marketplace."""
    if listing is None and demand is None:
        raise ValueError("listing or demand is required")
    results: list[dict[str, Any]] = []
    if demand is not None and listing is None:
        for candidate in candidate_listings(db, demand):
            scored = score_pair(db, candidate, demand)
            results.append({"listing": candidate, "demand": demand, **scored})
    elif listing is not None and demand is None:
        for candidate in candidate_demands(db, listing):
            scored = score_pair(db, listing, candidate)
            results.append({"listing": listing, "demand": candidate, **scored})
    else:
        scored = score_pair(db, listing, demand)  # type: ignore[arg-type]
        results.append({"listing": listing, "demand": demand, **scored})

    results.sort(key=lambda r: (r["feasible"], r["score"]), reverse=True)
    kept = [r for r in results if r["score"] >= min_score][:limit]
    if not kept:
        kept = results[:1]
    return kept


def upsert_match(db: Session, *, listing: ProduceListing, demand: DemandRequest, scored: dict[str, Any],
                 created_by: str = "agent", agent_task_id: str | None = None) -> Match:
    existing = db.execute(
        select(Match).where(Match.listing_id == listing.id, Match.demand_id == demand.id)
    ).scalar_one_or_none()
    payload = {
        "score": scored["score"],
        "distance_km": scored["distance_km"],
        "breakdown": {
            "components": scored["components"],
            "weights": scored["weights"],
            "detail": scored["detail"],
            "feasible": scored["feasible"],
            "blockers": scored["blockers"],
        },
        "explanation": scored["explanation"],
        "status": "proposed" if scored["feasible"] else "rejected",
        "created_by": created_by,
        "agent_task_id": agent_task_id,
    }
    if existing:
        for key, value in payload.items():
            setattr(existing, key, value)
        return existing
    match = Match(listing_id=listing.id, demand_id=demand.id, **payload)
    db.add(match)
    db.flush()
    return match
