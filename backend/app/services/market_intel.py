"""Verified market-price intelligence.

Every number returned by this module is derived from a persisted
``MarketPriceObservation`` row; nothing is synthesised. When no observation
exists the payload says so explicitly (``insufficient_verified_data``) and
returns no price rather than an invented one.

Design rules
------------
* **Provenance is mandatory.** A row can only be written with a ``source`` and
  an ``observed_at`` (validated here and in the Pydantic schema), and every
  aggregate reports the observation ids, sources and the newest ``observed_at``
  it was computed from.
* **Freshness is measured against configuration.** ``stale`` is always computed
  against ``settings.market_data_max_age_hours``; the ``max_age_hours`` query
  parameter only narrows the returned window and is echoed as
  ``requested_window_hours`` so a caller cannot mistake a short window for a
  fresher market.
* **Prices are comparable.** Observations are normalised to NGN/kg with
  ``app.services.units`` (database/crop configured factors) and the factor plus
  its source note are reported so a reviewer can recompute the number.
* **Adjustments are platform rules, not market facts.** Grade and volume
  adjustments used by the recommendation are labelled as platform negotiation
  rules, never presented as observed prices.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Sequence

import numpy as np
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.constants import CURRENCY, QUALITY_GRADES
from app.core.config import settings
from app.core.errors import NotFoundError, ValidationFailed
from app.models import Crop, MarketPriceObservation, Unit, User, utcnow
from app.services import audit
from app.services import units as unit_service
from app.services.realtime import TOPIC_MARKET, manager

# Documented platform negotiation rules (configuration, not market data).
GRADE_PRICE_FACTORS: dict[str, float] = {"A": 1.05, "B": 1.00, "C": 0.90, "D": 0.80}
GRADE_FACTOR_SOURCE = "platform grade rule (A +5%, B 0%, C -10%, D -20%)"
QUANTITY_PRICE_TIERS: list[tuple[float, float]] = [(5000.0, 0.97), (1000.0, 0.98)]
QUANTITY_FACTOR_SOURCE = "platform volume rule (>=5,000 kg -3%, >=1,000 kg -2%)"

MIN_TREND_POINTS = 3
TREND_FLAT_BAND_NGN_PER_KG = 0.5
TREND_DIRECTIONS = ("rising", "falling", "flat")
MIN_SAMPLES_FOR_CONFIDENT_RANGE = 3
DEFAULT_TREND_BUCKET_HOURS = 24
MAX_FUTURE_SKEW_SECONDS = 300
MAX_OBSERVATION_IDS = 50
MAX_SERIES_ROWS = 1000

VERIFICATION_VERIFIED = "verified_observation"
VERIFICATION_UNVERIFIED = "unverified_observation"
VERIFICATION_MISSING = "no_observation"
BASIS_INSUFFICIENT = "insufficient_verified_data"

CONFIDENCE_LABELS = ("high", "medium", "low", "insufficient")


# --------------------------------------------------------------------------- #
# small helpers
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


def policy_hours() -> int:
    """Freshness policy in hours (platform configuration)."""
    return int(settings.market_data_max_age_hours)


def resolve_crop(db: Session, *, crop_id: str | None = None, crop_name: str | None = None) -> Crop:
    """Resolve a crop by id or (case-insensitive) name; 404 when unknown."""
    crop: Crop | None = None
    if crop_id:
        crop = db.get(Crop, crop_id)
    if crop is None and crop_name:
        crop = db.execute(
            select(Crop).where(func.lower(Crop.name) == crop_name.strip().lower())
        ).scalar_one_or_none()
    if crop is None:
        raise NotFoundError(
            "Crop not found",
            code="crop_not_found",
            details={"crop_id": crop_id, "crop_name": crop_name},
        )
    return crop


def unit_factor(db: Session, unit_code: str, crop: Crop | None) -> tuple[float, str]:
    """Kilograms per unit plus the factor's provenance note."""
    return unit_service.kg_per_unit(
        db, unit_code or "kg", crop_id=crop.id if crop else None, crop_name=crop.name if crop else None
    )


def valid_unit_codes(db: Session, crop: Crop | None = None) -> set[str]:
    codes = {code for code in db.execute(select(Unit.code)).scalars().all() if code}
    codes |= {factor.code for factor in unit_service.DEFAULT_UNITS}
    if crop is not None:
        codes |= set(unit_service.CROP_UNIT_OVERRIDES.get(crop.name.strip().lower(), {}))
    return codes


# --------------------------------------------------------------------------- #
# observation projection
# --------------------------------------------------------------------------- #
def observation_payload(
    db: Session,
    obs: MarketPriceObservation,
    *,
    now: datetime | None = None,
    requested_window_hours: int | None = None,
) -> dict[str, Any]:
    """One row of verified price intelligence with provenance and freshness."""
    now = now or _now()
    policy = policy_hours()
    observed_at = _aware(obs.observed_at) or now
    age_hours = round(max((now - observed_at).total_seconds() / 3600.0, 0.0), 2)
    price_per_unit = float(obs.price_per_unit)
    factor, factor_source = unit_service.kg_per_unit(
        db, obs.unit or "kg", crop_id=obs.crop_id, crop_name=obs.crop_name
    )
    price_per_kg = round(price_per_unit / factor, 2) if factor else None
    return {
        "id": obs.id,
        # canonical provenance names required by the API contract
        "crop": obs.crop_name,
        "market": obs.market_name,
        "price_naira": price_per_unit,
        # explicit/legacy field names kept for clients that already use them
        "crop_id": obs.crop_id,
        "crop_name": obs.crop_name,
        "market_name": obs.market_name,
        "state": obs.state,
        "lga": obs.lga,
        "unit": obs.unit,
        "price_per_unit": price_per_unit,
        "price_per_kg": price_per_kg,
        "kg_per_unit": factor,
        "unit_factor_source": factor_source,
        "min_price": float(obs.min_price) if obs.min_price is not None else None,
        "max_price": float(obs.max_price) if obs.max_price is not None else None,
        "currency": obs.currency or CURRENCY,
        "source": obs.source,
        "source_url": obs.source_url,
        "observed_at": _iso(obs.observed_at),
        "confidence": round(float(obs.confidence or 0.0), 3),
        "is_demo": bool(obs.is_demo),
        "verified": bool(obs.verified),
        "age_hours": age_hours,
        "stale": age_hours > policy,
        "freshness_policy_hours": policy,
        "requested_window_hours": requested_window_hours,
        "provenance": {
            "source": obs.source,
            "source_url": obs.source_url,
            "observed_at": _iso(obs.observed_at),
            "verified": bool(obs.verified),
            "is_demo": bool(obs.is_demo),
            "age_hours": age_hours,
        },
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
) -> Select:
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
        stmt = stmt.where(
            MarketPriceObservation.observed_at >= utcnow() - timedelta(hours=int(max_age_hours))
        )
    if since:
        stmt = stmt.where(MarketPriceObservation.observed_at >= since)
    return stmt.order_by(MarketPriceObservation.observed_at.desc())


def observation_rows(
    db: Session,
    *,
    crop_id: str | None = None,
    crop_name: str | None = None,
    state: str | None = None,
    market: str | None = None,
    unit: str | None = None,
    max_age_hours: int | None = None,
    verified: bool | None = None,
    since: datetime | None = None,
    limit: int = MAX_SERIES_ROWS,
) -> list[MarketPriceObservation]:
    stmt = observation_query(
        crop_id=crop_id, crop_name=crop_name, state=state, market=market, unit=unit,
        max_age_hours=max_age_hours, verified=verified, since=since,
    ).limit(limit)
    return list(db.execute(stmt).scalars().all())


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
    limit: int = MAX_SERIES_ROWS,
) -> list[dict[str, Any]]:
    """Observation payloads, newest first (bounded)."""
    now = _now()
    rows = observation_rows(
        db, crop_id=crop_id, crop_name=crop_name, state=state, market=market,
        max_age_hours=max_age_hours, verified=True if verified_only else None,
        since=since, limit=limit,
    )
    return [
        observation_payload(db, row, now=now, requested_window_hours=max_age_hours)
        for row in rows
    ]


# --------------------------------------------------------------------------- #
# distribution statistics
# --------------------------------------------------------------------------- #
def _pct(values: Sequence[float], q: float) -> float | None:
    clean = [float(v) for v in values if v is not None]
    if not clean:
        return None
    return round(float(np.percentile(clean, q)), 2)


def price_stats(points: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Distribution statistics over per-kilogram prices of real observations."""
    rows = [p for p in points if p.get("price_per_kg") is not None]
    prices = [float(p["price_per_kg"]) for p in rows]
    confidences = [float(p.get("confidence") or 0.0) for p in rows]
    markets = sorted({p["market_name"] for p in rows if p.get("market_name")})
    sources = sorted({p["source"] for p in rows if p.get("source")})
    observed = [_aware(datetime.fromisoformat(p["observed_at"])) for p in rows if p.get("observed_at")]
    observed = [value for value in observed if value is not None]
    stale_count = sum(1 for p in rows if p.get("stale"))
    median = _pct(prices, 50)
    p25 = _pct(prices, 25)
    p75 = _pct(prices, 75)
    spread_pct = round((p75 - p25) / median * 100, 2) if median and p75 is not None and p25 is not None else None
    return {
        "sample_size": len(rows),
        "market_count": len(markets),
        "markets": markets,
        "sources": sources,
        "median_price_per_kg": median,
        "p25_price_per_kg": p25,
        "p75_price_per_kg": p75,
        "min_price_per_kg": round(min(prices), 2) if prices else None,
        "max_price_per_kg": round(max(prices), 2) if prices else None,
        "mean_price_per_kg": round(float(np.mean(prices)), 2) if prices else None,
        "std_price_per_kg": round(float(np.std(prices)), 2) if len(prices) > 1 else None,
        "spread_pct": spread_pct,
        "mean_confidence": round(float(np.mean(confidences)), 3) if confidences else None,
        "latest_observed_at": _iso(max(observed)) if observed else None,
        "oldest_observed_at": _iso(min(observed)) if observed else None,
        "stale_samples": stale_count,
        "fresh_samples": len(rows) - stale_count,
        "observation_ids": [p["id"] for p in rows][:MAX_OBSERVATION_IDS],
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
    limit: int = MAX_SERIES_ROWS,
) -> dict[str, Any]:
    """Verified observations with an explicit fallback trail.

    Verified rows win. When only unverified rows exist they are returned with
    ``verification='unverified_observation'``; when nothing exists the result is
    ``available=False`` with ``verification='no_observation'`` so callers can
    refuse to quote a price.
    """
    verified = loads(
        db, crop_id=crop_id, crop_name=crop_name, state=state,
        max_age_hours=max_age_hours, verified_only=True, limit=limit,
    )
    if verified:
        return {
            "available": True,
            "verification": VERIFICATION_VERIFIED,
            "source_scope": "verified",
            "points": verified,
            "stats": price_stats(verified),
        }
    if include_unverified:
        unverified = loads(
            db, crop_id=crop_id, crop_name=crop_name, state=state,
            max_age_hours=max_age_hours, limit=limit,
        )
        if unverified:
            return {
                "available": True,
                "verification": VERIFICATION_UNVERIFIED,
                "source_scope": "unverified_fallback",
                "points": unverified,
                "stats": price_stats(unverified),
            }
    return {
        "available": False,
        "verification": VERIFICATION_MISSING,
        "source_scope": "none",
        "points": [],
        "stats": price_stats([]),
        "disclosure": (
            "No market price observation exists for this crop/state yet; no price "
            "is returned because none has been observed."
        ),
    }


# --------------------------------------------------------------------------- #
# write path
# --------------------------------------------------------------------------- #
def record_observation(
    db: Session,
    *,
    market: str,
    state: str,
    source: str,
    observed_at: datetime,
    price_naira: float,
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
    """Persist a sourced observation (authorization happens at the router)."""
    crop = resolve_crop(db, crop_id=crop_id, crop_name=crop_name)

    if not market or not market.strip():
        raise ValidationFailed("market is required", code="market_required")
    if not state or not state.strip():
        raise ValidationFailed("state is required", code="state_required")
    if not source or not source.strip():
        raise ValidationFailed(
            "A market price observation requires a source", code="source_required"
        )
    if observed_at is None:
        raise ValidationFailed(
            "A market price observation requires observed_at", code="observed_at_required"
        )
    observed_at = _aware(observed_at)  # type: ignore[assignment]
    if observed_at > _now() + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
        raise ValidationFailed("observed_at cannot be in the future", code="observed_at_in_future")
    if float(price_naira) <= 0:
        raise ValidationFailed("price_naira must be greater than zero", code="invalid_price")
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
        crop_id=crop.id,
        crop_name=crop.name,
        market_name=market.strip(),
        state=state.strip(),
        lga=lga,
        unit=unit,
        price_per_unit=float(price_naira),
        min_price=float(min_price) if min_price is not None else None,
        max_price=float(max_price) if max_price is not None else None,
        currency=CURRENCY,
        source=source.strip(),
        source_url=source_url,
        observed_at=observed_at,
        collected_by=collected_by or (actor.id if actor else None),
        confidence=float(confidence),
        is_demo=bool(is_demo),
        verified=bool(verified),
    )
    db.add(obs)
    db.flush()
    audit.record(
        db,
        action="market.observation.created",
        entity_type="market_price_observation",
        entity_id=obs.id,
        actor=actor,
        after=audit.snapshot(obs),
        ip_address=ip_address,
        request_id=request_id,
    )
    payload = observation_payload(db, obs)
    manager.publish(TOPIC_MARKET, {"type": "market.observation.created", "observation": payload})
    return obs, payload


# --------------------------------------------------------------------------- #
# trend
# --------------------------------------------------------------------------- #
def price_trend(
    db: Session,
    *,
    crop_id: str | None = None,
    crop_name: str | None = None,
    state: str | None = None,
    days: int = 30,
    bucket_hours: int = DEFAULT_TREND_BUCKET_HOURS,
    include_unverified: bool = True,
) -> dict[str, Any]:
    """The real observed series, bucketed, plus the computed change and slope.

    Only buckets that contain observations are emitted: there is no
    interpolation or gap filling, so a ``points`` list of length 1 honestly says
    one bucket was observed. ``change_naira_per_kg``/``change_pct`` compare the
    first and last *observed* buckets, and the regression slope needs at least
    ``MIN_TREND_POINTS`` buckets.

    Documented maths (computed from the stored observations only):

    * ``x_i`` = days between bucket ``i``'s start and the first bucket's start
      (bucket width in days, so an hourly bucket yields fractional days).
    * ``y_i`` = median observed NGN/kg inside bucket ``i``.
    * ``slope_per_day`` = ordinary least squares slope of ``y`` on ``x``
      (``sum((x-xbar)(y-ybar)) / sum((x-xbar)^2)``, via ``numpy.polyfit`` degree 1).
    * ``r2`` = ``1 - SS_res / SS_tot`` against that same fitted line, omitted
      (``None``) when the observed series has no variance.
    * ``direction`` is ``rising`` when the slope exceeds
      ``TREND_FLAT_BAND_NGN_PER_KG`` per day, ``falling`` below its negative,
      ``flat`` inside the band, and ``insufficient_data`` when fewer than
      ``MIN_TREND_POINTS`` buckets were observed.
    """
    crop = resolve_crop(db, crop_id=crop_id, crop_name=crop_name)
    days = max(1, min(int(days), 365))
    bucket_hours = max(1, min(int(bucket_hours), 24 * 7))
    since = _now() - timedelta(days=days)

    verified = loads(db, crop_id=crop.id, state=state, since=since,
                     verified_only=True, limit=MAX_SERIES_ROWS)
    verification = VERIFICATION_VERIFIED if verified else VERIFICATION_MISSING
    series = verified
    if not series and include_unverified:
        series = loads(db, crop_id=crop.id, state=state, since=since, limit=MAX_SERIES_ROWS)
        if series:
            verification = VERIFICATION_UNVERIFIED

    buckets: dict[datetime, list[dict[str, Any]]] = {}
    for point in series:
        if point["price_per_kg"] is None:
            continue
        observed = _aware(datetime.fromisoformat(point["observed_at"]))  # type: ignore[arg-type]
        if observed is None:
            continue
        size = bucket_hours * 3600
        start = datetime.fromtimestamp((int(observed.timestamp()) // size) * size, tz=timezone.utc)
        buckets.setdefault(start, []).append(point)

    points = [
        {
            "bucket_start": _iso(start),
            "price_per_kg": round(float(np.median([p["price_per_kg"] for p in rows])), 2),
            "price_naira": round(float(np.median([p["price_naira"] for p in rows])), 2),
            "samples": len(rows),
            "observation_ids": [p["id"] for p in rows][:MAX_OBSERVATION_IDS],
            "sources": sorted({p["source"] for p in rows}),
            "stale": all(p["stale"] for p in rows),
        }
        for start, rows in sorted(buckets.items())
    ]

    first = points[0] if points else None
    last = points[-1] if points else None
    change: float | None = None
    change_pct: float | None = None
    if first and last and len(points) > 1:
        change = round(last["price_per_kg"] - first["price_per_kg"], 2)
        if first["price_per_kg"]:
            change_pct = round(change / first["price_per_kg"] * 100, 2)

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
        # Vocabulary is the API contract (rising/falling/flat); the band keeps a
        # sub-naira wobble from being reported as a market movement.
        direction = (
            "rising" if slope > TREND_FLAT_BAND_NGN_PER_KG
            else "falling" if slope < -TREND_FLAT_BAND_NGN_PER_KG
            else "flat"
        )
        method = "time_bucket_median_with_linear_fit"

    notes: list[str] = []
    if len(points) < MIN_TREND_POINTS:
        notes.append(
            f"Only {len(points)} observed time bucket(s) in the last {days} days; "
            f"a slope needs at least {MIN_TREND_POINTS}. No points are interpolated."
        )
    if verification != VERIFICATION_VERIFIED:
        notes.append("No verified observation in the window; the series uses unverified rows."
                     if verification == VERIFICATION_UNVERIFIED else
                     "No observation exists in the window; the series is empty.")

    return {
        "crop_id": crop.id,
        "crop_name": crop.name,
        "crop": crop.name,
        "state": state,
        "days": days,
        "bucket_hours": bucket_hours,
        "unit": "kg",
        "currency": CURRENCY,
        "points": points,
        "point_count": len(points),
        "first_observed_price_per_kg": first["price_per_kg"] if first else None,
        "last_observed_price_per_kg": last["price_per_kg"] if last else None,
        "change_naira_per_kg": change,
        "change_pct": change_pct,
        "slope_per_day": slope,
        "r2": r2,
        "direction": direction,
        "method": method,
        "verification": verification,
        "notes": " ".join(notes),
        "provenance": {
            "observation_ids": [p["id"] for p in series][:MAX_OBSERVATION_IDS],
            "sample_size": len(series),
            "sources": sorted({p["source"] for p in series}),
            "latest_observed_at": max((p["observed_at"] for p in series), default=None),
            "verification": verification,
            "window_start": _iso(since),
        },
    }


# --------------------------------------------------------------------------- #
# market comparison
# --------------------------------------------------------------------------- #
def compare_markets(
    db: Session,
    *,
    crop_id: str | None = None,
    crop_name: str | None = None,
    state: str | None = None,
    max_age_hours: int | None = None,
) -> dict[str, Any]:
    """Rank markets for one crop by observed median price (highest first).

    ``best_market`` is the market with the highest observed median NGN/kg (the
    best place for a seller), ``worst_market`` the lowest; the spread is computed
    from those two medians only, never from an assumed price band.
    """
    crop = resolve_crop(db, crop_id=crop_id, crop_name=crop_name)
    rows = loads(db, crop_id=crop.id, state=state, max_age_hours=max_age_hours)

    grouped: dict[str, list[dict[str, Any]]] = {}
    for point in rows:
        grouped.setdefault(point["market_name"], []).append(point)

    markets: list[dict[str, Any]] = []
    for name, points in grouped.items():
        stats = price_stats(points)
        markets.append({
            "market": name,
            "market_name": name,
            "state": points[0]["state"],
            "lga": points[0]["lga"],
            "stats": stats,
            "sample_size": stats["sample_size"],
            "median_price_per_kg": stats["median_price_per_kg"],
            "median_price_naira": stats["median_price_per_kg"],
            "sources": stats["sources"],
            "latest_observed_at": stats["latest_observed_at"],
            "observation_ids": stats["observation_ids"],
            "stale": bool(points) and all(p["stale"] for p in points),
        })
    markets.sort(key=lambda m: (m["median_price_per_kg"] is None, -(m["median_price_per_kg"] or 0.0)))
    for index, market in enumerate(markets, start=1):
        market["rank"] = index

    best = markets[0] if markets else None
    worst = markets[-1] if markets else None
    spread_naira: float | None = None
    spread_pct: float | None = None
    if best and worst and best is not worst and best["median_price_per_kg"] and worst["median_price_per_kg"]:
        spread_naira = round(best["median_price_per_kg"] - worst["median_price_per_kg"], 2)
        spread_pct = round(spread_naira / worst["median_price_per_kg"] * 100, 2)

    all_ids = [point["id"] for point in rows][:MAX_OBSERVATION_IDS]
    return {
        "crop_id": crop.id,
        "crop_name": crop.name,
        "crop": crop.name,
        "state": state,
        "unit": "kg",
        "currency": CURRENCY,
        "markets": markets,
        "market_count": len(markets),
        "best_market": best["market_name"] if best else None,
        "worst_market": worst["market_name"] if worst else None,
        "best_price_per_kg": best["median_price_per_kg"] if best else None,
        "worst_price_per_kg": worst["median_price_per_kg"] if worst else None,
        "spread_naira": spread_naira,
        "spread_pct": spread_pct,
        "sample_size": sum(m["sample_size"] for m in markets),
        "observation_ids": all_ids,
        "provenance": {
            "sources": sorted({source for m in markets for source in m["sources"]}),
            "latest_observed_at": max(
                (m["latest_observed_at"] for m in markets if m["latest_observed_at"]), default=None
            ),
            "observation_ids": all_ids,
            "sample_size": len(rows),
        },
        "disclosure": (
            None if markets else
            "No observation exists for this crop/state, so no market can be ranked."
        ),
    }


# --------------------------------------------------------------------------- #
# recommendation
# --------------------------------------------------------------------------- #
def confidence_label(sample_size: int, age_hours: float | None, spread_pct: float | None) -> tuple[float, str]:
    """Deterministic confidence score + label from sample size, recency, spread.

    score = 0.50 x sample_term + 0.30 x recency_term + 0.20 x spread_term where
      sample_term  = min(sample_size / 6, 1)
      recency_term = max(0, 1 - age_hours / policy_hours)
      spread_term  = max(0, 1 - min(spread_pct, 100) / 50)
    Labels: high >= 0.70, medium >= 0.45, low > 0, otherwise insufficient.
    """
    if sample_size <= 0:
        return 0.0, "insufficient"
    policy = policy_hours()
    sample_term = min(sample_size / 6.0, 1.0)
    recency_term = max(0.0, 1.0 - (age_hours or 0.0) / policy) if policy else 0.0
    spread_term = max(0.0, 1.0 - min(float(spread_pct or 0.0), 100.0) / 50.0)
    score = round(0.50 * sample_term + 0.30 * recency_term + 0.20 * spread_term, 3)
    if score >= 0.70:
        label = "high"
    elif score >= 0.45:
        label = "medium"
    elif score > 0:
        label = "low"
    else:  # pragma: no cover - defensive
        label = "insufficient"
    return score, label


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
    """Recommended price range justified by observation ids and provenance."""
    crop = resolve_crop(db, crop_id=crop_id, crop_name=crop_name)
    if grade and grade.upper() not in QUALITY_GRADES:
        raise ValidationFailed(
            f"Unknown grade '{grade}'", code="invalid_grade", details={"allowed": QUALITY_GRADES}
        )
    factor, factor_source = unit_factor(db, out_unit, crop)
    series = verified_series(db, crop_id=crop.id, state=state, max_age_hours=max_age_hours)
    stats = series["stats"]
    verification = series["verification"]
    policy = policy_hours()
    age_hours = None
    if stats["latest_observed_at"]:
        latest = _aware(datetime.fromisoformat(stats["latest_observed_at"]))
        if latest is not None:
            age_hours = round(max((_now() - latest).total_seconds() / 3600.0, 0.0), 2)
    stale = bool(stats["sample_size"]) and all(p["stale"] for p in series["points"])

    base = {
        "crop_id": crop.id,
        "crop_name": crop.name,
        "crop": crop.name,
        "state": state,
        "grade": grade.upper() if grade else None,
        "quantity_kg": quantity_kg,
        "unit": out_unit,
        "kg_per_unit": factor,
        "unit_factor_source": factor_source,
        "currency": CURRENCY,
        "sample_size": stats["sample_size"],
        "markets": stats["markets"],
        "sources": stats["sources"],
        "latest_observed_at": stats["latest_observed_at"],
        "oldest_observed_at": stats["oldest_observed_at"],
        "observation_ids": stats["observation_ids"],
        "stale_samples": stats["stale_samples"],
        "freshness_policy_hours": policy,
        "provenance": {
            "observation_ids": stats["observation_ids"],
            "sources": stats["sources"],
            "markets": stats["markets"],
            "latest_observed_at": stats["latest_observed_at"],
            "sample_size": stats["sample_size"],
            "verification": verification,
            "method": "median/p25/p75 of observed NGN/kg",
        },
    }

    if not stats["sample_size"] or stats["median_price_per_kg"] is None:
        return {
            **base,
            "recommended_price_per_unit": None,
            "recommended_price_naira": None,
            "range": {"low": None, "high": None},
            "range_naira": {"low": None, "high": None},
            "price_per_kg": None,
            "basis": BASIS_INSUFFICIENT,
            "method": "insufficient_data",
            "confidence": 0.0,
            "confidence_label": "insufficient",
            "is_estimate": True,
            "stale": True,
            "verification": verification,
            "notes": [
                "insufficient verified data: no observation exists for this crop/state, "
                "so no price is recommended rather than a guessed one.",
            ],
        }

    notes: list[str] = []
    grade_factor = 1.0
    if grade:
        grade_factor = GRADE_PRICE_FACTORS.get(grade.upper(), 1.0)
        notes.append(f"{GRADE_FACTOR_SOURCE} applied to grade {grade.upper()} (x{grade_factor:.2f}).")
    quantity_factor, quantity_note = _quantity_factor(quantity_kg)
    if quantity_note:
        notes.append(quantity_note)

    base_kg = float(stats["median_price_per_kg"])
    mid = base_kg * grade_factor * quantity_factor
    low = float(stats["p25_price_per_kg"] if stats["p25_price_per_kg"] is not None else base_kg) \
        * grade_factor * quantity_factor
    high = float(stats["p75_price_per_kg"] if stats["p75_price_per_kg"] is not None else base_kg) \
        * grade_factor * quantity_factor
    if stats["sample_size"] < MIN_SAMPLES_FOR_CONFIDENT_RANGE:
        low *= 0.95
        high *= 1.05
        notes.append(
            f"Fewer than {MIN_SAMPLES_FOR_CONFIDENT_RANGE} observations: the band is widened by +/-5%."
        )
    if stale:
        notes.append("Every observation is older than the freshness policy; treat the range as an estimate.")
    if verification == VERIFICATION_UNVERIFIED:
        notes.append("No verified observation exists; the range uses unverified observations.")
    score, label = confidence_label(
        stats["sample_size"], age_hours, stats["spread_pct"]
    )
    if stale:
        score = round(min(score, 0.45), 3)
        label = "low" if label != "insufficient" else label
        notes.append("Confidence capped because the evidence is stale.")

    return {
        **base,
        "recommended_price_per_unit": round(mid * factor, 2),
        "recommended_price_naira": round(mid * factor, 2),
        "range": {
            "low": round(low * factor, 2),
            "mid": round(mid * factor, 2),
            "high": round(high * factor, 2),
        },
        "range_naira": {
            "low": round(low * factor, 2),
            "mid": round(mid * factor, 2),
            "high": round(high * factor, 2),
        },
        "price_per_kg": round(mid, 2),
        "basis": "observed_median_p25_p75",
        "method": "observed_median_p25_p75_with_platform_rules",
        "confidence": score,
        "confidence_label": label,
        "is_estimate": bool(
            stale or stats["sample_size"] < MIN_SAMPLES_FOR_CONFIDENT_RANGE
            or verification != VERIFICATION_VERIFIED
            or label in {"low", "insufficient"}
        ),
        "stale": stale,
        "verification": verification,
        "notes": notes,
    }


# --------------------------------------------------------------------------- #
# source registry & staleness (aggregated by source)
# --------------------------------------------------------------------------- #
def source_registry(db: Session) -> list[dict[str, Any]]:
    """Every observation source with counts, coverage and freshness."""
    now = _now()
    policy = policy_hours()
    total = int(db.execute(
        select(func.count()).select_from(MarketPriceObservation)
    ).scalar() or 0)
    rows = db.execute(
        select(
            MarketPriceObservation.source,
            func.count(MarketPriceObservation.id),
            func.min(MarketPriceObservation.observed_at),
            func.max(MarketPriceObservation.observed_at),
            func.avg(MarketPriceObservation.confidence),
            func.avg(MarketPriceObservation.verified),
        )
        .group_by(MarketPriceObservation.source)
        .order_by(func.max(MarketPriceObservation.observed_at).desc())
    ).all()

    entries: list[dict[str, Any]] = []
    for source, count, earliest, latest, avg_conf, verified_share in rows:
        crop_names = db.execute(
            select(MarketPriceObservation.crop_name)
            .where(MarketPriceObservation.source == source)
            .distinct()
        ).scalars().all()
        markets = db.execute(
            select(MarketPriceObservation.market_name)
            .where(MarketPriceObservation.source == source)
            .distinct()
        ).scalars().all()
        verified_count = int(db.execute(
            select(func.count()).select_from(MarketPriceObservation).where(
                MarketPriceObservation.source == source,
                MarketPriceObservation.verified.is_(True),
            )
        ).scalar() or 0)
        latest_aware = _aware(latest)
        age_hours = (
            round(max((now - latest_aware).total_seconds() / 3600.0, 0.0), 2)
            if latest_aware else None
        )
        stale_count = int(db.execute(
            select(func.count()).select_from(MarketPriceObservation).where(
                MarketPriceObservation.source == source,
                MarketPriceObservation.observed_at < now - timedelta(hours=policy),
            )
        ).scalar() or 0)
        entries.append({
            "source": source,
            "observations": int(count),
            "share_pct": round(int(count) / total * 100, 2) if total else None,
            "crops": sorted(name for name in crop_names if name),
            "markets": sorted(name for name in markets if name),
            "first_observed_at": _iso(earliest),
            "last_observed_at": _iso(latest),
            "mean_confidence": round(float(avg_conf), 3) if avg_conf is not None else None,
            "verified_observations": verified_count,
            "verified_share": round(float(verified_share), 3) if verified_share is not None else None,
            "stale_observations": stale_count,
            "fresh_observations": int(count) - stale_count,
            "age_hours": age_hours,
            "status": "stale" if age_hours is not None and age_hours > policy else "fresh",
            "policy_hours": policy,
            "provenance": {
                "aggregation": "group by market_price_observations.source",
                "observed_at_range": [_iso(earliest), _iso(latest)],
            },
        })
    return entries


def staleness_report(db: Session, max_age_hours: int | None = None) -> dict[str, Any]:
    """Freshness report aggregated per source, with a per-crop breakdown.

    ``max_age_hours`` is an additional, stricter review threshold; the platform
    policy (``settings.market_data_max_age_hours``) is always reported so the
    caller can see which cutoff was applied.
    """
    now = _now()
    policy = policy_hours()
    threshold = int(max_age_hours or policy)
    cutoff = now - timedelta(hours=threshold)

    source_rows = db.execute(
        select(
            MarketPriceObservation.source,
            func.count(MarketPriceObservation.id),
            func.min(MarketPriceObservation.observed_at),
            func.max(MarketPriceObservation.observed_at),
        ).group_by(MarketPriceObservation.source)
    ).all()

    sources: list[dict[str, Any]] = []
    total = fresh_total = 0
    for source, count, earliest, latest in source_rows:
        total += int(count)
        fresh = int(db.execute(
            select(func.count()).select_from(MarketPriceObservation).where(
                MarketPriceObservation.source == source,
                MarketPriceObservation.observed_at >= cutoff,
            )
        ).scalar() or 0)
        fresh_total += fresh
        latest_aware = _aware(latest)
        age_hours = (
            round(max((now - latest_aware).total_seconds() / 3600.0, 0.0), 2)
            if latest_aware else None
        )
        crop_names = db.execute(
            select(MarketPriceObservation.crop_name)
            .where(MarketPriceObservation.source == source)
            .distinct()
        ).scalars().all()
        sources.append({
            "source": source,
            "observations": int(count),
            "fresh": fresh,
            "stale": int(count) - fresh,
            "last_observed_at": _iso(latest),
            "first_observed_at": _iso(earliest),
            "age_hours": age_hours,
            "status": "fresh" if fresh else "stale",
            "crops": sorted(name for name in crop_names if name),
            "threshold_hours": threshold,
        })
    sources.sort(key=lambda entry: (entry["status"] != "stale", -(entry["observations"] or 0)))

    crops: list[dict[str, Any]] = []
    for crop in db.execute(select(Crop).order_by(Crop.name)).scalars().all():
        crop_total = int(db.execute(
            select(func.count()).select_from(MarketPriceObservation)
            .where(MarketPriceObservation.crop_id == crop.id)
        ).scalar() or 0)
        if not crop_total:
            continue
        crop_fresh = int(db.execute(
            select(func.count()).select_from(MarketPriceObservation).where(
                MarketPriceObservation.crop_id == crop.id,
                MarketPriceObservation.observed_at >= cutoff,
            )
        ).scalar() or 0)
        latest = db.execute(
            select(func.max(MarketPriceObservation.observed_at))
            .where(MarketPriceObservation.crop_id == crop.id)
        ).scalar()
        latest_aware = _aware(latest)
        crops.append({
            "crop_id": crop.id,
            "crop_name": crop.name,
            "crop": crop.name,
            "observations": crop_total,
            "fresh": crop_fresh,
            "stale": crop_total - crop_fresh,
            "last_observed_at": _iso(latest),
            "age_hours": (
                round(max((now - latest_aware).total_seconds() / 3600.0, 0.0), 2)
                if latest_aware else None
            ),
            "status": "fresh" if crop_fresh else "stale",
            "threshold_hours": threshold,
        })
    crops.sort(key=lambda entry: (entry["status"] != "stale", entry["last_observed_at"] or ""))

    return {
        "policy_hours": policy,
        "threshold_hours": threshold,
        "cutoff": _iso(cutoff),
        "checked_at": _iso(now),
        "total_observations": total,
        "fresh_observations": fresh_total,
        "stale_observations": total - fresh_total,
        "stale_pct": round((total - fresh_total) / total * 100, 2) if total else None,
        "sources": sources,
        "crops": crops,
        "crops_with_observations": len(crops),
        "stale_crops": sum(1 for entry in crops if entry["status"] == "stale"),
        "disclosure": (
            "Freshness is computed against settings.market_data_max_age_hours; "
            "a crop with no observation is absent rather than reported fresh."
        ),
    }
