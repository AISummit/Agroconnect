"""Verified market price intelligence.

Every number returned by this module is derived from a
``MarketPriceObservation`` row. Nothing is synthesised: when there is no
observation the payload says so explicitly, and when the newest observation is
older than the platform freshness policy
(``settings.market_data_max_age_hours``) it is returned with ``stale=True``
instead of being presented as a live quote.

Design rules
------------
* Provenance is mandatory: every observation carries ``source`` and
  ``observed_at`` (enforced on write), and every aggregate carries the list of
  sources and the newest ``observed_at`` it was computed from.
* Prices are compared per kilogram. The observation's unit is converted with
  ``app.services.units`` (database/crop configured factors) and the factor is
  reported so a reviewer can recompute the number.
* Grade and quantity adjustments are *platform negotiation rules*, labelled as
  such, never market facts.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Sequence

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.constants import CURRENCY, QUALITY_GRADES
from app.core.config import settings
from app.core.errors import NotFoundError, ValidationFailed
from app.models import Crop, MarketPriceObservation, Unit, User, utcnow
from app.services import audit
from app.services import units as unit_service
from app.services.realtime import TOPIC_MARKET, manager
from app.services.ids import business_reference  # noqa: F401  (documented reference helper)

# Documented platform negotiation rules (configuration, not market data).
GRADE_PRICE_FACTORS: dict[str, float] = {"A": 1.05, "B": 1.00, "C": 0.90, "D": 0.80}
GRADE_FACTOR_SOURCE = "platform grade adjustment rule (A +5%, B 0%, C -10%, D -20%)"
QUANTITY_PRICE_TIERS: list[tuple[float, float]] = [(5000.0, 0.97), (1000.0, 0.98)]
QUANTITY_FACTOR_SOURCE = "platform volume rule (>=5,000 kg -3%, >=1,000 kg -2%)"

MIN_TREND_POINTS = 3
DEFAULT_TREND_BUCKET_HOURS = 24
MAX_FUTURE_SKEW_SECONDS = 300


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _iso(value: datetime | None) -> str | None:
    aware = _aware(value)
    return aware.isoformat() if aware else None


def _unit_factor(db: Session, unit_code: str, crop_id: str | None, crop_name: str | None) -> tuple[float, str]:
    return unit_service.kg_per_unit(db, unit_code or "kg", crop_id=crop_id, crop_name=crop_name)


def resolve_crop(db: Session, *, crop_id: str | None = None, crop_name: str | None = None) -> Crop:
    crop: Crop | None = None
    if crop_id:
        crop = db.get(Crop, crop_id)
    if crop is None and crop_name:
        crop = db.execute(
            select(Crop).where(func.lower(Crop.name) == crop_name.strip().lower())
        ).scalar_one_or_none()
    if crop is None:
        raise NotFoundError(
            "Crop not found", code="crop_not_found",
            details={"crop_id": crop_id, "crop_name": crop_name},
        )
    return crop


def valid_unit_codes(db: Session, crop: Crop | None = None) -> set[str]:
    codes = {row for row in db.execute(select(Unit.code)).scalars().all()}
    codes |= {factor.code for factor in unit_service.DEFAULT_UNITS}
    if crop is not None:
        overrides = unit_service.CROP_UNIT_OVERRIDES.get(crop.name.strip().lower(), {})
        codes |= set(overrides)
    return codes


def observation_payload(
    db: Session,
    obs: MarketPriceObservation,
    *,
    max_age_hours: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """JSON payload for one observation, including freshness and provenance."""
    now = now or _now()
    policy_hours = max_age_hours or settings.market_data_max_age_hours
    observed_at = _aware(obs.observed_at) or now
    age_hours = round(max((now - observed_at).total_seconds() / 3600.0, 0.0), 2)
    factor, factor_source = _unit_factor(db, obs.unit, obs.crop_id, obs.crop_name)
    price_per_kg = round(float(obs.price_per_unit) / factor, 2) if factor else None
    return {
        "id": obs.id,
        "crop_id": obs.crop_id,
        "crop_name": obs.crop_name,
        "market_name": obs.market_name,
        "state": obs.state,
        "lga": obs.lga,
        "unit": obs.unit,
        "price_per_unit": float(obs.price_per_unit),
        "price_per_kg": price_per_kg,
        "kg_per_unit": factor,
        "unit_factor_source": factor_source,
        "min_price": float(obs.min_price) if obs.min_price is not None else None,
        "max_price": float(obs.max_price) if obs.max_price is not None else None,
        "currency": obs.currency or CURRENCY,
        "source": obs.source,
        "source_url": obs.source_url,
        "observed_at": _iso(obs.observed_at),
        "confidence": float(obs.confidence or 0.0),
        "is_demo": bool(obs.is_demo),
        "verified": bool(obs.verified),
        "age_hours": age_hours,
        "stale": age_hours > policy_hours,
        "freshness_policy_hours": policy_hours,
    }


def observation_query(
    *,
    crop_id: str | None = None,
    crop_name: str | None = None,
    state: str | None = None,
    market: str | None = None,
    unit: str | None = None,
    max_age_hours: int | None = None,
    verified: bool | None = None,
    since: datetime | None = None,
):
    stmt = select(MarketPriceObservation)
    if crop_id:
        stmt = stmt.where(MarketPriceObservation.crop_id == crop_id)
    if crop_name:
        stmt = stmt.where(func.lower(MarketPriceObservation.crop_name) == crop_name.strip().lower())
    if state:
        stmt = stmt.where(MarketPriceObservation.state == state)
    if market:
        stmt = stmt.where(MarketPriceObservation.market_name == market)
    if unit:
        stmt = stmt.where(MarketPriceObservation.unit == unit)
    if verified is not None:
        stmt = stmt.where(MarketPriceObservation.verified.is_(verified))
    if max_age_hours:
        stmt = stmt.where(MarketPriceObservation.observed_at >= utcnow() - timedelta(hours=max_age_hours))
    if since:
        stmt = stmt.where(MarketPriceObservation.observed_at >= since)
    return stmt.order_by(MarketPriceObservation.observed_at.desc())


def loads(
    db: Session,
    *,
    crop_id: str | None = None,
    crop_name: str | None = None,
    state: str | None = None,
    market: str | None = None,
    max_age_hours: int | None = None,
    verified_only: bool = False,
    since: datetime | None = None,
    limit: int = 300,
) -> list[dict[str, Any]]:
    """Observation payloads, newest first (bounded)."""
    stmt = observation_query(
        crop_id=crop_id, crop_name=crop_name, state=state, market=market,
        max_age_hours=max_age_hours, since=since, verified=True if verified_only else None,
    ).limit(limit)
    now = _now()
    return [observation_payload(db, row, max_age_hours=max_age_hours, now=now)
            for row in db.execute(stmt).scalars().all()]


# --------------------------------------------------------------------------- #
# statistics
# --------------------------------------------------------------------------- #
def _pct(values: Sequence[float], q: float) -> float | None:
    clean = [float(v) for v in values if v is not None]
    if not clean:
        return None
    return round(float(np.percentile(clean, q)), 2)


def price_stats(points: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Distribution statistics over per-kilogram prices."""
    rows = [p for p in points if p.get("price_per_kg") is not None]
    prices = [float(p["price_per_kg"]) for p in rows]
    confidences = [float(p.get("confidence") or 0.0) for p in rows]
    sources = sorted({p["source"] for p in rows if p.get("source")})
    markets = sorted({p["market_name"] for p in rows if p.get("market_name")})
    observed = [_aware(datetime.fromisoformat(p["observed_at"])) for p in rows if p.get("observed_at")]
    latest = max(observed) if observed else None
    oldest = min(observed) if observed else None
    stale_count = sum(1 for p in rows if p.get("stale"))
    return {
        "sample_size": len(rows),
        "market_count": len(markets),
        "markets": markets,
        "sources": sources,
        "median_price_per_kg": _pct(prices, 50),
        "p25_price_per_kg": _pct(prices, 25),
        "p75_price_per_kg": _pct(prices, 75),
        "min_price_per_kg": round(min(prices), 2) if prices else None,
        "max_price_per_kg": round(max(prices), 2) if prices else None,
        "mean_price_per_kg": round(float(np.mean(prices)), 2) if prices else None,
        "std_price_per_kg": round(float(np.std(prices)), 2) if len(prices) > 1 else None,
        "mean_confidence": round(float(np.mean(confidences)), 3) if confidences else None,
        "latest_observed_at": _iso(latest),
        "oldest_observed_at": _iso(oldest),
        "stale_samples": stale_count,
        "fresh_samples": len(rows) - stale_count,
        "currency": CURRENCY,
        "unit": "kg",
    }


def verified_series(
    db: Session,
    *,
    crop_id: str | None = None,
    crop_name: str | None = None,
    state: str | None = None,
    max_age_hours: int | None = None,
    include_unverified: bool = True,
    limit: int = 300,
) -> dict[str, Any]:
    """Verified observations with an explicit fallback trail.

    ``verified_only`` observations are preferred; when none exist the caller
    still gets the unverified rows but ``verification`` says so, and when there
    are no rows at all ``available`` is ``False``.
    """
    verified = loads(db, crop_id=crop_id, crop_name=crop_name, state=state,
                     max_age_hours=max_age_hours, verified_only=True, limit=limit)
    if verified:
        return {"available": True, "verification": "verified_observation",
                "points": verified, "stats": price_stats(verified), "source_scope": "verified"}
    if include_unverified:
        unverified = loads(db, crop_id=crop_id, crop_name=crop_name, state=state,
                           max_age_hours=max_age_hours, limit=limit)
        if unverified:
            stats = price_stats(unverified)
            stats["verification"] = "unverified_observation"
            return {"available": True, "verification": "unverified_observation",
                    "points": unverified, "stats": stats, "source_scope": "unverified_fallback"}
    return {
        "available": False,
        "verification": "no_observation",
        "points": [],
        "stats": price_stats([]),
        "source_scope": "none",
        "disclosure": (
            "No market price observation exists for this crop/state yet; the "
            "answer below contains no price and must not be presented as one."
        ),
    }


# --------------------------------------------------------------------------- #
# write path
# --------------------------------------------------------------------------- #
def observe_price(
    db: Session,
    *,
    market_name: str,
    state: str,
    source: str,
    observed_at: datetime,
    price_per_unit: float,
    crop_id: str | None = None,
    crop_name: str | None = None,
    lga: str | None = None,
    unit: str = "kg",
    min_price: float | None = None,
    max_price: float | None = None,
    source_url: str | None = None,
    confidence: float = 0.6,
    verified: bool = False,
    is_demo: bool = False,
    collected_by: str | None = None,
    actor: User | None = None,
    ip_address: str | None = None,
    request_id: str | None = None,
) -> tuple[MarketPriceObservation, dict[str, Any]]:
    """Persist a sourced price observation (staff/agent only at the router)."""
    crop = resolve_crop(db, crop_id=crop_id, crop_name=crop_name)
    if not source or not source.strip():
        raise ValidationFailed("A market price observation requires a source", code="source_required")
    if observed_at is None:
        raise ValidationFailed("A market price observation requires observed_at", code="observed_at_required")
    observed_at = _aware(observed_at)  # type: ignore[assignment]
    if observed_at > _now() + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
        raise ValidationFailed("observed_at cannot be in the future", code="observed_at_in_future")
    if float(price_per_unit) <= 0:
        raise ValidationFailed("price_per_unit must be greater than zero", code="invalid_price")
    if min_price is not None and max_price is not None and float(min_price) > float(max_price):
        raise ValidationFailed("min_price cannot exceed max_price", code="invalid_price_range")
    if not 0.0 <= float(confidence) <= 1.0:
        raise ValidationFailed("confidence must be between 0 and 1", code="invalid_confidence")

    allowed = valid_unit_codes(db, crop)
    if unit not in allowed:
        raise ValidationFailed(
            f"Unknown unit '{unit}' for crop {crop.name}",
            code="invalid_unit",
            details={"allowed_units": sorted(allowed)},
        )

    obs = MarketPriceObservation(
        crop_id=crop.id, crop_name=crop.name, market_name=market_name.strip(),
        state=state, lga=lga, unit=unit, price_per_unit=float(price_per_unit),
        min_price=float(min_price) if min_price is not None else None,
        max_price=float(max_price) if max_price is not None else None,
        currency=CURRENCY, source=source.strip(), source_url=source_url,
        observed_at=observed_at, collected_by=collected_by or (actor.id if actor else None),
        confidence=float(confidence), is_demo=is_demo, verified=verified,
    )
    db.add(obs)
    db.flush()
    audit.record(
        db, action="market.observation.created", entity_type="market_price_observation",
        entity_id=obs.id, actor=actor,
        after=audit.snapshot(obs), ip_address=ip_address, request_id=request_id,
    )
    payload = observation_payload(db, obs)
    manager.publish(TOPIC_MARKET, {"type": "market.observation.created", "observation": payload})
    return obs, payload


# --------------------------------------------------------------------------- #
# analysis
# --------------------------------------------------------------------------- #
def compare_markets(
    db: Session,
    *,
    crop_id: str | None = None,
    crop_name: str | None = None,
    state: str | None = None,
    max_age_hours: int | None = None,
) -> dict[str, Any]:
    crop = resolve_crop(db, crop_id=crop_id, crop_name=crop_name)
    series = loads(db, crop_id=crop.id, state=state, max_age_hours=max_age_hours)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for point in series:
        grouped.setdefault(point["market_name"], []).append(point)

    markets = []
    for name, points in grouped.items():
        stats = price_stats(points)
        markets.append({
            "market_name": name,
            "state": points[0]["state"],
            "lga": points[0]["lga"],
            "stats": stats,
            "sources": stats["sources"],
            "latest_observed_at": stats["latest_observed_at"],
            "stale": bool(points) and all(p["stale"] for p in points),
        })
    markets.sort(key=lambda m: (m["stats"]["median_price_per_kg"] is None,
                                m["stats"]["median_price_per_kg"] or 0.0))
    best = markets[0] if markets else None
    worst = markets[-1] if markets else None
    spread_pct = None
    if best and worst and best["stats"]["median_price_per_kg"] and worst["stats"]["median_price_per_kg"]:
        low, high = best["stats"]["median_price_per_kg"], worst["stats"]["median_price_per_kg"]
        if low:
            spread_pct = round((high - low) / low * 100, 2)
    return {
        "crop_id": crop.id,
        "crop_name": crop.name,
        "state": state,
        "unit": "kg",
        "currency": CURRENCY,
        "markets": markets,
        "best_market": best["market_name"] if best else None,
        "worst_market": worst["market_name"] if worst else None,
        "spread_pct": spread_pct,
        "sample_size": sum(m["stats"]["sample_size"] for m in markets),
        "provenance": {
            "sources": sorted({s for m in markets for s in m["sources"]}),
            "latest_observed_at": max((m["latest_observed_at"] for m in markets if m["latest_observed_at"]), default=None),
        },
        "disclosure": None if markets else "No verified observations for this crop/state.",
    }


def price_trend(
    db: Session,
    *,
    crop_id: str | None = None,
    crop_name: str | None = None,
    state: str | None = None,
    days: int = 30,
    bucket_hours: int = DEFAULT_TREND_BUCKET_HOURS,
    verified_only: bool = True,
) -> dict[str, Any]:
    """Time-bucketed price series with a least-squares slope and r²."""
    crop = resolve_crop(db, crop_id=crop_id, crop_name=crop_name)
    days = max(1, min(int(days), 365))
    bucket_hours = max(1, min(int(bucket_hours), 24 * 7))
    since = _now() - timedelta(days=days)
    series = loads(db, crop_id=crop.id, state=state, since=since, verified_only=verified_only, limit=1000)

    buckets: dict[datetime, list[float]] = {}
    for point in series:
        if point["price_per_kg"] is None:
            continue
        observed = _aware(datetime.fromisoformat(point["observed_at"]))  # type: ignore[arg-type]
        epoch = int(observed.timestamp())
        size = bucket_hours * 3600
        bucket_start = datetime.fromtimestamp((epoch // size) * size, tz=timezone.utc)
        buckets.setdefault(bucket_start, []).append(float(point["price_per_kg"]))

    points = [
        {
            "bucket_start": _iso(start),
            "price_per_kg": round(float(np.median(values)), 2),
            "samples": len(values),
        }
        for start, values in sorted(buckets.items())
    ]

    slope = r2 = None
    direction = "insufficient_data"
    method = "time_bucket_median"
    if len(points) >= MIN_TREND_POINTS:
        xs = np.array([(idx * bucket_hours) / 24.0 for idx in range(len(points))], dtype=float)
        ys = np.array([p["price_per_kg"] for p in points], dtype=float)
        slope_f, intercept = np.polyfit(xs, ys, 1)
        predicted = slope_f * xs + intercept
        ss_res = float(np.sum((ys - predicted) ** 2))
        ss_tot = float(np.sum((ys - np.mean(ys)) ** 2))
        r2 = round(1 - ss_res / ss_tot, 4) if ss_tot > 0 else None
        slope = round(float(slope_f), 2)
        if slope > 0.5:
            direction = "rising"
        elif slope < -0.5:
            direction = "falling"
        else:
            direction = "stable"
        method = "time_bucket_median_with_linear_fit"
    notes = None
    if len(points) < MIN_TREND_POINTS:
        notes = (
            f"Only {len(points)} time bucket(s) with verified observations in the last "
            f"{days} days; a slope needs at least {MIN_TREND_POINTS} buckets."
        )
    return {
        "crop_id": crop.id,
        "crop_name": crop.name,
        "state": state,
        "days": days,
        "bucket_hours": bucket_hours,
        "points": points,
        "slope_per_day": slope,
        "r2": r2,
        "direction": direction,
        "method": method,
        "notes": notes,
        "provenance": {
            "sources": sorted({p["source"] for p in series}),
            "verification": "verified_observation" if verified_only else "all_observations",
            "latest_observed_at": max((p["observed_at"] for p in series), default=None),
            "sample_size": len(series),
        },
    }


def _quantity_factor(quantity_kg: float | None) -> tuple[float, str | None]:
    if not quantity_kg:
        return 1.0, None
    for threshold, factor in QUANTITY_PRICE_TIERS:
        if quantity_kg >= threshold:
            return factor, f"{QUANTITY_FACTOR_SOURCE} (applied for {round(quantity_kg)} kg)"
    return 1.0, None


def recommend_price(
    db: Session,
    *,
    crop_id: str | None = None,
    crop_name: str | None = None,
    state: str | None = None,
    grade: str | None = None,
    quantity_kg: float | None = None,
    out_unit: str = "kg",
    max_age_hours: int | None = None,
) -> dict[str, Any]:
    """Grade- and quantity-aware price recommendation from observed prices."""
    crop = resolve_crop(db, crop_id=crop_id, crop_name=crop_name)
    if grade and grade.upper() not in QUALITY_GRADES:
        raise ValidationFailed(f"Unknown grade '{grade}'", code="invalid_grade",
                               details={"allowed": QUALITY_GRADES})
    series = verified_series(db, crop_id=crop.id, state=state, max_age_hours=max_age_hours)
    stats = series["stats"]
    factor, factor_source = _unit_factor(db, out_unit, crop.id, crop.name)
    base_kg = stats["median_price_per_kg"]
    notes: list[str] = []
    if base_kg is None:
        return {
            "crop_id": crop.id,
            "crop_name": crop.name,
            "state": state,
            "grade": grade,
            "unit": out_unit,
            "recommended_price_per_unit": None,
            "range": {"low": None, "high": None},
            "basis": "no_observed_price",
            "sample_size": 0,
            "sources": [],
            "latest_observed_at": None,
            "confidence": 0.0,
            "is_estimate": True,
            "stale": True,
            "verification": series["verification"],
            "notes": ["No observation exists; no price can be recommended from data."],
        }

    grade_factor = 1.0
    if grade:
        grade_factor = GRADE_PRICE_FACTORS.get(grade.upper(), 1.0)
        notes.append(f"{GRADE_FACTOR_SOURCE}; grade {grade.upper()} -> x{grade_factor:.2f}")
    quantity_factor, quantity_note = _quantity_factor(quantity_kg)
    if quantity_note:
        notes.append(quantity_note)

    point = base_kg * grade_factor * quantity_factor
    low = (stats["p25_price_per_kg"] or base_kg) * grade_factor * quantity_factor
    high = (stats["p75_price_per_kg"] or base_kg) * grade_factor * quantity_factor
    # Widen the band when the sample is thin or stale; never claim precision.
    stale = bool(stats["stale_samples"] and stats["fresh_samples"] == 0)
    if stats["sample_size"] < 3:
        low *= 0.95
        high *= 1.05
        notes.append("Fewer than 3 observations: the band is widened by +/-5%.")
    base_conf = stats["mean_confidence"] or 0.5
    sample_conf = min(1.0, stats["sample_size"] / 6.0)
    confidence = round(max(0.1, min(0.9, base_conf * (0.5 + 0.5 * sample_conf) * (0.7 if stale else 1.0))), 3)
    if stale:
        notes.append("All observations are older than the freshness policy; treat as an estimate.")
    if series["verification"] != "verified_observation":
        notes.append("No verified observation; the figure comes from unverified observations.")

    return {
        "crop_id": crop.id,
        "crop_name": crop.name,
        "state": state,
        "grade": grade,
        "quantity_kg": quantity_kg,
        "unit": out_unit,
        "kg_per_unit": factor,
        "unit_factor_source": factor_source,
        "recommended_price_per_unit": round(point * factor, 2),
        "range": {"low": round(low * factor, 2), "high": round(high * factor, 2)},
        "price_per_kg": round(point, 2),
        "basis": "observed_median_p25_p75",
        "sample_size": stats["sample_size"],
        "markets": stats["markets"],
        "sources": stats["sources"],
        "latest_observed_at": stats["latest_observed_at"],
        "confidence": confidence,
        "is_estimate": stale or stats["sample_size"] < 3 or series["verification"] != "verified_observation",
        "stale": stale,
        "verification": series["verification"],
        "notes": notes,
        "currency": CURRENCY,
    }


def source_registry(db: Session) -> list[dict[str, Any]]:
    rows = db.execute(
        select(
            MarketPriceObservation.source,
            func.count(MarketPriceObservation.id),
            func.max(MarketPriceObservation.observed_at),
            func.min(MarketPriceObservation.observed_at),
            func.avg(MarketPriceObservation.confidence),
        ).group_by(MarketPriceObservation.source).order_by(func.max(MarketPriceObservation.observed_at).desc())
    ).all()
    registry = []
    for source, count, latest, earliest, avg_conf in rows:
        crops = db.execute(
            select(MarketPriceObservation.crop_name)
            .where(MarketPriceObservation.source == source)
            .distinct()
        ).scalars().all()
        registry.append({
            "source": source,
            "observations": int(count),
            "crops": sorted(crops),
            "first_observed_at": _iso(earliest),
            "last_observed_at": _iso(latest),
            "mean_confidence": round(float(avg_conf), 3) if avg_conf is not None else None,
            "entries_verified": int(db.execute(
                select(func.count()).select_from(MarketPriceObservation).where(
                    MarketPriceObservation.source == source,
                    MarketPriceObservation.verified.is_(True),
                )
            ).scalar() or 0),
        })
    return registry


def staleness_report(db: Session, max_age_hours: int | None = None) -> dict[str, Any]:
    policy = max_age_hours or settings.market_data_max_age_hours
    cutoff = utcnow() - timedelta(hours=policy)
    crops = db.execute(select(Crop).order_by(Crop.name)).scalars().all()
    entries = []
    for crop in crops:
        total = int(db.execute(
            select(func.count()).select_from(MarketPriceObservation)
            .where(MarketPriceObservation.crop_id == crop.id)
        ).scalar() or 0)
        if total == 0:
            continue
        fresh = int(db.execute(
            select(func.count()).select_from(MarketPriceObservation)
            .where(MarketPriceObservation.crop_id == crop.id,
                   MarketPriceObservation.observed_at >= cutoff)
        ).scalar() or 0)
        latest = db.execute(
            select(func.max(MarketPriceObservation.observed_at))
            .where(MarketPriceObservation.crop_id == crop.id)
        ).scalar()
        entries.append({
            "crop_id": crop.id,
            "crop_name": crop.name,
            "observations": total,
            "fresh": fresh,
            "stale": total - fresh,
            "last_observed_at": _iso(latest),
            "status": "fresh" if fresh else "stale",
            "policy_hours": policy,
        })
    entries.sort(key=lambda e: (e["status"] != "stale", e["last_observed_at"] or ""))
    return {
        "policy_hours": policy,
        "cutoff": _iso(cutoff),
        "checked_at": _iso(utcnow()),
        "crops_with_observations": len(entries),
        "stale_crops": sum(1 for e in entries if e["status"] == "stale"),
        "entries": entries,
    }
