"""Food-loss engine: perishability, urgency, recommendations and verified rescue.

Rules that keep this honest
---------------------------
* Shelf life is resolved in this order: the ``PlatformConfig`` row
  ``perishability_rules`` (database configuration), then the ``crops`` record
  (``default_shelf_life_days`` / ``perishability_hours``), then the documented
  ``app.constants.DEFAULT_SHELF_LIFE_DAYS`` fallback. The source used is always
  reported in ``perishability.profile_source`` / ``basis``.
* A handling condition stated on the listing ("cold storage", "refrigerated",
  "shaded") scales the perishability window by a multiplier from the same
  database configuration. It is a stated condition, never a measurement.
* The spoilage score is a transparent two-factor formula declared below, and
  every contributing factor is returned with its weight and contribution.
* Sending an alert never counts as rescued food. A rescue is counted only after
  the order is ``delivered`` / ``completed`` and
  ``POST /food-loss/rescue/{order_id}/verify`` writes one ``ImpactRecord``
  (idempotent per order).
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.constants import (
    CURRENCY,
    DEFAULT_SHELF_LIFE_DAYS,
    DEMAND_CANCELLED,
    DEMAND_FULFILLED,
    LISTING_SELLABLE,
    ORDER_COMPLETED,
    ORDER_DELIVERED,
)
from app.core.errors import ConflictError, NotFoundError
from app.models import (
    Crop,
    DemandRequest,
    ImpactRecord,
    MarketPriceObservation,
    Match,
    Notification,
    Order,
    PlatformConfig,
    ProduceListing,
    StorageProvider,
    User,
    utcnow,
)
from app.services import audit, geo, units as unit_service
from app.services.notifications import notify

# --------------------------------------------------------------------------- #
# Documented platform constants (configuration, not measurements)
# --------------------------------------------------------------------------- #
MATCH_TIME_HOURS = 6.0
LOADING_HOURS = 0.75
AVERAGE_TRANSIT_SPEED_KMH = 45.0
FALLBACK_TRANSIT_HOURS = 4.0
RISK_WINDOW_HOURS = 168.0
TIME_PRESSURE_WEIGHT = 0.65
CONSUMED_WEIGHT = 0.35
URGENCY_BANDS: list[tuple[float, str]] = [(80.0, "critical"), (55.0, "urgent"), (30.0, "watch")]
URGENCY_CLASSES = ("critical", "urgent", "watch", "stable")
URGENCY_ORDER = {"stable": 0, "watch": 1, "urgent": 2, "critical": 3}
DEFAULT_BUYER_RADIUS_KM = 150.0
MAX_LISTINGS_SCANNED = 500
MAX_RECOMMENDATION_ITEMS = 5
PERISHABILITY_CONFIG_KEY = "perishability_rules"
RESCUE_IMPACT_KIND = "food_rescue_verified"
RESCUE_FORMULA = (
    "rescued_kg = orders.quantity_kg when orders.status in ('delivered','completed'); "
    "written once per order as an ImpactRecord"
)
# Handling keywords are matched case-insensitively against the listing text.
HANDLING_KEYWORDS: dict[str, tuple[str, ...]] = {
    "cold_storage": ("cold storage", "cold-storage", "cold chain", "refrigerated", "fridge", "freezer"),
    "shaded": ("shaded", "under shade", "shade", "ventilated"),
    "ambient": ("ambient", "open air", "room temperature"),
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _iso(value: datetime | None) -> str | None:
    aware = _aware(value)
    return aware.isoformat() if aware else None


# --------------------------------------------------------------------------- #
# perishability configuration
# --------------------------------------------------------------------------- #
def perishability_rules(db: Session) -> dict[str, Any]:
    """Database configuration for perishability (``platform_config`` row)."""
    row = db.execute(
        select(PlatformConfig).where(PlatformConfig.key == PERISHABILITY_CONFIG_KEY)
    ).scalar_one_or_none()
    if row is None or not isinstance(row.value, dict):
        return {}
    value = row.value
    # Seeded config rows wrap the payload as {"value": {...}}; accept both shapes.
    if "value" in value and isinstance(value["value"], dict):
        value = value["value"]
    return value if isinstance(value, dict) else {}


def _handling_condition(listing: ProduceListing, rules: dict[str, Any]) -> tuple[str, float, str]:
    text = " ".join(
        str(part or "")
        for part in (listing.description, listing.crop_variety, listing.risk_flags, listing.moderation_note)
    ).lower()
    condition = str(rules.get("default_handling") or "ambient").strip().lower()
    for name, keywords in HANDLING_KEYWORDS.items():
        if any(keyword in text for keyword in keywords):
            condition = name
            break
    multipliers = rules.get("handling") if isinstance(rules.get("handling"), dict) else {}
    raw = multipliers.get(condition, 1.0) if isinstance(multipliers, dict) else 1.0
    try:
        multiplier = float(raw)
    except (TypeError, ValueError):
        multiplier = 1.0
    multiplier = max(0.1, min(multiplier, 5.0))
    basis = (
        f"handling condition '{condition}' from the listing text with multiplier x{multiplier:g} "
        f"({'platform_config:' + PERISHABILITY_CONFIG_KEY if multipliers else 'no handling override configured'})"
    )
    return condition, multiplier, basis


def perishability_profile(db: Session, listing: ProduceListing, *, now: datetime | None = None) -> dict[str, Any]:
    """Resolve shelf life, handling adjustment and the remaining usable window."""
    now = now or _now()
    rules = perishability_rules(db)
    crop: Crop | None = db.get(Crop, listing.crop_id) if listing.crop_id else None
    crop_key = (listing.crop_name or (crop.name if crop else "") or "").strip().lower()

    shelf_days: float | None = None
    base_perish_hours: float | None = None
    source = "crop record"

    crop_overrides = rules.get("crops") if isinstance(rules.get("crops"), dict) else {}
    override = crop_overrides.get(crop_key) if isinstance(crop_overrides, dict) else None
    if isinstance(override, dict) and (
        override.get("perishability_hours") is not None or override.get("shelf_life_days") is not None
    ):
        if override.get("shelf_life_days") is not None:
            shelf_days = float(override["shelf_life_days"])
        if override.get("perishability_hours") is not None:
            base_perish_hours = float(override["perishability_hours"])
        if shelf_days is None and base_perish_hours is not None:
            shelf_days = base_perish_hours / 24.0
        source = f"platform_config:{PERISHABILITY_CONFIG_KEY} crop override for '{crop_key}'"

    if shelf_days is None and crop is not None and crop.default_shelf_life_days:
        shelf_days = float(crop.default_shelf_life_days)
    if base_perish_hours is None and crop is not None and crop.perishability_hours:
        base_perish_hours = float(crop.perishability_hours)
    if shelf_days is None:
        fallback_days = DEFAULT_SHELF_LIFE_DAYS.get(crop_key)
        if fallback_days:
            shelf_days = float(fallback_days)
            source = "platform default shelf-life configuration (app.constants.DEFAULT_SHELF_LIFE_DAYS)"
        else:
            shelf_days = 7.0
            source = "generic 7-day platform fallback (no crop profile)"
    if base_perish_hours is None:
        base_perish_hours = shelf_days * 24.0

    handling_condition, handling_multiplier, handling_basis = _handling_condition(listing, rules)
    perish_hours = round(base_perish_hours * handling_multiplier, 3)

    harvest_anchor: datetime | None = None
    if listing.harvest_date:
        harvest_anchor = datetime.combine(listing.harvest_date, time.min, tzinfo=timezone.utc)
    anchor = _aware(harvest_anchor or listing.created_at) or now

    harvest_window_end = anchor + timedelta(hours=perish_hours)
    expiry = _aware(listing.expires_at)
    available_until = (
        datetime.combine(listing.available_until, time.max, tzinfo=timezone.utc)
        if listing.available_until else None
    )
    candidates = [dt for dt in (expiry, available_until) if dt is not None]
    usable_until = min(candidates + [harvest_window_end])

    basis_parts = [
        f"shelf life {shelf_days:g} day(s); base perishability {base_perish_hours:g}h from {source}",
        handling_basis,
        f"anchor {_iso(anchor)}",
    ]
    if expiry:
        basis_parts.append(f"listing expires_at {_iso(expiry)}")
    if available_until:
        basis_parts.append(f"listing available_until {_iso(available_until)}")
    basis_parts.append(f"usable window ends {_iso(usable_until)} (earliest of the above)")

    remaining_hours = (usable_until - now).total_seconds() / 3600.0
    consumed_fraction = 0.0
    if perish_hours > 0:
        consumed_fraction = max(0.0, min(1.0, 1.0 - (remaining_hours / perish_hours)))
    return {
        "crop_id": listing.crop_id,
        "crop_name": listing.crop_name or (crop.name if crop else None),
        "shelf_life_days": shelf_days,
        "perishability_hours": perish_hours,
        "base_perishability_hours": base_perish_hours,
        "handling_condition": handling_condition,
        "handling_multiplier": handling_multiplier,
        "profile_source": source,
        "anchor_at": _iso(anchor),
        "usable_until": _iso(usable_until),
        "remaining_usable_hours": round(remaining_hours, 2),
        "consumed_fraction": round(consumed_fraction, 4),
        "is_perishable": perish_hours <= 24 * 7,
        "basis": "; ".join(basis_parts),
    }


# --------------------------------------------------------------------------- #
# logistics context and urgency
# --------------------------------------------------------------------------- #
def _transit_estimate(listing: ProduceListing, buyer: DemandRequest | None) -> dict[str, Any]:
    if buyer is None or buyer.latitude is None or buyer.longitude is None or listing.latitude is None:
        return {
            "transit_hours": FALLBACK_TRANSIT_HOURS,
            "distance_km": None,
            "basis": (
                "origin/destination coordinates missing; platform fallback of "
                f"{FALLBACK_TRANSIT_HOURS:g}h transit"
            ),
        }
    distance = geo.road_distance_km(listing.latitude, listing.longitude, buyer.latitude, buyer.longitude)
    if distance is None:  # pragma: no cover - defensive
        return {"transit_hours": FALLBACK_TRANSIT_HOURS, "distance_km": None,
                "basis": "distance unavailable; platform fallback transit"}
    transit = distance / AVERAGE_TRANSIT_SPEED_KMH + LOADING_HOURS
    return {
        "transit_hours": round(transit, 2),
        "distance_km": distance,
        "basis": (
            f"road estimate {distance} km / {AVERAGE_TRANSIT_SPEED_KMH:g} km/h average plus "
            f"{LOADING_HOURS:g}h loading (platform transport rule)"
        ),
    }


def _urgency_class(score: float, *, remaining_hours: float, transit_hours: float) -> tuple[str, list[str]]:
    reasons: list[str] = []
    level = "stable"
    for threshold, name in URGENCY_BANDS:
        if score >= threshold:
            level = name
            break
    window = transit_hours + MATCH_TIME_HOURS
    if remaining_hours <= window:
        if level != "critical":
            reasons.append(
                f"escalated to critical: {round(remaining_hours, 1)}h usable window is shorter than "
                f"{round(window, 1)}h of matching + transit time"
            )
        level = "critical"
    if remaining_hours <= 0:
        reasons.append("usable window has already elapsed; stock is past its stated shelf life")
        level = "critical"
    return level, reasons


def _urgency_action(level: str) -> str:
    return {
        "critical": "Match or move this stock today; consider cold storage and a discounted same-day sale.",
        "urgent": "Prioritise matching within 24-48 hours and confirm a buyer today.",
        "watch": "Keep in normal matching flow; monitor the remaining usable window.",
        "stable": "No immediate action required; continue standard matching.",
    }.get(level, "Monitor the listing.")


def _contributing_factors(
    *,
    remaining: float,
    consumed: float,
    perish_hours: float,
    handling_condition: str,
    handling_multiplier: float,
    transit: dict[str, Any],
) -> list[dict[str, Any]]:
    time_pressure = 1.0 - min(max(remaining, 0.0) / RISK_WINDOW_HOURS, 1.0)
    window = float(transit["transit_hours"]) + MATCH_TIME_HOURS
    return [
        {
            "factor": "remaining_usable_hours",
            "weight": TIME_PRESSURE_WEIGHT,
            "value": round(remaining, 2),
            "contribution": round(100.0 * TIME_PRESSURE_WEIGHT * time_pressure, 2),
            "detail": (
                f"time_pressure = 1 - min(remaining {round(remaining, 2)}h / {RISK_WINDOW_HOURS:g}h, 1) "
                f"= {round(time_pressure, 4)}"
            ),
        },
        {
            "factor": "consumed_shelf_life",
            "weight": CONSUMED_WEIGHT,
            "value": round(consumed, 4),
            "contribution": round(100.0 * CONSUMED_WEIGHT * consumed, 2),
            "detail": (
                f"consumed_fraction = 1 - min(remaining {round(remaining, 2)}h / "
                f"perishability {perish_hours:g}h, 1) = {round(consumed, 4)}"
            ),
        },
        {
            "factor": "handling_condition",
            "weight": 0.0,
            "value": handling_condition,
            "contribution": None,
            "detail": f"stated handling '{handling_condition}' scales the shelf life by x{handling_multiplier:g}",
        },
        {
            "factor": "transit_and_matching_window",
            "weight": 0.0,
            "value": round(window, 2),
            "contribution": None,
            "detail": (
                f"escalates to critical when the usable window is <= {round(window, 2)}h "
                f"({MATCH_TIME_HOURS:g}h matching + {transit['transit_hours']}h transit)"
            ),
        },
    ]


# --------------------------------------------------------------------------- #
# assessment
# --------------------------------------------------------------------------- #
def assess_listing(
    db: Session,
    listing: ProduceListing,
    *,
    now: datetime | None = None,
    radius_km: float = DEFAULT_BUYER_RADIUS_KM,
    include_recommendations: bool = True,
) -> dict[str, Any]:
    now = now or _now()
    profile = perishability_profile(db, listing, now=now)
    buyers = nearby_buyers(db, listing, radius_km=radius_km, now=now, limit=25)
    closest_id = buyers[0]["demand_id"] if buyers else None
    transit = _transit_estimate(listing, db.get(DemandRequest, closest_id) if closest_id else None)

    remaining = float(profile["remaining_usable_hours"])
    time_pressure = 1.0 - min(max(remaining, 0.0) / RISK_WINDOW_HOURS, 1.0)
    consumed = float(profile["consumed_fraction"])
    score = round(100.0 * (TIME_PRESSURE_WEIGHT * time_pressure + CONSUMED_WEIGHT * consumed), 2)
    level, reasons = _urgency_class(score, remaining_hours=remaining,
                                    transit_hours=float(transit["transit_hours"]))

    available_kg = max(float(listing.quantity_kg or 0) - float(listing.quantity_reserved or 0), 0.0)
    price_per_kg = None
    if listing.unit_price is not None and listing.quantity and listing.quantity_kg:
        price_per_kg = round(float(listing.unit_price) * float(listing.quantity) / float(listing.quantity_kg), 2)

    payload: dict[str, Any] = {
        "listing_id": listing.id,
        "reference": listing.reference,
        "farmer_id": listing.farmer_id,
        "crop_id": listing.crop_id,
        "crop_name": listing.crop_name,
        "state": listing.state,
        "lga": listing.lga,
        "status": listing.status,
        "available_kg": round(available_kg, 3),
        "unit": listing.unit,
        "unit_price": float(listing.unit_price) if listing.unit_price is not None else None,
        "price_per_kg": price_per_kg,
        "value_at_risk_ngn": round(available_kg * price_per_kg, 2) if price_per_kg else None,
        "is_demo": bool(listing.is_demo),
        "perishability": profile,
        "urgency": {
            "class": level,
            "score": score,
            "remaining_usable_hours": remaining,
            "match_time_hours": MATCH_TIME_HOURS,
            "transit_hours": transit["transit_hours"],
            "transit_basis": transit["basis"],
            "distance_km": transit["distance_km"],
            "formula": (
                "score = 100 * ("
                f"{TIME_PRESSURE_WEIGHT} * time_pressure + {CONSUMED_WEIGHT} * consumed_fraction); "
                f"time_pressure = 1 - min(remaining_usable_hours / {RISK_WINDOW_HOURS:g}, 1); "
                "consumed_fraction = 1 - min(remaining_usable_hours / perishability_hours, 1)"
            ),
            "contributing_factors": _contributing_factors(
                remaining=remaining,
                consumed=consumed,
                perish_hours=float(profile["perishability_hours"]),
                handling_condition=str(profile["handling_condition"]),
                handling_multiplier=float(profile["handling_multiplier"]),
                transit=transit,
            ),
            "escalation_reasons": reasons,
            "action": _urgency_action(level),
        },
        "generated_at": _iso(now),
    }
    if include_recommendations:
        payload["storage_recommendations"] = storage_recommendations(db, listing, profile, now=now)
        payload["urgent_buyers"] = buyers[:MAX_RECOMMENDATION_ITEMS]
        payload["alternative_markets"] = alternative_markets(db, listing)
    return payload


# --------------------------------------------------------------------------- #
# recommendations (only from real rows)
# --------------------------------------------------------------------------- #
def storage_recommendations(
    db: Session,
    listing: ProduceListing,
    profile: dict[str, Any] | None = None,
    *,
    now: datetime | None = None,
    limit: int = 3,
) -> list[dict[str, Any]]:
    now = now or _now()
    profile = profile or perishability_profile(db, listing, now=now)
    available_kg = max(float(listing.quantity_kg or 0) - float(listing.quantity_reserved or 0), 0.0)
    remaining_days = max(float(profile["remaining_usable_hours"]) / 24.0, 0.25)
    providers = db.execute(select(StorageProvider)).scalars().all()
    scored: list[dict[str, Any]] = []
    for provider in providers:
        distance = geo.haversine_km(listing.latitude, listing.longitude,
                                    provider.latitude, provider.longitude)
        if distance is None:
            resolved = geo.resolve_coordinates(listing.state, listing.lga)
            if resolved:
                distance = geo.haversine_km(resolved[0], resolved[1], provider.latitude, provider.longitude)
        sufficient = float(provider.available_capacity_kg or 0) >= available_kg
        days = round(min(remaining_days, 3.0), 2)
        cost = None
        if provider.price_per_kg_day is not None:
            cost = round(float(provider.price_per_kg_day) * available_kg * days, 2)
        recommended = bool(sufficient and provider.temperature_controlled and profile["is_perishable"])
        scored.append({
            "provider_id": provider.id,
            "name": provider.name,
            "state": provider.state,
            "lga": provider.lga,
            "distance_km": distance,
            "distance_basis": "haversine straight-line estimate" if distance is not None else "location unavailable",
            "temperature_controlled": bool(provider.temperature_controlled),
            "temperature_range": provider.temperature_range,
            "total_capacity_kg": float(provider.capacity_kg or 0),
            "available_capacity_kg": float(provider.available_capacity_kg or 0),
            "capacity_sufficient": sufficient,
            "recommended": recommended,
            "verified": bool(provider.verified),
            "price_per_kg_day": float(provider.price_per_kg_day) if provider.price_per_kg_day is not None else None,
            "estimated_cost_ngn": cost,
            "estimated_days": days,
            "currency": CURRENCY,
            "basis": (
                f"{float(provider.available_capacity_kg or 0):g} kg available capacity from the provider row; "
                f"holding {available_kg:g} kg for {days:g} day(s)"
            ),
        })
    scored.sort(key=lambda item: (
        not item["recommended"],
        not item["capacity_sufficient"],
        not item["temperature_controlled"],
        item["distance_km"] if item["distance_km"] is not None else 9e9,
    ))
    return scored[:limit]


def nearby_buyers(
    db: Session,
    listing: ProduceListing,
    *,
    radius_km: float = DEFAULT_BUYER_RADIUS_KM,
    now: datetime | None = None,
    limit: int = 25,
) -> list[dict[str, Any]]:
    """Open demand for the same crop, enriched with persisted Match scores."""
    now = now or _now()
    demands = db.execute(
        select(DemandRequest).where(
            DemandRequest.crop_id == listing.crop_id,
            DemandRequest.status.not_in([DEMAND_FULFILLED, DEMAND_CANCELLED]),
        )
    ).scalars().all()
    matches = {
        match.demand_id: match
        for match in db.execute(select(Match).where(Match.listing_id == listing.id)).scalars().all()
        if match.status != "rejected"
    }
    origin = (listing.latitude, listing.longitude) if listing.latitude is not None else geo.resolve_coordinates(
        listing.state, listing.lga
    )
    results: list[dict[str, Any]] = []
    for demand in demands:
        unmet = max(float(demand.quantity_kg or 0) - float(demand.quantity_fulfilled_kg or 0), 0.0)
        if unmet <= 0:
            continue
        distance = None
        if origin and demand.latitude is not None and demand.longitude is not None:
            distance = geo.road_distance_km(origin[0], origin[1], demand.latitude, demand.longitude)
        if distance is not None and distance > radius_km:
            continue
        if distance is None and listing.state and demand.state and listing.state != demand.state:
            continue
        match = matches.get(demand.id)
        results.append({
            "demand_id": demand.id,
            "reference": demand.reference,
            "buyer_id": demand.buyer_id,
            "quantity_kg": float(demand.quantity_kg or 0),
            "unmet_kg": round(unmet, 3),
            "unit": demand.unit,
            "max_unit_price": float(demand.max_unit_price) if demand.max_unit_price is not None else None,
            "state": demand.state,
            "lga": demand.lga,
            "distance_km": distance,
            "required_by": demand.required_by.isoformat() if demand.required_by else None,
            "within_radius_km": radius_km,
            "match_id": match.id if match else None,
            "match_score": float(match.score) if match else None,
            "match_status": match.status if match else None,
            "match_explanation": match.explanation if match else None,
            "basis": "open demand for the same crop"
                     + (f" within {distance} km (road estimate)" if distance is not None else " in the same state")
                     + (" with a persisted match score" if match else " (no persisted match yet)"),
        })
    results.sort(key=lambda item: (
        -(item["match_score"] or 0.0),
        -item["unmet_kg"],
        item["distance_km"] if item["distance_km"] is not None else 9e9,
    ))
    return results[:limit]


def alternative_markets(db: Session, listing: ProduceListing, *, limit: int = 5) -> list[dict[str, Any]]:
    """Alternative markets, computed only from ``MarketPriceObservation`` rows."""
    listing_factor, _ = unit_service.kg_per_unit(db, listing.unit or "kg", listing.crop_id, listing.crop_name)
    listing_price_kg = None
    if listing.unit_price is not None and listing_factor:
        listing_price_kg = float(listing.unit_price) / listing_factor
    rows = db.execute(
        select(MarketPriceObservation).where(MarketPriceObservation.crop_id == listing.crop_id)
    ).scalars().all()
    options: list[dict[str, Any]] = []
    now = _now()
    for obs in rows:
        same_place = (
            (obs.lga and listing.lga and obs.lga.lower() == listing.lga.lower())
            and (obs.state and listing.state and obs.state.lower() == listing.state.lower())
        )
        if same_place:
            continue
        factor, _ = unit_service.kg_per_unit(db, obs.unit, obs.crop_id, obs.crop_name)
        if not factor:
            continue
        price_kg = float(obs.price_per_unit) / factor
        delta_pct = None
        if listing_price_kg:
            delta_pct = round((price_kg - listing_price_kg) / listing_price_kg * 100, 2)
        observed = _aware(obs.observed_at)
        age_hours = round((now - observed).total_seconds() / 3600, 2) if observed else None
        options.append({
            "market_name": obs.market_name,
            "state": obs.state,
            "lga": obs.lga,
            "price_per_kg": round(price_kg, 2),
            "listing_price_per_kg": round(listing_price_kg, 2) if listing_price_kg else None,
            "delta_pct_vs_listing": delta_pct,
            "source": obs.source,
            "observed_at": _iso(obs.observed_at),
            "confidence": float(obs.confidence or 0.0),
            "verified": bool(obs.verified),
            "is_demo": bool(obs.is_demo),
            "age_hours": age_hours,
            "stale": bool(age_hours is not None and age_hours > 72),
            "currency": CURRENCY,
            "basis": "market price observation row only (no model estimate)",
        })
    options.sort(key=lambda item: item["delta_pct_vs_listing"] if item["delta_pct_vs_listing"] is not None else -9e9,
                 reverse=True)
    return options[:limit]


# --------------------------------------------------------------------------- #
# queries used by the API
# --------------------------------------------------------------------------- #
def risk_rows(
    db: Session,
    *,
    state: str | None = None,
    crop_id: str | None = None,
    min_score: float = 0.0,
    limit: int = 25,
    now: datetime | None = None,
    farmer_id: str | None = None,
) -> list[dict[str, Any]]:
    now = now or _now()
    stmt = select(ProduceListing).where(
        ProduceListing.status.in_(LISTING_SELLABLE),
        ProduceListing.quantity_kg > ProduceListing.quantity_reserved,
    )
    if state:
        stmt = stmt.where(ProduceListing.state == state)
    if crop_id:
        stmt = stmt.where(ProduceListing.crop_id == crop_id)
    if farmer_id:
        stmt = stmt.where(ProduceListing.farmer_id == farmer_id)
    listings = db.execute(stmt.limit(MAX_LISTINGS_SCANNED)).scalars().all()
    rows = [assess_listing(db, listing, now=now, include_recommendations=True) for listing in listings]
    rows = [row for row in rows if row["urgency"]["score"] >= min_score]
    rows.sort(key=lambda row: row["urgency"]["score"], reverse=True)
    return rows[: max(1, min(limit, MAX_LISTINGS_SCANNED))]


def get_listing(db: Session, listing_id: str) -> ProduceListing:
    listing = db.get(ProduceListing, listing_id)
    if listing is None:
        listing = db.execute(
            select(ProduceListing).where(ProduceListing.reference == listing_id)
        ).scalar_one_or_none()
    if listing is None:
        raise NotFoundError("Listing not found", code="listing_not_found")
    return listing


# --------------------------------------------------------------------------- #
# alerts
# --------------------------------------------------------------------------- #
def run_alerts(
    db: Session,
    *,
    actor: User | None = None,
    min_level: str = "urgent",
    limit: int = 200,
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or _now()
    threshold = URGENCY_ORDER.get(min_level, URGENCY_ORDER["urgent"])
    today = now.date().isoformat()
    evaluated = 0
    alerted = 0
    surplus = 0
    skipped = 0
    created: list[dict[str, Any]] = []

    for row in risk_rows(db, limit=limit, min_score=0.0, now=now):
        evaluated += 1
        level = row["urgency"]["class"]
        if URGENCY_ORDER.get(level, 0) < threshold:
            continue
        listing = db.get(ProduceListing, row["listing_id"])
        if listing is None:  # pragma: no cover - rows are built from listings
            continue
        dedupe_key = f"foodloss:{listing.id}:{level}:{today}"
        already = db.execute(
            select(Notification).where(Notification.dedupe_key == f"{dedupe_key}:in_app")
        ).scalar_one_or_none()
        if already:
            skipped += 1
            continue
        title = f"Spoilage risk ({level}): {listing.crop_name} {listing.reference}"
        body = (
            f"{row['available_kg']} kg of {listing.crop_name} has about "
            f"{round(row['urgency']['remaining_usable_hours'], 1)}h of usable window left. "
            f"{row['urgency']['action']}"
        )
        notify(
            db, user=listing.farmer_id, title=title, body=body, category="alerts",
            channels=("in_app", "whatsapp"), template="foodloss.spoilage_risk",
            payload={
                "listing_id": listing.id,
                "urgency_class": level,
                "urgency": row["urgency"],
                "dedupe_key": dedupe_key,
                "basis": row["perishability"]["basis"],
            },
            dedupe_key=dedupe_key,
        )
        buyers = row.get("urgent_buyers") or []
        if buyers:
            buyer = buyers[0]
            buyer_dedupe = f"foodloss-surplus:{listing.id}:{buyer['demand_id']}:{today}"
            existing_buyer = db.execute(
                select(Notification).where(Notification.dedupe_key == f"{buyer_dedupe}:in_app")
            ).scalar_one_or_none()
            if not existing_buyer:
                notify(
                    db, user=buyer["buyer_id"],
                    title=f"Surplus available nearby: {listing.crop_name}",
                    body=(
                        f"{row['available_kg']} kg of {listing.crop_name} is listed {listing.reference} "
                        f"and needs a buyer soon; your open demand {buyer['reference']} is "
                        f"{buyer['distance_km']} km away."
                    ),
                    category="alerts", channels=("in_app",), template="foodloss.surplus_alert",
                    payload={"listing_id": listing.id, "demand_id": buyer["demand_id"]},
                    dedupe_key=buyer_dedupe,
                )
                surplus += 1
        alerted += 1
        created.append({
            "listing_id": listing.id,
            "reference": listing.reference,
            "urgency_class": level,
            "score": row["urgency"]["score"],
            "dedupe_key": dedupe_key,
            "notification_user": listing.farmer_id,
            "surplus_buyer_id": buyers[0]["buyer_id"] if buyers else None,
        })
    audit.record(db, action="foodloss.alerts.run", entity_type="notification", actor=actor,
                 after={"evaluated": evaluated, "alerted": alerted, "surplus": surplus, "skipped": skipped})
    return {
        "generated_at": _iso(now),
        "min_level": min_level,
        "evaluated": evaluated,
        "alerted": alerted,
        "surplus_alerts": surplus,
        "skipped_duplicates": skipped,
        "alerts": created,
        "note": "Alerts notify people; they never count any volume as rescued food.",
    }


# --------------------------------------------------------------------------- #
# rescue verification and dashboard
# --------------------------------------------------------------------------- #
def _existing_rescue(db: Session, order_id: str) -> ImpactRecord | None:
    records = db.execute(
        select(ImpactRecord).where(ImpactRecord.kind == RESCUE_IMPACT_KIND)
    ).scalars().all()
    for record in records:
        if isinstance(record.meta, dict) and record.meta.get("order_id") == order_id:
            return record
    return None


def verify_rescue(
    db: Session,
    order_id: str,
    *,
    actor: User | None = None,
    ip_address: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    order = db.get(Order, order_id)
    if order is None:
        order = db.execute(select(Order).where(Order.order_number == order_id)).scalar_one_or_none()
    if order is None:
        raise NotFoundError("Order not found", code="order_not_found")
    if order.status not in {ORDER_DELIVERED, ORDER_COMPLETED}:
        raise ConflictError(
            "Rescue can only be verified after the delivery is completed",
            code="delivery_not_completed",
            details={"order_id": order.id, "status": order.status,
                     "allowed_statuses": [ORDER_DELIVERED, ORDER_COMPLETED]},
        )
    existing = _existing_rescue(db, order.id)
    if existing:
        return {
            "order_id": order.id,
            "order_number": order.order_number,
            "order_status": order.status,
            "rescued_kg": float(existing.value or 0),
            "impact_record_id": existing.id,
            "created": False,
            "verified_at": _iso(existing.created_at),
            "basis": "existing verified impact record for this order (idempotent)",
            "formula": RESCUE_FORMULA,
            "is_estimate": False,
        }
    confirmed_at = _aware(order.completed_at or order.delivered_at) or utcnow()
    record = ImpactRecord(
        kind=RESCUE_IMPACT_KIND,
        value=float(order.quantity_kg or 0),
        unit="kg",
        period_start=confirmed_at.date(),
        period_end=confirmed_at.date(),
        state=(db.get(ProduceListing, order.listing_id).state if order.listing_id else None),
        source="food_loss.rescue.verify",
        computation=RESCUE_FORMULA,
        is_estimate=False,
        verified=True,
        meta={
            "order_id": order.id,
            "order_number": order.order_number,
            "listing_id": order.listing_id,
            "crop_name": order.crop_name,
            "order_status": order.status,
            "proof": "order status delivered/completed (delivery record is the proof)",
            "verified_by": actor.id if actor else None,
        },
    )
    db.add(record)
    db.flush()
    audit.record(db, action="foodloss.rescue.verified", entity_type="order", entity_id=order.id,
                 actor=actor, after=audit.snapshot(record), ip_address=ip_address, request_id=request_id)
    return {
        "order_id": order.id,
        "order_number": order.order_number,
        "order_status": order.status,
        "rescued_kg": float(record.value or 0),
        "impact_record_id": record.id,
        "created": True,
        "verified_at": _iso(record.created_at),
        "basis": f"order status '{order.status}' confirms delivery; quantity from the order record",
        "formula": RESCUE_FORMULA,
        "is_estimate": False,
    }


def dashboard(db: Session, *, now: datetime | None = None, limit: int = 100,
              farmer_id: str | None = None) -> dict[str, Any]:
    now = now or _now()
    rows = risk_rows(db, limit=limit, now=now, farmer_id=farmer_id)
    by_class = {name: 0 for name in URGENCY_CLASSES}
    by_state: dict[str, int] = {}
    by_crop: dict[str, int] = {}
    kg_by_crop: dict[str, float] = {}
    kg_at_risk = 0.0
    value_at_risk = 0.0
    for row in rows:
        level = row["urgency"]["class"]
        by_class[level] = by_class.get(level, 0) + 1
        state_name = row.get("state") or "unknown"
        crop_name = row.get("crop_name") or "unknown"
        by_state[state_name] = by_state.get(state_name, 0) + 1
        by_crop[crop_name] = by_crop.get(crop_name, 0) + 1
        if level in {"critical", "urgent", "watch"}:
            kg_at_risk += float(row["available_kg"] or 0)
            value_at_risk += float(row["value_at_risk_ngn"] or 0)
            kg_by_crop[crop_name] = round(kg_by_crop.get(crop_name, 0.0) + float(row["available_kg"] or 0), 3)

    rescued_kg = float(db.execute(
        select(func.coalesce(func.sum(ImpactRecord.value), 0)).where(
            ImpactRecord.kind == RESCUE_IMPACT_KIND,
            ImpactRecord.verified.is_(True),
        )
    ).scalar() or 0)
    today_start = datetime.combine(now.date(), time.min, tzinfo=timezone.utc)
    alert_filters = [
        Notification.template.in_(["foodloss.spoilage_risk", "foodloss.surplus_alert"]),
        Notification.created_at >= today_start,
    ]
    if farmer_id:
        alert_filters.append(Notification.user_id == farmer_id)
    alerts_today = int(db.execute(
        select(func.count()).select_from(Notification).where(*alert_filters)
    ).scalar() or 0)
    storage_capacity = float(db.execute(
        select(func.coalesce(func.sum(StorageProvider.available_capacity_kg), 0))
    ).scalar() or 0)
    return {
        "generated_at": _iso(now),
        "listings_assessed": len(rows),
        "by_urgency": by_class,
        "by_state": by_state,
        "by_crop": by_crop,
        "kg_at_risk_by_crop": kg_by_crop,
        "kg_at_risk": round(kg_at_risk, 3),
        "value_at_risk_ngn": round(value_at_risk, 2),
        "rescued_kg_verified": round(rescued_kg, 3),
        "alerts_sent_today": alerts_today,
        "storage_capacity_available_kg": round(storage_capacity, 3),
        "top_risks": [
            {
                "listing_id": row["listing_id"],
                "reference": row["reference"],
                "crop_name": row["crop_name"],
                "urgency_class": row["urgency"]["class"],
                "score": row["urgency"]["score"],
                "remaining_usable_hours": row["urgency"]["remaining_usable_hours"],
                "available_kg": row["available_kg"],
                "value_at_risk_ngn": row["value_at_risk_ngn"],
            }
            for row in rows[:5]
        ],
        "currency": CURRENCY,
        "notes": [
            "by_urgency, by_state and by_crop count the sellable listings assessed from the database"
            + (" for the signed-in farmer's own listings." if farmer_id else "."),
            "kg_at_risk covers watch, urgent and critical listings with unreserved stock.",
            "rescued_kg_verified counts only orders whose delivery was confirmed and verified; alerts add nothing.",
        ],
    }
