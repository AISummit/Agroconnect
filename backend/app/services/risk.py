"""Risk detection over real platform records.

Rules (each alert carries its rule ids and the evidence payload)
--------------------------------------------------------------
``R-DUP-01 duplicate_listing``          identical crop + quantity + price among live listings
``R-DUP-02 near_duplicate_listing``     same crop/unit, quantity within 5% and price within 3%
``R-ACC-01 new_account_large_quantity`` account younger than 7 days listing an unusually large quantity
``R-CAN-01 repeated_cancellations``     3+ cancelled orders by the same buyer inside 30 days
``R-PRC-01 price_outlier``              asking price per kg deviates >40% from verified observations
``R-SLF-01 self_dealing``               buyer and farmer are the same user (order) / matched pair
``R-PAY-01 payment_failure_pattern``    3+ failed payments for the same buyer inside 30 days
``R-PAY-02 unpaid_order``               order unpaid past the payment window

Wording is deliberately non-accusatory: alerts *flag a signal for review*, they
never declare a user fraudulent. Alerts are deduplicated on
(entity_type, entity_id, risk_type) while an alert is open, so repeated scans
update the evidence instead of duplicating rows.
"""
from __future__ import annotations

import statistics
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.constants import (
    ALERT_DISMISSED,
    ALERT_ESCALATED,
    ALERT_OPEN,
    ALERT_REVIEWED,
    BUYER_ROLES,
    CURRENCY,
    LISTING_SELLABLE,
    ORDER_ACCEPTED,
    ORDER_AWAITING_PAYMENT,
    ORDER_CANCELLED,
    ORDER_DRAFT,
    ORDER_RESERVED,
    PAYMENT_FAILED,
    ROLE_FARMER,
    SELLER_ROLES,
)
from app.core.errors import NotFoundError, ValidationFailed
from app.models import (
    DemandRequest,
    Match,
    Order,
    Payment,
    ProduceListing,
    RiskAlert,
    User,
    utcnow,
)
from app.services import audit, market as market_service
from app.services import units as unit_service

RULE_REGISTRY: list[dict[str, Any]] = [
    {"rule_id": "R-DUP-01", "risk_type": "duplicate_listing",
     "description": "Identical crop, quantity, price and unit among live listings (45-day window)."},
    {"rule_id": "R-DUP-02", "risk_type": "near_duplicate_listing",
     "description": "Same crop and unit with quantity within 5% and price within 3% (45-day window)."},
    {"rule_id": "R-ACC-01", "risk_type": "new_account_large_quantity",
     "description": "Account younger than 7 days listing a quantity above the crop's usual size."},
    {"rule_id": "R-ACC-02", "risk_type": "suspicious_account",
     "description": "Unverified account younger than 7 days with marketplace activity."},
    {"rule_id": "R-CAN-01", "risk_type": "repeated_cancellations",
     "description": "3 or more cancelled orders by the same buyer inside 30 days."},
    {"rule_id": "R-PRC-01", "risk_type": "price_outlier",
     "description": "Asking price per kg deviates more than 40% from verified market observations."},
    {"rule_id": "R-SLF-01", "risk_type": "self_dealing",
     "description": "Buyer and farmer are the same user on an order, or on a persisted match."},
    {"rule_id": "R-PAY-01", "risk_type": "payment_failure_pattern",
     "description": "3 or more failed payments for the same buyer inside 30 days."},
    {"rule_id": "R-PAY-02", "risk_type": "unpaid_order",
     "description": "Order still unpaid 48 hours after creation."},
]
RISK_TYPES = tuple(dict.fromkeys(rule["risk_type"] for rule in RULE_REGISTRY))
REVIEW_STATUSES = (ALERT_REVIEWED, ALERT_DISMISSED, ALERT_ESCALATED)
LEVEL_BANDS: list[tuple[float, str]] = [(0.75, "critical"), (0.55, "high"), (0.35, "medium")]
PRICE_DEVIATION_THRESHOLD = 0.40
MIN_PRICE_SAMPLES = 2
DUPLICATE_WINDOW_DAYS = 45
NEAR_QTY_TOLERANCE = 0.05
NEAR_PRICE_TOLERANCE = 0.03
NEW_ACCOUNT_DAYS = 7
MIN_LARGE_QUANTITY_KG = 1000.0
LARGE_QUANTITY_MULTIPLE = 3.0
CANCELLATION_WINDOW_DAYS = 30
CANCELLATION_MIN_COUNT = 3
PAYMENT_WINDOW_DAYS = 30
PAYMENT_FAILURE_MIN_COUNT = 3
PAYMENT_STALE_HOURS = 48
MAX_SCAN_ROWS = 400
MAX_NEAR_DUPLICATE_FINDINGS = 50
WORDING = (
    "Every alert is a signal flagged for review; none of them states that a user is fraudulent."
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _level(score: float) -> str:
    for threshold, name in LEVEL_BANDS:
        if score >= threshold:
            return name
    return "low"


def _rules_for(risk_type: str) -> list[str]:
    return [rule["rule_id"] for rule in RULE_REGISTRY if rule["risk_type"] == risk_type]


def _recommendation(risk_type: str, level: str, context: str) -> str:
    action = {
        "duplicate_listing": "Ask the owner to confirm whether the duplicate listing is intentional before moderation.",
        "near_duplicate_listing": "Compare the pair and confirm the stock exists before moderation.",
        "new_account_large_quantity": "Verify the account and the stated volume before a high-value commitment.",
        "repeated_cancellations": "Review the cancellation history before accepting further commitments.",
        "price_outlier": "Verify the asking price against the cited observations before promoting the listing.",
        "self_dealing": "Check whether the buyer and seller are the same party before settling the order.",
        "payment_failure_pattern": "Check the failed payment attempts with the buyer before a manual settlement.",
        "unpaid_order": "Check the payment status with the buyer and remind them of the payment window.",
    }.get(risk_type, "Review the evidence attached to this alert.")
    return f"Signal flagged for review ({level}): {action} {context}".strip()


def _finding(*, entity_type: str, entity_id: str, risk_type: str, score: float,
             signals: dict[str, Any], context: str) -> dict[str, Any]:
    payload = {"rule_ids": _rules_for(risk_type), **signals}
    return {
        "entity_type": entity_type,
        "entity_id": entity_id,
        "risk_type": risk_type,
        "score": round(float(score), 4),
        "signals": payload,
        "context": context,
    }


# --------------------------------------------------------------------------- #
# signal collection
# --------------------------------------------------------------------------- #
def _listings(db: Session, limit: int) -> list[ProduceListing]:
    cutoff = _now() - timedelta(days=DUPLICATE_WINDOW_DAYS)
    return list(db.execute(
        select(ProduceListing)
        .where(ProduceListing.created_at >= cutoff)
        .order_by(ProduceListing.created_at.desc())
        .limit(limit)
    ).scalars().all())


def _exact_key(listing: ProduceListing) -> tuple:
    return (
        (listing.crop_name or "").strip().lower(),
        round(float(listing.quantity_kg or 0), 1),
        round(float(listing.unit_price or 0), 2),
        (listing.unit or "kg").lower(),
    )


def _duplicate_findings(listings: list[ProduceListing]) -> list[dict[str, Any]]:
    groups: dict[tuple, list[ProduceListing]] = {}
    for listing in listings:
        if listing.status not in LISTING_SELLABLE:
            continue
        if listing.quantity_kg is None or listing.unit_price is None:
            continue
        groups.setdefault(_exact_key(listing), []).append(listing)

    findings: list[dict[str, Any]] = []
    for key, rows in groups.items():
        if len(rows) < 2:
            continue
        farmers = {row.farmer_id for row in rows}
        base = 0.62 if len(farmers) == 1 else 0.45
        score = min(0.85, base + 0.06 * (len(rows) - 2))
        evidence = [
            {
                "listing_id": row.id,
                "reference": row.reference,
                "farmer_id": row.farmer_id,
                "status": row.status,
                "created_at": row.created_at.isoformat() if row.created_at else None,
                "state": row.state,
                "lga": row.lga,
            }
            for row in rows
        ]
        for row in rows:
            findings.append(_finding(
                entity_type="produce_listing", entity_id=row.id, risk_type="duplicate_listing",
                score=score,
                signals={
                    "crop_name": key[0], "quantity_kg": key[1], "unit_price": key[2], "unit": key[3],
                    "duplicate_count": len(rows), "same_farmer": len(farmers) == 1,
                    "duplicates": evidence,
                    "detection": "identical crop + quantity + price among live listings",
                },
                context=f"{len(rows)} live listings share crop/quantity/price.",
            ))
    return findings


def _near_duplicate_findings(listings: list[ProduceListing]) -> list[dict[str, Any]]:
    live = [
        row for row in listings
        if row.status in LISTING_SELLABLE and row.quantity_kg is not None and row.unit_price is not None
    ]
    groups: dict[tuple[str, str], list[ProduceListing]] = {}
    for row in live:
        groups.setdefault(((row.crop_name or "").strip().lower(), (row.unit or "kg").lower()), []).append(row)

    findings: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for (crop_name, unit), rows in groups.items():
        rows.sort(key=lambda row: row.created_at or _now())
        for index, first in enumerate(rows):
            for second in rows[index + 1:]:
                if _exact_key(first) == _exact_key(second):
                    continue  # exact duplicates are handled by R-DUP-01
                qty_a, qty_b = float(first.quantity_kg or 0), float(second.quantity_kg or 0)
                price_a, price_b = float(first.unit_price or 0), float(second.unit_price or 0)
                if qty_a <= 0 or qty_b <= 0 or price_a <= 0 or price_b <= 0:
                    continue
                qty_delta = abs(qty_a - qty_b) / max(qty_a, qty_b)
                price_delta = abs(price_a - price_b) / max(price_a, price_b)
                if qty_delta > NEAR_QTY_TOLERANCE or price_delta > NEAR_PRICE_TOLERANCE:
                    continue
                same_farmer = first.farmer_id == second.farmer_id
                same_state = bool(first.state and first.state == second.state)
                if not (same_farmer or same_state):
                    continue
                pair = (first.id, second.id)
                if pair in seen:
                    continue
                seen.add(pair)
                score = 0.52 if same_farmer else 0.44
                findings.append(_finding(
                    entity_type="produce_listing", entity_id=second.id, risk_type="near_duplicate_listing",
                    score=score,
                    signals={
                        "crop_name": crop_name, "unit": unit,
                        "listing_id": first.id, "listing_reference": first.reference,
                        "paired_listing_id": second.id, "paired_listing_reference": second.reference,
                        "quantity_kg": round(qty_b, 3), "paired_quantity_kg": round(qty_a, 3),
                        "quantity_delta_pct": round(qty_delta * 100, 2),
                        "unit_price": round(price_b, 2), "paired_unit_price": round(price_a, 2),
                        "price_delta_pct": round(price_delta * 100, 2),
                        "same_farmer": same_farmer, "same_state": same_state,
                        "tolerances": {"quantity_pct": NEAR_QTY_TOLERANCE * 100,
                                       "price_pct": NEAR_PRICE_TOLERANCE * 100},
                        "detection": "same crop/unit with near-identical quantity and price",
                    },
                    context=(
                        f"Listing {second.reference} nearly duplicates {first.reference} "
                        f"({round(qty_delta * 100, 1)}% quantity, {round(price_delta * 100, 1)}% price)."
                    ),
                ))
                if len(findings) >= MAX_NEAR_DUPLICATE_FINDINGS:
                    return findings
    return findings


def _pricing_findings(db: Session, listings: list[ProduceListing]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    cache: dict[tuple[str, str | None], dict[str, Any]] = {}
    for listing in listings:
        if listing.status not in LISTING_SELLABLE or listing.unit_price is None or not listing.crop_id:
            continue
        cache_key = (listing.crop_id, listing.state)
        if cache_key not in cache:
            cache[cache_key] = market_service.verified_series(
                db, crop_id=listing.crop_id, state=listing.state
            )
        series = cache[cache_key]
        stats = series["stats"]
        if not stats["sample_size"] or stats["sample_size"] < MIN_PRICE_SAMPLES:
            continue
        factor, _ = unit_service.kg_per_unit(db, listing.unit or "kg", listing.crop_id, listing.crop_name)
        if not factor:
            continue
        listing_price_kg = float(listing.unit_price) / factor
        median = stats["median_price_per_kg"]
        if not median:
            continue
        deviation = (listing_price_kg - median) / median
        if abs(deviation) < PRICE_DEVIATION_THRESHOLD:
            continue
        score = min(0.9, 0.30 + abs(deviation))
        findings.append(_finding(
            entity_type="produce_listing", entity_id=listing.id, risk_type="price_outlier", score=score,
            signals={
                "listing_price_per_kg": round(listing_price_kg, 2),
                "observed_median_price_per_kg": median,
                "deviation_pct": round(deviation * 100, 2),
                "threshold_pct": PRICE_DEVIATION_THRESHOLD * 100,
                "sample_size": stats["sample_size"],
                "sources": stats["sources"],
                "latest_observed_at": stats["latest_observed_at"],
                "verification": series["verification"],
                "observation_scope": series["source_scope"],
                "detection": "asking price per kg vs observed median price per kg",
            },
            context=(
                f"Asking price is {round(deviation * 100, 1)}% away from the observed median "
                f"({median} NGN/kg, {stats['sample_size']} observations)."
            ),
        ))
    return findings


def _account_findings(db: Session) -> list[dict[str, Any]]:
    cutoff = _now() - timedelta(days=NEW_ACCOUNT_DAYS)
    users = db.execute(
        select(User).where(User.created_at >= cutoff, User.is_verified.is_(False))
    ).scalars().all()
    findings: list[dict[str, Any]] = []
    for user in users:
        if user.role not in set(SELLER_ROLES) | set(BUYER_ROLES) and user.role != ROLE_FARMER:
            continue
        listings = int(db.execute(
            select(func.count()).select_from(ProduceListing).where(ProduceListing.farmer_id == user.id)
        ).scalar() or 0)
        demands = int(db.execute(
            select(func.count()).select_from(DemandRequest).where(DemandRequest.buyer_id == user.id)
        ).scalar() or 0)
        if listings + demands == 0:
            continue
        created = _aware(user.created_at)
        age_days = round((_now() - created).total_seconds() / 86400, 2) if created else None
        score = min(0.7, 0.35 + 0.02 * (listings + demands))
        findings.append(_finding(
            entity_type="user", entity_id=user.id, risk_type="suspicious_account", score=score,
            signals={
                "role": user.role, "is_verified": bool(user.is_verified),
                "verification_status": user.verification_status, "account_age_days": age_days,
                "listings": listings, "demands": demands,
                "detection": "unverified account younger than the trust threshold with marketplace activity",
            },
            context=f"{user.role} with {listings + demands} record(s) and no completed verification.",
        ))
    return findings


def _large_quantity_findings(db: Session, listings: list[ProduceListing]) -> list[dict[str, Any]]:
    cutoff = _now() - timedelta(days=NEW_ACCOUNT_DAYS)
    new_users = db.execute(
        select(User).where(User.created_at >= cutoff, User.role.in_(SELLER_ROLES))
    ).scalars().all()
    sellable = [row for row in listings if row.status in LISTING_SELLABLE]
    findings: list[dict[str, Any]] = []
    for user in new_users:
        created = _aware(user.created_at)
        age_days = round((_now() - created).total_seconds() / 86400, 2) if created else None
        for listing in sellable:
            if listing.farmer_id != user.id:
                continue
            quantity = float(listing.quantity_kg or 0)
            if quantity <= 0:
                continue
            peers = [
                float(other.quantity_kg)
                for other in sellable
                if other.crop_id == listing.crop_id and other.farmer_id != user.id and other.quantity_kg
            ]
            peer_median = round(statistics.median(peers), 3) if len(peers) >= 2 else None
            threshold = max(
                MIN_LARGE_QUANTITY_KG,
                peer_median * LARGE_QUANTITY_MULTIPLE if peer_median else 0.0,
            )
            if quantity < threshold:
                continue
            ratio = quantity / threshold if threshold else 0.0
            findings.append(_finding(
                entity_type="produce_listing", entity_id=listing.id,
                risk_type="new_account_large_quantity",
                score=min(0.85, 0.40 + 0.10 * min(ratio, 4.0)),
                signals={
                    "listing_reference": listing.reference,
                    "farmer_id": user.id,
                    "account_age_days": age_days,
                    "account_created_at": created.isoformat() if created else None,
                    "quantity_kg": round(quantity, 3),
                    "threshold_kg": round(threshold, 3),
                    "peer_median_kg": peer_median,
                    "peer_sample_size": len(peers),
                    "multiple_of_threshold": round(ratio, 2) if threshold else None,
                    "detection": "new account listing a quantity above the crop's usual size",
                },
                context=(
                    f"{quantity:g} kg listed by an account {age_days} day(s) old "
                    f"(review threshold {threshold:g} kg)."
                ),
            ))
    return findings


def _cancellation_findings(db: Session) -> list[dict[str, Any]]:
    cutoff = _now() - timedelta(days=CANCELLATION_WINDOW_DAYS)
    orders = db.execute(
        select(Order).where(
            Order.status == ORDER_CANCELLED,
            or_(Order.cancelled_at >= cutoff, Order.created_at >= cutoff),
        ).limit(MAX_SCAN_ROWS)
    ).scalars().all()
    grouped: dict[str, list[Order]] = {}
    for order in orders:
        grouped.setdefault(order.buyer_id, []).append(order)
    findings: list[dict[str, Any]] = []
    for buyer_id, rows in grouped.items():
        if len(rows) < CANCELLATION_MIN_COUNT:
            continue
        findings.append(_finding(
            entity_type="user", entity_id=buyer_id, risk_type="repeated_cancellations",
            score=min(0.85, 0.35 + 0.08 * len(rows)),
            signals={
                "cancelled_orders": len(rows),
                "window_days": CANCELLATION_WINDOW_DAYS,
                "threshold": CANCELLATION_MIN_COUNT,
                "orders": [
                    {
                        "order_id": row.id,
                        "order_number": row.order_number,
                        "status": row.status,
                        "total_amount": float(row.total_amount or 0),
                        "cancelled_at": row.cancelled_at.isoformat() if row.cancelled_at else None,
                        "cancel_reason": row.cancel_reason,
                    }
                    for row in rows
                ],
                "detection": f"{len(rows)} cancellations inside {CANCELLATION_WINDOW_DAYS} days",
            },
            context=f"Buyer cancelled {len(rows)} orders in the last {CANCELLATION_WINDOW_DAYS} days.",
        ))
    return findings


def _self_dealing_findings(db: Session) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    orders = db.execute(
        select(Order).where(
            Order.buyer_id == Order.farmer_id,
            Order.status.not_in([ORDER_CANCELLED, ORDER_DRAFT]),
        ).limit(MAX_SCAN_ROWS)
    ).scalars().all()
    for order in orders:
        findings.append(_finding(
            entity_type="order", entity_id=order.id, risk_type="self_dealing", score=0.6,
            signals={
                "order_number": order.order_number,
                "buyer_id": order.buyer_id,
                "farmer_id": order.farmer_id,
                "status": order.status,
                "total_amount": float(order.total_amount or 0),
                "currency": order.currency or CURRENCY,
                "detection": "order buyer_id equals farmer_id",
            },
            context=f"Order {order.order_number} has the same user as buyer and farmer.",
        ))
    rows = db.execute(
        select(Match, ProduceListing, DemandRequest)
        .join(ProduceListing, Match.listing_id == ProduceListing.id)
        .join(DemandRequest, Match.demand_id == DemandRequest.id)
        .where(ProduceListing.farmer_id == DemandRequest.buyer_id, Match.status != "rejected")
        .limit(MAX_SCAN_ROWS)
    ).all()
    seen: set[str] = set()
    for match, listing, demand in rows:
        if listing.id in seen:
            continue
        seen.add(listing.id)
        findings.append(_finding(
            entity_type="produce_listing", entity_id=listing.id, risk_type="self_dealing", score=0.5,
            signals={
                "listing_reference": listing.reference,
                "match_id": match.id,
                "demand_reference": demand.reference,
                "match_score": match.score,
                "match_status": match.status,
                "farmer_id": listing.farmer_id,
                "buyer_id": demand.buyer_id,
                "detection": "persisted match where the demand buyer is the listing farmer",
            },
            context=(
                f"Match {match.id} pairs listing {listing.reference} with demand {demand.reference} "
                "owned by the same user."
            ),
        ))
    return findings


def _payment_failure_findings(db: Session) -> list[dict[str, Any]]:
    cutoff = _now() - timedelta(days=PAYMENT_WINDOW_DAYS)
    payments = db.execute(
        select(Payment).where(Payment.status == PAYMENT_FAILED, Payment.created_at >= cutoff)
        .limit(MAX_SCAN_ROWS)
    ).scalars().all()
    if not payments:
        return []
    order_ids = {payment.order_id for payment in payments}
    orders = {
        order.id: order
        for order in db.execute(select(Order).where(Order.id.in_(order_ids))).scalars().all()
    }
    grouped: dict[str, list[Payment]] = {}
    for payment in payments:
        order = orders.get(payment.order_id)
        if order is None:
            continue
        grouped.setdefault(order.buyer_id, []).append(payment)
    findings: list[dict[str, Any]] = []
    for buyer_id, rows in grouped.items():
        if len(rows) < PAYMENT_FAILURE_MIN_COUNT:
            continue
        findings.append(_finding(
            entity_type="user", entity_id=buyer_id, risk_type="payment_failure_pattern",
            score=min(0.8, 0.35 + 0.07 * len(rows)),
            signals={
                "failed_payments": len(rows),
                "window_days": PAYMENT_WINDOW_DAYS,
                "threshold": PAYMENT_FAILURE_MIN_COUNT,
                "payments": [
                    {
                        "payment_id": payment.id,
                        "order_id": payment.order_id,
                        "reference": payment.reference,
                        "amount": float(payment.amount or 0),
                        "failure_reason": payment.failure_reason,
                        "created_at": payment.created_at.isoformat() if payment.created_at else None,
                    }
                    for payment in rows
                ],
                "currency": CURRENCY,
                "detection": f"{len(rows)} failed payment attempts inside {PAYMENT_WINDOW_DAYS} days",
            },
            context=f"Buyer has {len(rows)} failed payment attempts in the last {PAYMENT_WINDOW_DAYS} days.",
        ))
    return findings


def _unpaid_order_findings(db: Session) -> list[dict[str, Any]]:
    cutoff = _now() - timedelta(hours=PAYMENT_STALE_HOURS)
    orders = db.execute(
        select(Order).where(
            Order.status.in_([ORDER_AWAITING_PAYMENT, ORDER_RESERVED, ORDER_ACCEPTED]),
            Order.payment_status == "unpaid",
            Order.created_at <= cutoff,
        ).limit(MAX_SCAN_ROWS)
    ).scalars().all()
    findings: list[dict[str, Any]] = []
    for order in orders:
        created = _aware(order.created_at)
        age_hours = round((_now() - created).total_seconds() / 3600, 2) if created else None
        score = min(0.75, 0.32 + ((age_hours or 0) - PAYMENT_STALE_HOURS) / 240.0)
        findings.append(_finding(
            entity_type="order", entity_id=order.id, risk_type="unpaid_order", score=score,
            signals={
                "order_number": order.order_number, "status": order.status,
                "payment_status": order.payment_status,
                "total_amount": float(order.total_amount or 0), "currency": order.currency or CURRENCY,
                "age_hours_since_creation": age_hours,
                "payment_window_hours": PAYMENT_STALE_HOURS,
                "detection": "order unpaid past the platform payment window",
            },
            context=f"Order {order.order_number} unpaid for {age_hours}h.",
        ))
    return findings


# --------------------------------------------------------------------------- #
# persistence
# --------------------------------------------------------------------------- #
def upsert_alert(
    db: Session,
    *,
    entity_type: str,
    entity_id: str,
    risk_type: str,
    score: float,
    signals: dict[str, Any],
    recommendation: str,
    agent_execution_id: str | None = None,
    is_demo: bool = False,
) -> tuple[RiskAlert, bool]:
    existing = db.execute(
        select(RiskAlert).where(
            RiskAlert.entity_type == entity_type,
            RiskAlert.entity_id == entity_id,
            RiskAlert.risk_type == risk_type,
            RiskAlert.status == ALERT_OPEN,
        )
    ).scalar_one_or_none()
    level = _level(score)
    if existing:
        existing.score = max(float(existing.score or 0), float(score))
        merged = dict(existing.signals or {})
        merged.update(signals)
        existing.signals = merged
        existing.level = _level(existing.score)
        existing.recommendation = recommendation
        existing.agent_execution_id = agent_execution_id or existing.agent_execution_id
        return existing, False
    alert = RiskAlert(
        entity_type=entity_type,
        entity_id=entity_id,
        risk_type=risk_type,
        score=float(score),
        level=level,
        signals=signals,
        recommendation=recommendation,
        status=ALERT_OPEN,
        agent_execution_id=agent_execution_id,
        is_demo=is_demo,
    )
    db.add(alert)
    db.flush()
    return alert, True


def collect_findings(db: Session, *, listings: list[ProduceListing] | None = None,
                     limit: int = MAX_SCAN_ROWS) -> list[dict[str, Any]]:
    listings = listings if listings is not None else _listings(db, limit)
    return [
        *_duplicate_findings(listings),
        *_near_duplicate_findings(listings),
        *_large_quantity_findings(db, listings),
        *_pricing_findings(db, listings),
        *_account_findings(db),
        *_cancellation_findings(db),
        *_self_dealing_findings(db),
        *_payment_failure_findings(db),
        *_unpaid_order_findings(db),
    ]


def scan(
    db: Session,
    *,
    entity_type: str | None = None,
    entity_id: str | None = None,
    limit: int = MAX_SCAN_ROWS,
    actor: User | None = None,
    agent_execution_id: str | None = None,
    ip_address: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    limit = max(10, min(int(limit), MAX_SCAN_ROWS))
    listings = _listings(db, limit)
    findings = collect_findings(db, listings=listings, limit=limit)
    if entity_type:
        findings = [finding for finding in findings if finding["entity_type"] == entity_type]
    if entity_id:
        findings = [finding for finding in findings if finding["entity_id"] == entity_id]

    created = 0
    updated = 0
    alerts: list[dict[str, Any]] = []
    for finding in findings:
        alert, is_new = upsert_alert(
            db,
            entity_type=finding["entity_type"],
            entity_id=finding["entity_id"],
            risk_type=finding["risk_type"],
            score=finding["score"],
            signals=finding["signals"],
            recommendation=_recommendation(finding["risk_type"], _level(finding["score"]), finding["context"]),
            agent_execution_id=agent_execution_id,
        )
        created += int(is_new)
        updated += int(not is_new)
        alerts.append({
            "id": alert.id, "risk_type": alert.risk_type, "rule_ids": finding["signals"].get("rule_ids", []),
            "level": alert.level, "score": alert.score, "entity_type": alert.entity_type,
            "entity_id": alert.entity_id, "created": is_new,
        })
    audit.record(
        db, action="risk.scan.run", entity_type="risk_alert", actor=actor,
        after={"created": created, "updated": updated, "findings": len(findings)},
        ip_address=ip_address, request_id=request_id,
    )
    by_type: dict[str, int] = {}
    for finding in findings:
        by_type[finding["risk_type"]] = by_type.get(finding["risk_type"], 0) + 1
    open_total = int(db.execute(
        select(func.count()).select_from(RiskAlert).where(RiskAlert.status == ALERT_OPEN)
    ).scalar() or 0)
    return {
        "scanned_at": _now().isoformat(),
        "listings_scanned": len(listings),
        "findings": len(findings),
        "created": created,
        "updated": updated,
        "by_risk_type": by_type,
        "open_alerts": open_total,
        "alerts": alerts,
        "thresholds": {
            "price_deviation_pct": PRICE_DEVIATION_THRESHOLD * 100,
            "duplicate_window_days": DUPLICATE_WINDOW_DAYS,
            "near_duplicate_quantity_pct": NEAR_QTY_TOLERANCE * 100,
            "near_duplicate_price_pct": NEAR_PRICE_TOLERANCE * 100,
            "new_account_days": NEW_ACCOUNT_DAYS,
            "large_quantity_min_kg": MIN_LARGE_QUANTITY_KG,
            "large_quantity_multiple": LARGE_QUANTITY_MULTIPLE,
            "cancellation_window_days": CANCELLATION_WINDOW_DAYS,
            "cancellation_min_count": CANCELLATION_MIN_COUNT,
            "payment_window_hours": PAYMENT_STALE_HOURS,
            "payment_failure_window_days": PAYMENT_WINDOW_DAYS,
            "payment_failure_min_count": PAYMENT_FAILURE_MIN_COUNT,
            "min_price_samples": MIN_PRICE_SAMPLES,
        },
        "rules": RULE_REGISTRY,
        "wording": WORDING,
    }


def list_query(*, status: str | None = None, level: str | None = None,
               risk_type: str | None = None, entity_type: str | None = None,
               entity_id: str | None = None):
    stmt = select(RiskAlert)
    if status:
        stmt = stmt.where(RiskAlert.status == status)
    if level:
        stmt = stmt.where(RiskAlert.level == level)
    if risk_type:
        stmt = stmt.where(RiskAlert.risk_type == risk_type)
    if entity_type:
        stmt = stmt.where(RiskAlert.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(RiskAlert.entity_id == entity_id)
    return stmt.order_by(RiskAlert.created_at.desc())


def alert_payload(db: Session, alert: RiskAlert) -> dict[str, Any]:
    reviewed_by = db.get(User, alert.reviewed_by) if alert.reviewed_by else None
    signals = alert.signals or {}
    return {
        "id": alert.id,
        "entity_type": alert.entity_type,
        "entity_id": alert.entity_id,
        "risk_type": alert.risk_type,
        "rule_ids": signals.get("rule_ids") or _rules_for(alert.risk_type),
        "severity": alert.level,
        "score": alert.score,
        "level": alert.level,
        "signals": signals,
        "evidence": signals,
        "recommendation": alert.recommendation,
        "status": alert.status,
        "reviewed_by": alert.reviewed_by,
        "reviewed_by_name": reviewed_by.full_name if reviewed_by else None,
        "reviewed_at": alert.reviewed_at.isoformat() if alert.reviewed_at else None,
        "review_note": alert.review_note,
        "agent_execution_id": alert.agent_execution_id,
        "is_demo": bool(alert.is_demo),
        "created_at": alert.created_at.isoformat() if alert.created_at else None,
    }


def review_alert(
    db: Session,
    alert_id: str,
    *,
    status: str,
    note: str | None,
    actor: User,
    ip_address: str | None = None,
    request_id: str | None = None,
) -> RiskAlert:
    if status not in REVIEW_STATUSES:
        raise ValidationFailed(f"Unknown review status '{status}'",
                               code="invalid_status", details={"allowed": list(REVIEW_STATUSES)})
    alert = db.get(RiskAlert, alert_id)
    if alert is None:
        raise NotFoundError("Risk alert not found", code="risk_alert_not_found")
    before = audit.snapshot(alert)
    alert.status = status
    alert.reviewed_by = actor.id
    alert.reviewed_at = utcnow()
    alert.review_note = note
    db.flush()
    audit.record(db, action=f"risk.alert.{status}", entity_type="risk_alert", entity_id=alert.id,
                 actor=actor, before=before, after=audit.snapshot(alert),
                 ip_address=ip_address, request_id=request_id)
    return alert


def dashboard(db: Session) -> dict[str, Any]:
    def count(*conditions) -> int:
        stmt = select(func.count()).select_from(RiskAlert)
        for condition in conditions:
            stmt = stmt.where(condition)
        return int(db.execute(stmt).scalar() or 0)

    by_level = {
        level: count(RiskAlert.status == ALERT_OPEN, RiskAlert.level == level)
        for level in ("critical", "high", "medium", "low")
    }
    by_type = {
        risk_type: count(RiskAlert.status == ALERT_OPEN, RiskAlert.risk_type == risk_type)
        for risk_type in RISK_TYPES
    }
    today_start = datetime.combine(_now().date(), datetime.min.time(), tzinfo=timezone.utc)
    top = db.execute(
        select(RiskAlert.entity_type, RiskAlert.entity_id, func.count(RiskAlert.id).label("n"))
        .where(RiskAlert.status == ALERT_OPEN)
        .group_by(RiskAlert.entity_type, RiskAlert.entity_id)
        .order_by(func.count(RiskAlert.id).desc())
        .limit(5)
    ).all()
    recent = db.execute(
        select(RiskAlert).order_by(RiskAlert.created_at.desc()).limit(5)
    ).scalars().all()
    return {
        "generated_at": _now().isoformat(),
        "open_alerts": count(RiskAlert.status == ALERT_OPEN),
        "by_level": by_level,
        "by_risk_type": by_type,
        "critical_open": by_level["critical"],
        "high_open": by_level["high"],
        "reviewed_today": count(RiskAlert.status == ALERT_REVIEWED, RiskAlert.reviewed_at >= today_start),
        "dismissed": count(RiskAlert.status == ALERT_DISMISSED),
        "escalated": count(RiskAlert.status == ALERT_ESCALATED),
        "top_entities": [
            {"entity_type": row[0], "entity_id": row[1], "alerts": int(row[2])} for row in top
        ],
        "recent_alerts": [
            {"id": row.id, "risk_type": row.risk_type, "level": row.level,
             "score": row.score, "entity_id": row.entity_id,
             "created_at": row.created_at.isoformat() if row.created_at else None}
            for row in recent
        ],
        "notes": [
            WORDING,
            "Counts are open alerts by level and rule type; a review changes the status but keeps the row.",
        ],
    }
