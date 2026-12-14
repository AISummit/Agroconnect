"""Analytics router: impact metrics, regional supply/demand, marketplace funnel,
role dashboards, metric definitions and persisted impact snapshots.

Every number returned here is an aggregate over real tables. Each impact metric
carries ``value``, ``unit``, ``calculation``, ``source``, ``period``,
``is_estimate`` and ``is_demo`` so the calculation can be reproduced and demo
rows can never be presented as live measurements.

Verified rescued produce is read **only** from ``impact_records`` rows flagged
``verified`` (kinds in :data:`RESCUE_KINDS`); an alert, a forecast or a listing
never inflates it.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.constants import (
    ALL_ROLES,
    BUYER_ROLES,
    DELIVERY_DELIVERED,
    DELIVERY_FAILED,
    DEMAND_OPEN,
    LISTING_SELLABLE,
    MATCH_ACCEPTED,
    ORDER_ACCEPTED,
    ORDER_AWAITING_PAYMENT,
    ORDER_AWAITING_PICKUP,
    ORDER_COMPLETED,
    ORDER_DELIVERED,
    ORDER_DISPUTED,
    ORDER_IN_TRANSIT,
    ORDER_PAID,
    ORDER_RESERVED,
    ROLE_BUYER,
    ROLE_COOPERATIVE_MANAGER,
    ROLE_FARMER,
    ROLE_RESTAURANT,
    ROLE_RETAILER,
    ROLE_STORAGE_PROVIDER,
    ROLE_TRANSPORTER,
    ROLE_WHOLESALER,
    STAFF_ROLES,
    VERIFICATION_VERIFIED,
)
from app.core.config import settings
from app.core.db import get_db
from app.core.deps import client_meta, get_current_user, get_optional_user, require_permissions
from app.core.errors import PermissionDenied, ValidationFailed
from app.models import (
    BuyerProfile,
    Delivery,
    DemandRequest,
    ImpactRecord,
    MarketPriceObservation,
    Match,
    Order,
    ProduceListing,
    Quote,
    StorageProvider,
    Transporter,
    User,
    Vehicle,
    utcnow,
)
from app.schemas.analytics import (
    DEFINITIONS_VERSION,
    ImpactMetric,
    ImpactReportOut,
    ImpactSnapshotOut,
    MarketplaceReportOut,
    MetricDefinitionsOut,
    RegionalReportOut,
    ImpactSnapshotRequest,
)
from app.services import analytics as analytics_service
from app.services import impact as impact_service
from app.services import units as unit_service
from app.services.audit import record as audit_record

router = APIRouter()

DEFAULT_WINDOW_DAYS = 30
#: ImpactRecord kinds that represent delivery-verified rescued produce. ``rescued_produce_kg`` is the
#: legacy/test kind, ``verified_rescued_produce_kg`` a directly written snapshot kind, and
#: ``food_rescue_verified`` the kind written by POST /food-loss/rescue/{order_id}/verify, which only
#: accepts orders already in a delivered/completed state.
RESCUE_KINDS = ("food_rescue_verified", "rescued_produce_kg", "verified_rescued_produce_kg")

#: Orders that were coordinated end-to-end (at least accepted, never cancelled).
COORDINATED_STATUSES = [
    ORDER_ACCEPTED, ORDER_RESERVED, ORDER_AWAITING_PAYMENT, ORDER_PAID,
    ORDER_AWAITING_PICKUP, ORDER_IN_TRANSIT, ORDER_DELIVERED, ORDER_COMPLETED, ORDER_DISPUTED,
]
#: Orders whose money reached the platform (platform transaction value).
SETTLED_STATUSES = [
    ORDER_PAID, ORDER_AWAITING_PICKUP, ORDER_IN_TRANSIT, ORDER_DELIVERED, ORDER_COMPLETED,
]

PERIOD_BASIS = ("rolling window ending today; every query is bounded by period_start..period_end "
                "(inclusive, UTC) against the timestamp named in `calculation`")

#: The metric registry: formula + data source for every returned metric.
METRIC_REGISTRY: dict[str, dict[str, Any]] = {
    key: value
    for key, value in (
        ("registered_farmers", {
            "label": "Registered farmers", "unit": "farmers", "category": "reach", "is_estimate": False,
            "calculation": "COUNT(users) WHERE role='farmer' AND created_at <= period_end",
            "source": "users",
        }),
        ("active_farmers", {
            "label": "Active farmers", "unit": "farmers", "category": "reach", "is_estimate": False,
            "calculation": "COUNT(DISTINCT farmer_id) across produce_listings.created_at, orders.created_at "
                           "and users.last_login_at within the period",
            "source": "produce_listings, orders, users.last_login_at",
        }),
        ("verified_buyers", {
            "label": "Verified buyers", "unit": "buyers", "category": "reach", "is_estimate": False,
            "calculation": "COUNT(buyer_profiles) WHERE verification_status='verified' "
                           "AND users.created_at <= period_end",
            "source": "buyer_profiles, users",
        }),
        ("completed_transactions", {
            "label": "Completed transactions", "unit": "orders", "category": "transactions", "is_estimate": False,
            "calculation": "COUNT(orders) WHERE status='completed' AND completed_at within period",
            "source": "orders.completed_at",
        }),
        ("produce_volume_coordinated_kg", {
            "label": "Produce volume coordinated", "unit": "kg", "category": "transactions", "is_estimate": False,
            "calculation": "SUM(orders.quantity_kg) WHERE status IN ('accepted','reserved','awaiting_payment',"
                           "'paid','awaiting_pickup','in_transit','delivered','completed','disputed') "
                           "AND created_at within period",
            "source": "orders.quantity_kg",
        }),
        ("verified_rescued_produce_kg", {
            "label": "Verified rescued produce", "unit": "kg", "category": "impact", "is_estimate": False,
            "calculation": "SUM(impact_records.value) WHERE kind IN ('food_rescue_verified',"
                           "'rescued_produce_kg','verified_rescued_produce_kg') AND verified = true "
                           "AND period overlaps the window; food_rescue_verified rows are only written by "
                           "the rescue verifier for delivered/completed orders",
            "source": "impact_records (verified rows only; rescue verifier accepts delivered/completed orders)",
        }),
        ("estimated_farmer_income_improvement_ngn", {
            "label": "Estimated farmer income improvement", "unit": "NGN", "category": "impact", "is_estimate": True,
            "calculation": "SUM(MAX(0, achieved_price_per_kg - latest_market_price_per_kg) * quantity_kg) over "
                           "completed orders in the period; achieved = orders.subtotal / orders.quantity_kg, "
                           "baseline = latest market_price_observations.price_per_unit normalised to kg with the "
                           "documented unit factors (crop_units / units)",
            "source": "orders, market_price_observations, units",
        }),
        ("average_matching_time_hours", {
            "label": "Average matching time", "unit": "hours", "category": "matching", "is_estimate": False,
            "calculation": "AVG(matches.created_at - demand_requests.created_at) in hours for matches created "
                           "within the period",
            "source": "matches, demand_requests",
        }),
        ("average_logistics_cost_ngn", {
            "label": "Average logistics cost", "unit": "NGN", "category": "logistics", "is_estimate": False,
            "calculation": "AVG(deliveries.cost) WHERE cost IS NOT NULL AND deliveries.created_at within period",
            "source": "deliveries.cost",
        }),
        ("delivery_success_rate_pct", {
            "label": "Delivery success rate", "unit": "%", "category": "logistics", "is_estimate": False,
            "calculation": "deliveries with status='delivered' / (delivered + failed) * 100, "
                           "deliveries created within the period",
            "source": "deliveries.status",
        }),
        ("platform_transaction_value_ngn", {
            "label": "Platform transaction value", "unit": "NGN", "category": "transactions", "is_estimate": False,
            "calculation": "SUM(orders.total_amount) WHERE status IN ('paid','awaiting_pickup','in_transit',"
                           "'delivered','completed') OR payment_status='paid', created_at within period",
            "source": "orders.total_amount",
        }),
        ("regional_supply_demand_states", {
            "label": "States with supply and demand", "unit": "states", "category": "regional", "is_estimate": False,
            "calculation": "COUNT(states) where listed supply kg > 0 AND open demand kg > 0 "
                           "(see /analytics/impact/regional for the per-state split)",
            "source": "produce_listings, demand_requests",
        }),
    )
}

METRIC_ORDER = list(METRIC_REGISTRY)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _resolve_period(period_start: date | None, period_end: date | None,
                    days: int | None = None) -> tuple[date, date]:
    end = period_end or date.today()
    start = period_start or (end - timedelta(days=(days or DEFAULT_WINDOW_DAYS) - 1))
    if start > end:
        raise ValidationFailed("period_start must be on or before period_end")
    return start, end


def _bounds(start: date, end: date) -> tuple[datetime, datetime]:
    return (
        datetime.combine(start, time.min, tzinfo=timezone.utc),
        datetime.combine(end, time.max, tzinfo=timezone.utc),
    )


def _period_label(start: date, end: date) -> str:
    return f"{start.isoformat()}/{end.isoformat()}"


def _metric(key: str, value: float, start: date, end: date, *, is_demo: bool,
            detail: dict[str, Any] | None = None) -> dict[str, Any]:
    spec = METRIC_REGISTRY[key]
    payload: dict[str, Any] = {
        "key": key,
        "label": spec["label"],
        "value": float(value),
        "unit": spec["unit"],
        "calculation": spec["calculation"],
        "source": spec["source"],
        "period": _period_label(start, end),
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "is_estimate": bool(spec["is_estimate"]),
        "is_demo": bool(is_demo),
        "category": spec["category"],
    }
    if detail is not None:
        payload["detail"] = detail
    return payload


def _count(db: Session, stmt) -> int:
    return int(db.execute(stmt).scalar() or 0)


def _sum(db: Session, stmt) -> float:
    return float(db.execute(stmt).scalar() or 0.0)


def _table_is_demo(db: Session, model, *conditions) -> bool:
    """True when every contributing row still carries the demo flag."""
    if not hasattr(model, "is_demo"):
        # e.g. Delivery has no is_demo column; fall back to the runtime demo mode.
        return bool(settings.demo_mode)
    values = db.execute(select(model.is_demo).where(*conditions).distinct()).scalars().all()
    if not values:
        return bool(settings.demo_mode)
    return all(bool(value) for value in values)


# --------------------------------------------------------------------------- #
# Impact metrics
# --------------------------------------------------------------------------- #
def _compute_metrics(db: Session, start: date, end: date, state: str | None) -> list[dict[str, Any]]:
    start_dt, end_dt = _bounds(start, end)
    listing_state = [ProduceListing.state == state] if state else []

    # 1. registered farmers --------------------------------------------------
    registered_stmt = select(func.count()).select_from(User).where(
        User.role == ROLE_FARMER, User.created_at <= end_dt
    )
    if state:
        registered_stmt = registered_stmt.where(User.state == state)
    registered_farmers = _count(db, registered_stmt)

    # 2. active farmers (listing, order or login activity in the window) -----
    active_ids: set[str] = set()
    active_ids.update(db.execute(
        select(ProduceListing.farmer_id).where(
            ProduceListing.created_at >= start_dt, ProduceListing.created_at <= end_dt, *listing_state
        ).distinct()
    ).scalars().all())
    active_ids.update(db.execute(
        select(Order.farmer_id).where(
            Order.created_at >= start_dt, Order.created_at <= end_dt
        ).distinct()
    ).scalars().all())
    active_ids.update(db.execute(
        select(User.id).where(
            User.role == ROLE_FARMER, User.last_login_at >= start_dt, User.last_login_at <= end_dt
        )
    ).scalars().all())
    if state:
        in_state = set(db.execute(
            select(User.id).where(User.role == ROLE_FARMER, User.state == state)
        ).scalars().all())
        active_ids &= in_state

    # 3. verified buyers -----------------------------------------------------
    verified_buyers_stmt = (
        select(func.count())
        .select_from(BuyerProfile)
        .join(User, User.id == BuyerProfile.user_id)
        .where(BuyerProfile.verification_status == VERIFICATION_VERIFIED, User.created_at <= end_dt)
    )
    if state:
        verified_buyers_stmt = verified_buyers_stmt.where(BuyerProfile.state == state)
    verified_buyers = _count(db, verified_buyers_stmt)

    # 4. completed transactions ---------------------------------------------
    completed_cond = or_(
        and_(Order.completed_at.is_not(None), Order.completed_at >= start_dt, Order.completed_at <= end_dt),
        and_(Order.completed_at.is_(None), Order.created_at >= start_dt, Order.created_at <= end_dt),
    )
    completed_stmt = select(func.count()).select_from(Order).where(
        Order.status == ORDER_COMPLETED, completed_cond
    )
    if state:
        completed_stmt = completed_stmt.where(
            Order.listing_id.in_(select(ProduceListing.id).where(ProduceListing.state == state))
        )
    completed_transactions = _count(db, completed_stmt)

    # 5. coordinated volume --------------------------------------------------
    volume_stmt = select(func.coalesce(func.sum(Order.quantity_kg), 0.0)).select_from(Order).where(
        Order.status.in_(COORDINATED_STATUSES), Order.created_at >= start_dt, Order.created_at <= end_dt
    )
    if state:
        volume_stmt = volume_stmt.where(
            Order.listing_id.in_(select(ProduceListing.id).where(ProduceListing.state == state))
        )
    coordinated_kg = _sum(db, volume_stmt)

    # 6. verified rescued produce (impact_records only) ----------------------
    rescue_rows = db.execute(
        select(ImpactRecord).where(ImpactRecord.kind.in_(RESCUE_KINDS), ImpactRecord.verified.is_(True))
    ).scalars().all()
    rescued_rows: list[ImpactRecord] = []
    for row in rescue_rows:
        if state and row.state not in (None, state):
            continue
        if row.period_start and row.period_end:
            overlaps = row.period_start <= end and row.period_end >= start
        elif row.period_start:
            overlaps = row.period_start <= end
        elif row.period_end:
            overlaps = row.period_end >= start
        else:
            created = row.created_at
            created_date = created.date() if isinstance(created, datetime) else None
            overlaps = bool(created_date and start <= created_date <= end)
        if overlaps:
            rescued_rows.append(row)
    rescued_kg = round(sum(float(row.value or 0) for row in rescued_rows), 3)

    # 7. estimated farmer income improvement ---------------------------------
    order_stmt = select(Order).where(
        Order.status == ORDER_COMPLETED, completed_cond, Order.quantity_kg > 0
    )
    if state:
        order_stmt = order_stmt.where(
            Order.listing_id.in_(select(ProduceListing.id).where(ProduceListing.state == state))
        )
    completed_orders = db.execute(order_stmt).scalars().all()
    baselines: dict[str, float | None] = {}
    improvement = 0.0
    compared = 0
    without_baseline = 0
    for order in completed_orders:
        crop_key = (order.crop_name or "").strip().lower()
        if crop_key not in baselines:
            observation_stmt = select(MarketPriceObservation).where(
                func.lower(MarketPriceObservation.crop_name) == crop_key
            )
            if state:
                observation_stmt = observation_stmt.where(MarketPriceObservation.state == state)
            observation = db.execute(
                observation_stmt.order_by(MarketPriceObservation.observed_at.desc()).limit(1)
            ).scalars().first()
            if observation is None:
                baselines[crop_key] = None
            else:
                factor, _note = unit_service.kg_per_unit(
                    db, observation.unit, crop_id=observation.crop_id, crop_name=observation.crop_name
                )
                baselines[crop_key] = (
                    float(observation.price_per_unit) / float(factor) if factor else None
                )
        baseline_per_kg = baselines[crop_key]
        if baseline_per_kg is None:
            without_baseline += 1
            continue
        achieved_per_kg = float(order.subtotal or 0) / float(order.quantity_kg)
        improvement += max(0.0, achieved_per_kg - baseline_per_kg) * float(order.quantity_kg)
        compared += 1
    income_improvement = round(improvement, 2)

    # 8. average matching time ----------------------------------------------
    matching_rows = db.execute(
        select(Match.created_at, DemandRequest.created_at)
        .join(DemandRequest, DemandRequest.id == Match.demand_id)
        .where(Match.created_at >= start_dt, Match.created_at <= end_dt)
    ).all()
    matching_hours = [
        (matched_at - published_at).total_seconds() / 3600.0
        for matched_at, published_at in matching_rows
        if matched_at and published_at
    ]
    average_matching_hours = round(sum(matching_hours) / len(matching_hours), 2) if matching_hours else 0.0

    # 9. average logistics cost ---------------------------------------------
    logistics_rows = db.execute(
        select(Delivery.cost).where(
            Delivery.cost.is_not(None), Delivery.created_at >= start_dt, Delivery.created_at <= end_dt
        )
    ).scalars().all()
    average_logistics_cost = (
        round(sum(float(cost) for cost in logistics_rows) / len(logistics_rows), 2) if logistics_rows else 0.0
    )

    # 10. delivery success rate ---------------------------------------------
    delivery_status_rows = db.execute(
        select(Delivery.status, func.count())
        .where(Delivery.created_at >= start_dt, Delivery.created_at <= end_dt)
        .group_by(Delivery.status)
    ).all()
    delivery_counts = {status: int(count) for status, count in delivery_status_rows}
    delivered_count = delivery_counts.get(DELIVERY_DELIVERED, 0)
    failed_count = delivery_counts.get(DELIVERY_FAILED, 0)
    settled_deliveries = delivered_count + failed_count
    delivery_success_rate = (
        round(delivered_count / settled_deliveries * 100, 2) if settled_deliveries else 0.0
    )

    # 11. platform transaction value ----------------------------------------
    platform_value_stmt = select(func.coalesce(func.sum(Order.total_amount), 0.0)).select_from(Order).where(
        or_(Order.status.in_(SETTLED_STATUSES), Order.payment_status == "paid"),
        Order.created_at >= start_dt, Order.created_at <= end_dt,
    )
    if state:
        platform_value_stmt = platform_value_stmt.where(
            Order.listing_id.in_(select(ProduceListing.id).where(ProduceListing.state == state))
        )
    platform_value = _sum(db, platform_value_stmt)

    # 12. regional supply/demand -------------------------------------------
    regional_rows = _regional_rows(db, start, end)
    coverage_states = [row for row in regional_rows if row["supply_kg"] > 0 and row["open_demand_kg"] > 0]

    order_demo = _table_is_demo(
        db, Order, Order.created_at >= start_dt, Order.created_at <= end_dt
    )
    listing_demo = _table_is_demo(
        db, ProduceListing, ProduceListing.created_at >= start_dt, ProduceListing.created_at <= end_dt
    )
    delivery_demo = _table_is_demo(
        db, Delivery, Delivery.created_at >= start_dt, Delivery.created_at <= end_dt
    )
    user_demo = bool(settings.demo_mode)

    return [
        _metric("registered_farmers", registered_farmers, start, end, is_demo=user_demo,
                detail={"basis": "user accounts with role 'farmer'"}),
        _metric("active_farmers", len(active_ids), start, end, is_demo=order_demo or user_demo,
                detail={"basis": "listing, order or login activity inside the period"}),
        _metric("verified_buyers", verified_buyers, start, end, is_demo=user_demo,
                detail={"basis": "buyer profile verification_status = 'verified'"}),
        _metric("completed_transactions", completed_transactions, start, end, is_demo=order_demo,
                detail={"basis": "completed_at, falling back to created_at when completed_at is null"}),
        _metric("produce_volume_coordinated_kg", round(coordinated_kg, 3), start, end, is_demo=order_demo,
                detail={"statuses": COORDINATED_STATUSES}),
        _metric("verified_rescued_produce_kg", rescued_kg, start, end,
                is_demo=bool(rescued_rows) and all(bool((row.meta or {}).get("is_demo", False))
                                                   for row in rescued_rows),
                detail={"verified_impact_records": len(rescued_rows),
                        "kinds": list(RESCUE_KINDS),
                        "rule": "impact_records.verified = true only; food_rescue_verified rows require a "
                                "delivered/completed order; alerts and forecasts never count"}),
        _metric("estimated_farmer_income_improvement_ngn", income_improvement, start, end, is_demo=order_demo,
                detail={"method": "achieved price per kg vs latest market baseline per kg, positive premiums only",
                        "orders_compared": compared, "orders_without_baseline": without_baseline,
                        "market_rows_are_demo": True}),
        _metric("average_matching_time_hours", average_matching_hours, start, end, is_demo=order_demo,
                detail={"matches_sampled": len(matching_hours)}),
        _metric("average_logistics_cost_ngn", average_logistics_cost, start, end, is_demo=delivery_demo,
                detail={"deliveries_sampled": len(logistics_rows)}),
        _metric("delivery_success_rate_pct", delivery_success_rate, start, end, is_demo=delivery_demo,
                detail={"delivered": delivered_count, "failed": failed_count,
                        "other": sum(delivery_counts.values()) - settled_deliveries}),
        _metric("platform_transaction_value_ngn", round(platform_value, 2), start, end, is_demo=order_demo,
                detail={"settled_statuses": SETTLED_STATUSES}),
        _metric("regional_supply_demand_states", len(coverage_states), start, end, is_demo=listing_demo,
                detail={"states": [
                    {"state": row["state"], "supply_kg": row["supply_kg"],
                     "open_demand_kg": row["open_demand_kg"], "balance_kg": row["balance_kg"]}
                    for row in coverage_states[:10]
                ]}),
    ]


# --------------------------------------------------------------------------- #
# Regional supply / demand
# --------------------------------------------------------------------------- #
def _regional_rows(db: Session, start: date, end: date) -> list[dict[str, Any]]:
    start_dt, end_dt = _bounds(start, end)
    buckets: dict[str, dict[str, Any]] = {}

    def bucket(name: str | None) -> dict[str, Any]:
        key = (name or "Unspecified").strip() or "Unspecified"
        if key not in buckets:
            buckets[key] = {
                "state": key, "supply_listings": 0, "supply_kg": 0.0,
                "open_demand_requests": 0, "open_demand_kg": 0.0,
                "orders": 0, "completed_orders": 0, "transaction_value_ngn": 0.0,
                "farmers": 0, "verified_buyers": 0, "balance_kg": 0.0, "position": "no_supply",
            }
        return buckets[key]

    for state_name, count, volume in db.execute(
        select(ProduceListing.state, func.count(ProduceListing.id),
               func.coalesce(func.sum(ProduceListing.quantity_kg - ProduceListing.quantity_reserved), 0.0))
        .where(ProduceListing.status.in_(LISTING_SELLABLE))
        .group_by(ProduceListing.state)
    ).all():
        entry = bucket(state_name)
        entry["supply_listings"] = int(count)
        entry["supply_kg"] = round(float(volume or 0), 3)

    for state_name, count, volume in db.execute(
        select(DemandRequest.state, func.count(DemandRequest.id),
               func.coalesce(func.sum(DemandRequest.quantity_kg - DemandRequest.quantity_fulfilled_kg), 0.0))
        .where(DemandRequest.status == DEMAND_OPEN)
        .group_by(DemandRequest.state)
    ).all():
        entry = bucket(state_name)
        entry["open_demand_requests"] = int(count)
        entry["open_demand_kg"] = round(float(volume or 0), 3)

    for state_name, count, value in db.execute(
        select(ProduceListing.state, func.count(Order.id),
               func.coalesce(func.sum(Order.total_amount), 0.0))
        .join(ProduceListing, ProduceListing.id == Order.listing_id)
        .where(Order.created_at >= start_dt, Order.created_at <= end_dt)
        .group_by(ProduceListing.state)
    ).all():
        entry = bucket(state_name)
        entry["orders"] = int(count)
        entry["transaction_value_ngn"] = round(float(value or 0), 2)

    for state_name, count in db.execute(
        select(ProduceListing.state, func.count(Order.id))
        .join(ProduceListing, ProduceListing.id == Order.listing_id)
        .where(Order.status == ORDER_COMPLETED,
               or_(
                   and_(Order.completed_at.is_not(None), Order.completed_at >= start_dt,
                        Order.completed_at <= end_dt),
                   and_(Order.completed_at.is_(None), Order.created_at >= start_dt,
                        Order.created_at <= end_dt),
               ))
        .group_by(ProduceListing.state)
    ).all():
        bucket(state_name)["completed_orders"] = int(count)

    for state_name, count in db.execute(
        select(User.state, func.count(User.id))
        .where(User.role == ROLE_FARMER, User.created_at <= end_dt)
        .group_by(User.state)
    ).all():
        bucket(state_name)["farmers"] = int(count)

    for state_name, count in db.execute(
        select(BuyerProfile.state, func.count(BuyerProfile.id))
        .where(BuyerProfile.verification_status == VERIFICATION_VERIFIED)
        .group_by(BuyerProfile.state)
    ).all():
        bucket(state_name)["verified_buyers"] = int(count)

    rows = []
    for entry in buckets.values():
        balance = round(entry["open_demand_kg"] - entry["supply_kg"], 3)
        entry["balance_kg"] = balance
        if entry["supply_kg"] <= 0:
            entry["position"] = "no_supply"
        elif balance > 0:
            entry["position"] = "short"
        else:
            entry["position"] = "long"
        rows.append(entry)
    rows.sort(key=lambda item: (item["supply_kg"] + item["open_demand_kg"]), reverse=True)
    return rows


# --------------------------------------------------------------------------- #
# Endpoints
# --------------------------------------------------------------------------- #
@router.get("/impact", response_model=ImpactReportOut,
            summary="Impact metrics (public read; each computed from rows with its formula attached)")
def impact(
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
    period_start: date | None = Query(default=None),
    period_end: date | None = Query(default=None),
    days: int | None = Query(default=None, ge=1, le=365),
    state: str | None = Query(default=None, max_length=60),
):
    start, end = _resolve_period(period_start, period_end, days)
    metrics = _compute_metrics(db, start, end, state)
    return ImpactReportOut(
        period_start=start,
        period_end=end,
        period=_period_label(start, end),
        generated_at=utcnow(),
        metrics=[ImpactMetric(**metric) for metric in metrics],
        is_demo=all(metric["is_demo"] for metric in metrics),
        definitions_version=DEFINITIONS_VERSION,
        data_sources=sorted({part.strip() for metric in metrics
                             for part in metric["source"].replace("(", "").split(",")}),
        methodology=PERIOD_BASIS,
    )


@router.get("/impact/regional", response_model=RegionalReportOut,
            summary="Regional supply vs demand grouped by state from real rows")
def impact_regional(
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("analytics:read")),
    period_start: date | None = Query(default=None),
    period_end: date | None = Query(default=None),
    days: int | None = Query(default=None, ge=1, le=365),
):
    start, end = _resolve_period(period_start, period_end, days)
    items = _regional_rows(db, start, end)
    totals = {
        "states": len(items),
        "supply_kg": round(sum(item["supply_kg"] for item in items), 3),
        "open_demand_kg": round(sum(item["open_demand_kg"] for item in items), 3),
        "orders": sum(item["orders"] for item in items),
        "completed_orders": sum(item["completed_orders"] for item in items),
        "transaction_value_ngn": round(sum(item["transaction_value_ngn"] for item in items), 2),
    }
    return RegionalReportOut(
        period_start=start,
        period_end=end,
        items=items,
        totals=totals,
        calculation=("per state: available listed supply kg (sellable listings), open demand kg, orders and "
                     "transaction value created in the period, registered farmers and verified buyers; "
                     "balance_kg = open_demand_kg - supply_kg"),
        sources=["produce_listings", "demand_requests", "orders", "users", "buyer_profiles"],
        is_demo=bool(settings.demo_mode),
    )


@router.get("/marketplace", response_model=MarketplaceReportOut,
            summary="Marketplace funnel: listings, demand, matches, quotes, orders")
def marketplace(
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("analytics:read")),
    days: int = Query(default=DEFAULT_WINDOW_DAYS, ge=1, le=365),
):
    start, end = _resolve_period(None, None, days)
    overview = analytics_service.marketplace_overview(db, days=days)

    def status_counts(model) -> dict[str, int]:
        return {
            str(status): int(count)
            for status, count in db.execute(
                select(model.status, func.count()).group_by(model.status)
            ).all()
        }

    return MarketplaceReportOut(
        period_start=start,
        period_end=end,
        generated_at=utcnow(),
        funnel=overview.get("funnel", {}),
        listing_status_counts=status_counts(ProduceListing),
        demand_status_counts=status_counts(DemandRequest),
        match_status_counts=status_counts(Match),
        quote_status_counts=status_counts(Quote),
        order_status_counts=status_counts(Order),
        top_crops=overview.get("top_crops", []),
        calculation=("funnel stages are COUNT(*) of rows created inside the period; the *_status_counts maps "
                     "are the current table state at request time"),
        sources=["produce_listings", "demand_requests", "matches", "quotes", "orders"],
        is_demo=bool(settings.demo_mode),
    )


DASHBOARD_ROLE_FAMILY = {
    ROLE_FARMER: "farmer", "seller": "farmer",
    ROLE_BUYER: "buyer", ROLE_WHOLESALER: "buyer", ROLE_RETAILER: "buyer", ROLE_RESTAURANT: "buyer",
    ROLE_TRANSPORTER: "transporter",
    ROLE_COOPERATIVE_MANAGER: "cooperative", "cooperative": "cooperative",
    ROLE_STORAGE_PROVIDER: "storage",
    "admin": "admin", ROLE_STORAGE_PROVIDER + "_admin": "admin", "support_officer": "admin",
}

DASHBOARD_ROLES = [
    "farmer", "seller", "buyer", "wholesaler", "retailer", "restaurant", "transporter",
    "cooperative", "cooperative_manager", "storage_provider", "admin", "support_officer",
]


def _storage_dashboard(db: Session, user: User) -> dict[str, Any]:
    provider = db.execute(
        select(StorageProvider).where(StorageProvider.user_id == user.id)
    ).scalars().first()
    if provider is None:
        return {"role": ROLE_STORAGE_PROVIDER, "user_id": user.id, "provider": None,
                "generated_at": utcnow().isoformat(), "note": "No storage provider profile yet"}
    return {
        "role": ROLE_STORAGE_PROVIDER,
        "user_id": user.id,
        "generated_at": utcnow().isoformat(),
        "provider": {
            "id": provider.id, "name": provider.name, "state": provider.state,
            "capacity_kg": float(provider.capacity_kg or 0),
            "available_capacity_kg": float(provider.available_capacity_kg or 0),
            "utilised_pct": round(
                (1 - float(provider.available_capacity_kg or 0) / float(provider.capacity_kg)) * 100, 2
            ) if provider.capacity_kg else 0.0,
            "temperature_controlled": provider.temperature_controlled,
            "price_per_kg_day": float(provider.price_per_kg_day) if provider.price_per_kg_day else None,
            "verified": provider.verified,
        },
        "calculation": "storage_capacity utilisation from storage_providers row of the authenticated user",
    }


@router.get("/dashboard/{role}", summary="Role-appropriate dashboard payload from real queries")
def dashboard(
    role: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    user_id: str | None = Query(default=None, description="Staff only: inspect another user's dashboard"),
):
    if role not in DASHBOARD_ROLES:
        raise ValidationFailed(f"Unknown dashboard role '{role}'", details={"allowed": DASHBOARD_ROLES})
    if user.role not in STAFF_ROLES:
        own_family = DASHBOARD_ROLE_FAMILY.get(user.role)
        requested_family = DASHBOARD_ROLE_FAMILY.get(role)
        if requested_family is not None and requested_family != own_family:
            raise PermissionDenied(
                f"Role '{user.role}' cannot read the '{role}' dashboard",
                code="dashboard_role_mismatch",
                details={"allowed": [key for key, family in DASHBOARD_ROLE_FAMILY.items()
                                     if family == own_family]},
            )
    if DASHBOARD_ROLE_FAMILY.get(role) == "storage":
        payload = _storage_dashboard(db, user)
    else:
        payload = impact_service.role_dashboard(db, actor=user, role=role, user_id=user_id)
    payload["is_demo"] = bool(settings.demo_mode)
    payload["definitions_version"] = DEFINITIONS_VERSION
    return payload


@router.get("/metrics/definitions", response_model=MetricDefinitionsOut,
            summary="Metric registry: formula, source, unit and period for every metric (public read)")
def metric_definitions(
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
):
    items = [
        {
            "key": key,
            "label": METRIC_REGISTRY[key]["label"],
            "unit": METRIC_REGISTRY[key]["unit"],
            "category": METRIC_REGISTRY[key]["category"],
            "calculation": METRIC_REGISTRY[key]["calculation"],
            "source": METRIC_REGISTRY[key]["source"],
            "period": PERIOD_BASIS,
            "is_estimate": bool(METRIC_REGISTRY[key]["is_estimate"]),
            "notes": ("estimate: derived from a market baseline, not a measured payment"
                      if METRIC_REGISTRY[key]["is_estimate"] else "direct aggregate over the stated table"),
        }
        for key in METRIC_ORDER
    ]
    return MetricDefinitionsOut(
        version=DEFINITIONS_VERSION,
        total=len(items),
        items=items,
        note="Every metric is computed from rows; is_estimate=True marks modelled values, is_demo marks seeded data.",
    )


@router.get("/impact/snapshots", summary="Recent persisted impact snapshots")
def impact_snapshots(
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("analytics:read")),
    limit: int = Query(default=50, ge=1, le=200),
):
    return analytics_service.latest_snapshots(db, limit=limit)


@router.post("/impact/snapshot", status_code=201, response_model=ImpactSnapshotOut,
             summary="Persist the computed impact metrics as ImpactRecord snapshots")
def create_snapshot(
    payload: ImpactSnapshotRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("analytics:write")),
):
    start, end = _resolve_period(payload.period_start, payload.period_end)
    unknown = [kind for kind in (payload.kinds or []) if kind not in METRIC_REGISTRY]
    if unknown:
        raise ValidationFailed(f"Unknown metric kind(s): {', '.join(unknown)}",
                              details={"allowed": METRIC_ORDER})
    metrics = _compute_metrics(db, start, end, payload.state)
    selected = [metric for metric in metrics if not payload.kinds or metric["key"] in payload.kinds]

    records: list[ImpactRecord] = []
    for metric in selected:
        record = ImpactRecord(
            kind=f"impact_metric:{metric['key']}",
            value=float(metric["value"] or 0),
            unit=metric["unit"],
            period_start=start,
            period_end=end,
            state=payload.state,
            source=f"analytics.metric:{metric['source']}",
            computation=metric["calculation"],
            is_estimate=metric["is_estimate"],
            verified=not metric["is_estimate"],
            meta={
                "metric_key": metric["key"],
                "label": metric["label"],
                "period": metric["period"],
                "is_demo": metric["is_demo"],
                "definitions_version": DEFINITIONS_VERSION,
                "generated_by": user.id,
            },
        )
        db.add(record)
        records.append(record)
    db.flush()
    audit_record(
        db, action="analytics.impact_snapshot_created", entity_type="impact_record",
        entity_id=records[0].id if records else None, actor=user,
        after={"count": len(records), "period_start": start.isoformat(), "period_end": end.isoformat(),
               "state": payload.state, "keys": [metric["key"] for metric in selected]},
        ip_address=client_meta(request).ip, request_id=client_meta(request).request_id,
    )
    db.commit()

    return ImpactSnapshotOut(
        created=len(records),
        period_start=start,
        period_end=end,
        state=payload.state,
        records=[
            {
                "id": record.id,
                "kind": record.kind,
                "metric_key": metric["key"],
                "value": float(record.value or 0),
                "unit": record.unit or "count",
                "period_start": start,
                "period_end": end,
                "is_estimate": record.is_estimate,
                "verified": record.verified,
            }
            for record, metric in zip(records, selected)
        ],
        generated_at=utcnow(),
        request_id=client_meta(request).request_id,
    )
