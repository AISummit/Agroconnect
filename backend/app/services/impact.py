"""Impact & marketplace analytics computed from real rows.

Every metric returned by :func:`compute_impact` is a dict with
``value, unit, calculation, source, period_start, period_end, is_estimate``.
Nothing is hard-coded: each number comes from a query against orders,
deliveries, listings, demand or market rows, and ``calculation`` states the
exact rule so a reader can recompute it.

Verified rescued produce counts only orders the delivery pipeline confirmed
(``delivered`` / ``completed``); an alert or a forecast never adds to it.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.constants import (
    DELIVERY_DELIVERED,
    DEMAND_OPEN,
    LISTING_SELLABLE,
    ORDER_CANCELLED,
    ORDER_COMPLETED,
    ORDER_DELIVERED,
    ORDER_REFUNDED,
    ORDER_STATUSES,
    ROLE_RETAILER,
    ROLE_WHOLESALER,
    ROLE_BUYER,
    ROLE_RESTAURANT,
    ROLE_FARMER,
    ROLE_COOPERATIVE_MANAGER,
    ROLE_TRANSPORTER,
    ROLE_STORAGE_PROVIDER,
    SELLER_ROLES,
    BUYER_ROLES,
    STAFF_ROLES,
)
from app.models import (
    DemandRequest,
    Dispute,
    Delivery,
    Match,
    Order,
    Payment,
    ProduceListing,
    Quote,
    StorageProvider,
    Transporter,
    User,
    Vehicle,
    utcnow,
)
from app.services import orders as order_service

DEFAULT_WINDOW_DAYS = 30
#: Orders still live for the farmer: everything except the three terminal outcomes.
FARMER_INCOMING_STATUSES = [status for status in ORDER_STATUSES
                            if status not in (ORDER_COMPLETED, ORDER_CANCELLED, ORDER_REFUNDED)]
Metric = dict[str, Any]


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def resolve_period(period_start: date | None, period_end: date | None,
                   days: int | None = None) -> tuple[date, date]:
    end = period_end or date.today()
    start = period_start or (end - timedelta(days=(days or DEFAULT_WINDOW_DAYS) - 1))
    if start > end:
        raise ValueError("period_start must be on or before period_end")
    return start, end


def _bounds(start: date, end: date) -> tuple[datetime, datetime]:
    return (
        datetime(start.year, start.month, start.day, tzinfo=timezone.utc),
        datetime(end.year, end.month, end.day, 23, 59, 59, 999999, tzinfo=timezone.utc),
    )


def _metric(key: str, label: str, value: Any, unit: str, calculation: str, source: str,
            start: date, end: date, *, is_estimate: bool = False, **extra) -> Metric:
    payload: Metric = {
        "key": key,
        "label": label,
        "value": value,
        "unit": unit,
        "calculation": calculation,
        "source": source,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "is_estimate": is_estimate,
        "verified": not is_estimate,
    }
    payload.update(extra)
    return payload


def _scalar(db: Session, stmt) -> float:
    return float(db.execute(stmt).scalar() or 0)


def _order_window(column, start_dt: datetime, end_dt: datetime):
    return column.is_not(None), column >= start_dt, column <= end_dt


# --------------------------------------------------------------------------- #
# Impact metrics
# --------------------------------------------------------------------------- #
def compute_impact(db: Session, *, period_start: date | None = None, period_end: date | None = None,
                   days: int | None = None, state: str | None = None) -> dict:
    start, end = resolve_period(period_start, period_end, days)
    start_dt, end_dt = _bounds(start, end)

    order_filter = []
    if state:
        order_filter.append(
            Order.listing_id.in_(select(ProduceListing.id).where(ProduceListing.state == state))
        )

    delivered_states = (ORDER_DELIVERED, ORDER_COMPLETED)
    rescued_kg = _scalar(
        db,
        select(func.coalesce(func.sum(Order.quantity_kg), 0.0)).select_from(Order).where(
            *order_filter, Order.status.in_(delivered_states), *_order_window(Order.delivered_at, start_dt, end_dt)
        ),
    )
    delivered_orders = int(_scalar(
        db,
        select(func.count()).select_from(Order).where(
            *order_filter, Order.status.in_(delivered_states), *_order_window(Order.delivered_at, start_dt, end_dt)
        ),
    ))
    lost_kg = _scalar(
        db,
        select(func.coalesce(func.sum(Order.quantity_kg), 0.0)).select_from(Order).where(
            *order_filter, Order.status.in_([ORDER_CANCELLED, ORDER_REFUNDED]),
            *_order_window(Order.created_at, start_dt, end_dt)
        ),
    )
    completed_orders = int(_scalar(
        db,
        select(func.count()).select_from(Order).where(
            *order_filter, Order.status == ORDER_COMPLETED, *_order_window(Order.completed_at, start_dt, end_dt)
        ),
    ))
    created_orders = int(_scalar(
        db,
        select(func.count()).select_from(Order).where(
            *order_filter, *_order_window(Order.created_at, start_dt, end_dt)
        ),
    ))
    gmv = _scalar(
        db,
        select(func.coalesce(func.sum(Order.total_amount), 0.0)).select_from(Order).where(
            *order_filter, Order.status.not_in([ORDER_CANCELLED]), *_order_window(Order.created_at, start_dt, end_dt)
        ),
    )
    platform_fees = _scalar(
        db,
        select(func.coalesce(func.sum(Order.platform_fee), 0.0)).select_from(Order).where(
            *order_filter, Order.status.in_(delivered_states), *_order_window(Order.delivered_at, start_dt, end_dt)
        ),
    )
    disputes_open = int(_scalar(
        db,
        select(func.count()).select_from(Dispute).where(
            *([] if not state else [Dispute.order_id.in_(
                select(Order.id).where(
                    Order.listing_id.in_(select(ProduceListing.id).where(ProduceListing.state == state))
                )
            )]),
            Dispute.status.in_(["open", "under_review"]),
        ),
    ))

    farmers_active = db.execute(
        select(func.count(func.distinct(Order.farmer_id))).select_from(Order).where(
            *order_filter, *_order_window(Order.created_at, start_dt, end_dt)
        )
    ).scalar() or 0
    buyers_active = db.execute(
        select(func.count(func.distinct(Order.buyer_id))).select_from(Order).where(
            *order_filter, *_order_window(Order.created_at, start_dt, end_dt)
        )
    ).scalar() or 0

    registered_farmers = int(_scalar(
        db, select(func.count()).select_from(User).where(
            User.role.in_(list(SELLER_ROLES)), User.is_active.is_(True)
        )
    ))
    registered_buyers = int(_scalar(
        db, select(func.count()).select_from(User).where(
            User.role.in_(list(BUYER_ROLES)), User.is_active.is_(True)
        )
    ))

    listing_state_filter = [ProduceListing.state == state] if state else []
    active_listings = int(_scalar(
        db, select(func.count()).select_from(ProduceListing).where(
            *listing_state_filter, ProduceListing.status.in_(LISTING_SELLABLE)
        )
    ))
    listed_supply_kg = _scalar(
        db, select(func.coalesce(func.sum(
            ProduceListing.quantity_kg - ProduceListing.quantity_reserved), 0.0)).select_from(ProduceListing).where(
            *listing_state_filter, ProduceListing.status.in_(LISTING_SELLABLE)
        )
    )
    demand_state_filter = [DemandRequest.state == state] if state else []
    open_demand_kg = _scalar(
        db, select(func.coalesce(func.sum(
            DemandRequest.quantity_kg - DemandRequest.quantity_fulfilled_kg), 0.0)).select_from(DemandRequest).where(
            *demand_state_filter, DemandRequest.status == DEMAND_OPEN
        )
    )

    delivery_rows = db.execute(
        select(Delivery).where(*_order_window(Delivery.delivered_at, start_dt, end_dt),
                               Delivery.status == DELIVERY_DELIVERED)
    ).scalars().all()
    distance_km = round(sum(float(row.distance_km or 0) for row in delivery_rows), 2)
    delivery_hours = [
        (row.delivered_at - row.assigned_at).total_seconds() / 3600.0
        for row in delivery_rows
        if row.delivered_at and row.assigned_at
    ]
    avg_delivery_hours = round(sum(delivery_hours) / len(delivery_hours), 2) if delivery_hours else 0.0
    on_time = [row for row in delivery_rows if row.eta and row.delivered_at and row.delivered_at <= row.eta]
    on_time_pct = round((len(on_time) / len(delivery_rows)) * 100, 2) if delivery_rows else 0.0

    storage_available_kg = _scalar(
        db, select(func.coalesce(func.sum(StorageProvider.available_capacity_kg), 0.0)).select_from(StorageProvider)
    )

    waste_ratio = (rescued_kg / (rescued_kg + lost_kg) * 100) if (rescued_kg + lost_kg) else 0.0

    metrics = [
        _metric("produce_rescued_kg", "Produce rescued (verified)", round(rescued_kg, 3), "kg",
                "SUM(orders.quantity_kg) WHERE status IN ('delivered','completed') "
                "AND delivered_at within period", "orders.delivered_at", start, end),
        _metric("delivered_orders", "Delivered orders", delivered_orders, "count",
                "COUNT(orders) WHERE status IN ('delivered','completed') AND delivered_at within period",
                "orders", start, end),
        _metric("completed_orders", "Completed orders", completed_orders, "count",
                "COUNT(orders) WHERE status='completed' AND completed_at within period", "orders", start, end),
        _metric("orders_created", "Orders created", created_orders, "count",
                "COUNT(orders) WHERE created_at within period", "orders", start, end),
        _metric("gmv_ngn", "Gross transaction value", round(gmv, 2), "NGN",
                "SUM(orders.total_amount) WHERE status <> 'cancelled' AND created_at within period",
                "orders.total_amount", start, end),
        _metric("platform_fee_ngn", "Platform coordination fees", round(platform_fees, 2), "NGN",
                "SUM(orders.platform_fee) WHERE status IN ('delivered','completed') AND delivered_at within period",
                "orders.platform_fee", start, end),
        _metric("average_order_value_ngn", "Average order value",
                round(gmv / created_orders, 2) if created_orders else 0.0, "NGN",
                "gmv_ngn / orders_created", "orders", start, end, is_estimate=(created_orders == 0)),
        _metric("produce_lost_kg", "Produce lost to cancellation", round(lost_kg, 3), "kg",
                "SUM(orders.quantity_kg) WHERE status IN ('cancelled','refunded') AND created_at within period",
                "orders", start, end),
        _metric("waste_reduction_pct", "Waste avoided (rescued share)", round(waste_ratio, 2), "%",
                "produce_rescued_kg / (produce_rescued_kg + produce_lost_kg) * 100", "orders", start, end,
                is_estimate=True,
                note="Estimate: compares delivered volume with cancelled/refunded volume for the same period."),
        _metric("farmers_active", "Farmers transacting", int(farmers_active), "count",
                "COUNT(DISTINCT orders.farmer_id) WHERE created_at within period", "orders", start, end),
        _metric("farmers_registered", "Registered farmers", registered_farmers, "count",
                "COUNT(users) WHERE role IN ('farmer','cooperative_manager') AND is_active", "users",
                start, end),
        _metric("buyers_active", "Buyers transacting", int(buyers_active), "count",
                "COUNT(DISTINCT orders.buyer_id) WHERE created_at within period", "orders", start, end),
        _metric("buyers_registered", "Registered buyers", registered_buyers, "count",
                "COUNT(users) WHERE role IN buyer roles AND is_active", "users", start, end),
        _metric("active_listings", "Active listings", active_listings, "count",
                "COUNT(listings) WHERE status IN ('active','partially_reserved')", "produce_listings",
                start, end),
        _metric("listed_supply_kg", "Available listed supply", round(listed_supply_kg, 3), "kg",
                "SUM(listing.quantity_kg - listing.quantity_reserved) WHERE status IN ('active','partially_reserved')",
                "produce_listings", start, end),
        _metric("open_demand_kg", "Open demand", round(open_demand_kg, 3), "kg",
                "SUM(demand.quantity_kg - demand.quantity_fulfilled_kg) WHERE status='open'",
                "demand_requests", start, end),
        _metric("logistics_distance_km", " kilometres driven on delivered trips", distance_km, "km",
                "SUM(deliveries.distance_km) WHERE deliveries.status='delivered' AND delivered_at within period",
                "deliveries", start, end, is_estimate=True,
                note="Distance uses the documented road-factor estimate (haversine x 1.28)."),
        _metric("average_delivery_hours", "Average delivery duration", avg_delivery_hours, "hours",
                "AVG(deliveries.delivered_at - deliveries.assigned_at) for delivered trips in period",
                "deliveries", start, end),
        _metric("on_time_delivery_pct", "On-time deliveries", on_time_pct, "%",
                "deliveries delivered on or before eta / delivered deliveries * 100", "deliveries", start, end),
        _metric("open_disputes", "Open disputes", disputes_open, "count",
                "COUNT(disputes) WHERE status IN ('open','under_review')", "disputes", start, end),
        _metric("storage_capacity_available_kg", "Cold-storage capacity available",
                round(storage_available_kg, 3), "kg",
                "SUM(storage_providers.available_capacity_kg)", "storage_providers", start, end),
    ]

    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "state": state,
        "generated_at": utcnow().isoformat(),
        "currency": "NGN",
        "metrics": metrics,
        "definitions_version": "impact-v1.0",
        "data_sources": ["orders", "order_items", "deliveries", "disputes", "produce_listings",
                         "demand_requests", "users", "storage_providers"],
        "rescue_rule": "Only delivery-confirmed orders (delivered/completed) count as rescued produce; "
                       "alerts and forecasts never contribute.",
    }


# --------------------------------------------------------------------------- #
# Regional supply / demand
# --------------------------------------------------------------------------- #
def regional_breakdown(db: Session, *, start: date | None = None, end: date | None = None) -> list[dict]:
    start, end = resolve_period(start, end)
    start_dt, end_dt = _bounds(start, end)

    supply_rows = db.execute(
        select(ProduceListing.state, func.count(ProduceListing.id),
               func.coalesce(func.sum(ProduceListing.quantity_kg - ProduceListing.quantity_reserved), 0.0))
        .where(ProduceListing.status.in_(LISTING_SELLABLE))
        .group_by(ProduceListing.state)
    ).all()
    demand_rows = db.execute(
        select(DemandRequest.state, func.count(DemandRequest.id),
               func.coalesce(func.sum(DemandRequest.quantity_kg - DemandRequest.quantity_fulfilled_kg), 0.0))
        .where(DemandRequest.status == DEMAND_OPEN)
        .group_by(DemandRequest.state)
    ).all()
    order_rows = db.execute(
        select(ProduceListing.state, func.count(Order.id),
               func.coalesce(func.sum(Order.total_amount), 0.0),
               func.coalesce(func.sum(Order.quantity_kg), 0.0))
        .join(ProduceListing, ProduceListing.id == Order.listing_id)
        .where(Order.created_at >= start_dt, Order.created_at <= end_dt)
        .group_by(ProduceListing.state)
    ).all()
    rescued_rows = db.execute(
        select(ProduceListing.state, func.coalesce(func.sum(Order.quantity_kg), 0.0))
        .join(ProduceListing, ProduceListing.id == Order.listing_id)
        .where(Order.status.in_([ORDER_DELIVERED, ORDER_COMPLETED]),
               Order.delivered_at >= start_dt, Order.delivered_at <= end_dt)
        .group_by(ProduceListing.state)
    ).all()

    states: dict[str, dict] = {}

    def bucket(state_name: str | None) -> dict:
        key = state_name or "Unspecified"
        if key not in states:
            states[key] = {
                "state": key,
                "supply": {"active_listings": 0, "available_kg": 0.0},
                "demand": {"open_requests": 0, "requested_kg": 0.0},
                "activity": {"orders": 0, "gmv_ngn": 0.0, "volume_kg": 0.0, "rescued_kg": 0.0},
            }
        return states[key]

    for state_name, count, volume in supply_rows:
        entry = bucket(state_name)
        entry["supply"]["active_listings"] = int(count)
        entry["supply"]["available_kg"] = round(float(volume or 0), 3)
    for state_name, count, volume in demand_rows:
        entry = bucket(state_name)
        entry["demand"]["open_requests"] = int(count)
        entry["demand"]["requested_kg"] = round(float(volume or 0), 3)
    for state_name, count, gmv, volume in order_rows:
        entry = bucket(state_name)
        entry["activity"]["orders"] = int(count)
        entry["activity"]["gmv_ngn"] = round(float(gmv or 0), 2)
        entry["activity"]["volume_kg"] = round(float(volume or 0), 3)
    for state_name, volume in rescued_rows:
        entry = bucket(state_name)
        entry["activity"]["rescued_kg"] = round(float(volume or 0), 3)

    for entry in states.values():
        supply_kg = entry["supply"]["available_kg"]
        demand_kg = entry["demand"]["requested_kg"]
        entry["balance"] = {
            "ratio_demand_to_supply": round(demand_kg / supply_kg, 3) if supply_kg else None,
            "position": "short" if supply_kg and demand_kg > supply_kg else (
                "long" if supply_kg else "no_supply"),
            "calculation": "open demand kg / available listed supply kg",
        }
    return sorted(states.values(), key=lambda item: item["activity"]["gmv_ngn"], reverse=True)


# --------------------------------------------------------------------------- #
# Marketplace funnel
# --------------------------------------------------------------------------- #
def marketplace_funnel(db: Session, *, start: date | None = None, end: date | None = None) -> dict:
    start, end = resolve_period(start, end)
    start_dt, end_dt = _bounds(start, end)

    def count(model, *conditions) -> int:
        return int(db.execute(select(func.count()).select_from(model).where(*conditions)).scalar() or 0)

    window = lambda column: (column >= start_dt, column <= end_dt)  # noqa: E731

    listings = count(ProduceListing, *window(ProduceListing.created_at))
    listings_active = count(ProduceListing, *window(ProduceListing.created_at),
                            ProduceListing.status.in_(LISTING_SELLABLE))
    demands = count(DemandRequest, *window(DemandRequest.created_at))
    matches = count(Match, *window(Match.created_at))
    quotes = count(Quote, *window(Quote.created_at))
    orders = count(Order, *window(Order.created_at))
    orders_paid = count(Order, Order.paid_at.is_not(None), *window(Order.paid_at))
    orders_delivered = count(Order, Order.status.in_([ORDER_DELIVERED, ORDER_COMPLETED]),
                             *window(Order.delivered_at))
    orders_completed = count(Order, Order.status == ORDER_COMPLETED, *window(Order.completed_at))
    orders_cancelled = count(Order, Order.status == ORDER_CANCELLED, *window(Order.cancelled_at))

    def rate(numerator: int, denominator: int) -> float | None:
        return round((numerator / denominator) * 100, 2) if denominator else None

    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "stages": [
            {"stage": "listings_created", "count": listings},
            {"stage": "listings_active", "count": listings_active},
            {"stage": "demand_requests", "count": demands},
            {"stage": "matches_generated", "count": matches},
            {"stage": "quotes", "count": quotes},
            {"stage": "orders_created", "count": orders},
            {"stage": "orders_paid", "count": orders_paid},
            {"stage": "orders_delivered", "count": orders_delivered},
            {"stage": "orders_completed", "count": orders_completed},
            {"stage": "orders_cancelled", "count": orders_cancelled},
        ],
        "conversion": {
            "listing_to_order_pct": rate(orders, listings),
            "order_to_paid_pct": rate(orders_paid, orders),
            "paid_to_delivered_pct": rate(orders_delivered, orders_paid),
            "delivered_to_completed_pct": rate(orders_completed, orders_delivered),
            "cancellation_pct": rate(orders_cancelled, orders),
        },
        "calculation": "each stage is COUNT(*) over the source table filtered by the period window; "
                       "conversions are stage_n / stage_(n-1) * 100",
        "sources": ["produce_listings", "demand_requests", "matches", "quotes", "orders"],
    }


# --------------------------------------------------------------------------- #
# Role dashboards
# --------------------------------------------------------------------------- #
def _user_or_self(user_id: str | None, actor: User) -> str:
    if not user_id:
        return actor.id
    if user_id != actor.id and actor.role not in STAFF_ROLES and actor.role != ROLE_COOPERATIVE_MANAGER:
        return actor.id
    return user_id


def farmer_dashboard(db: Session, *, user: User) -> dict:
    now = utcnow()
    start = now - timedelta(days=30)
    listings_total = int(db.execute(
        select(func.count()).select_from(ProduceListing).where(ProduceListing.farmer_id == user.id)
    ).scalar() or 0)
    listings_active = int(db.execute(
        select(func.count()).select_from(ProduceListing).where(
            ProduceListing.farmer_id == user.id, ProduceListing.status.in_(LISTING_SELLABLE))
    ).scalar() or 0)
    orders = db.execute(
        select(Order.status, func.count(Order.id), func.coalesce(func.sum(Order.total_amount), 0.0),
               func.coalesce(func.sum(Order.subtotal), 0.0))
        .where(Order.farmer_id == user.id)
        .group_by(Order.status)
    ).all()
    completed = next((row for row in orders if row[0] == ORDER_COMPLETED), None)
    # "Incoming" is every order the farmer still has to fulfil or is fulfilling (draft through
    # delivered/disputed); completed, cancelled and refunded orders are no longer incoming.
    incoming = sum(int(row[1]) for row in orders if row[0] in FARMER_INCOMING_STATUSES)
    pipelines = [
        {"status": status, "count": int(count), "total_amount": round(float(total or 0), 2),
         "produce_value": round(float(subtotal or 0), 2)}
        for status, count, total, subtotal in orders
    ]
    quotes_open = int(db.execute(
        select(func.count()).select_from(Quote).where(
            Quote.farmer_id == user.id, Quote.status.in_(["draft", "sent", "countered"]))
    ).scalar() or 0)
    volume = float(db.execute(
        select(func.coalesce(func.sum(Order.quantity_kg), 0.0)).select_from(Order).where(
            Order.farmer_id == user.id, Order.status.in_([ORDER_DELIVERED, ORDER_COMPLETED]))
    ).scalar() or 0)
    recent = int(db.execute(
        select(func.count()).select_from(Order).where(Order.farmer_id == user.id, Order.created_at >= start)
    ).scalar() or 0)
    return {
        "role": "farmer",
        "user_id": user.id,
        "generated_at": now.isoformat(),
        "listings": {"total": listings_total, "active": listings_active},
        "orders": {"incoming": incoming, "incoming_statuses": FARMER_INCOMING_STATUSES,
                   "by_status": pipelines,
                   "completed": int(completed[1]) if completed else 0,
                   "orders_last_30_days": recent},
        "revenue_ngn": {
            "completed_produce_value": round(float(completed[3] or 0), 2) if completed else 0.0,
            "completed_order_value": round(float(completed[2] or 0), 2) if completed else 0.0,
            "calculation": "SUM(orders.subtotal) for completed orders (produce value, excludes fees)",
        },
        "volume_kg_delivered": round(volume, 3),
        "open_quotes": quotes_open,
        "period_start": start.date().isoformat(),
        "period_end": now.date().isoformat(),
    }


def buyer_dashboard(db: Session, *, user: User) -> dict:
    now = utcnow()
    start = now - timedelta(days=30)
    demand_open = int(db.execute(
        select(func.count()).select_from(DemandRequest).where(
            DemandRequest.buyer_id == user.id, DemandRequest.status == DEMAND_OPEN)
    ).scalar() or 0)
    demand_kg = float(db.execute(
        select(func.coalesce(func.sum(DemandRequest.quantity_kg - DemandRequest.quantity_fulfilled_kg), 0.0))
        .select_from(DemandRequest).where(
            DemandRequest.buyer_id == user.id, DemandRequest.status == DEMAND_OPEN)
    ).scalar() or 0)
    rows = db.execute(
        select(Order.status, func.count(Order.id), func.coalesce(func.sum(Order.total_amount), 0.0))
        .where(Order.buyer_id == user.id).group_by(Order.status)
    ).all()
    paid_states = ("paid", "awaiting_pickup", "in_transit", "delivered", "completed")
    spend = round(sum(float(total or 0) for status, _count, total in rows if status in paid_states), 2)
    disputes = int(db.execute(
        select(func.count()).select_from(Dispute).where(Dispute.raised_by == user.id,
                                                       Dispute.status.in_(["open", "under_review"]))
    ).scalar() or 0)
    return {
        "role": "buyer",
        "user_id": user.id,
        "generated_at": now.isoformat(),
        "demand": {"open_requests": demand_open, "open_kg": round(demand_kg, 3)},
        "orders": {
            "total": sum(int(count) for _status, count, _total in rows),
            "by_status": [{"status": status, "count": int(count), "total_amount": round(float(total or 0), 2)}
                          for status, count, total in rows],
            "orders_last_30_days": int(db.execute(
                select(func.count()).select_from(Order).where(
                    Order.buyer_id == user.id, Order.created_at >= start)
            ).scalar() or 0),
        },
        "spend_ngn": spend,
        "open_disputes": disputes,
        "period_start": start.date().isoformat(),
        "period_end": now.date().isoformat(),
    }


def transporter_dashboard(db: Session, *, user: User) -> dict:
    from app.models import Transporter

    transporter = db.execute(select(Transporter).where(Transporter.user_id == user.id)).scalar_one_or_none()
    now = utcnow()
    start = now - timedelta(days=30)
    if transporter is None:
        return {"role": "transporter", "user_id": user.id, "transporter": None,
                "generated_at": now.isoformat(), "note": "No transporter profile yet"}
    vehicles = db.execute(
        select(func.count()).select_from(Vehicle).where(Vehicle.transporter_id == transporter.id)
    ).scalar() or 0
    deliveries = db.execute(
        select(Delivery.status, func.count(Delivery.id),
               func.coalesce(func.sum(Delivery.cost), 0.0),
               func.coalesce(func.sum(Delivery.distance_km), 0.0))
        .where(Delivery.transporter_id == transporter.id)
        .group_by(Delivery.status)
    ).all()
    delivered = next((row for row in deliveries if row[0] == DELIVERY_DELIVERED), None)
    return {
        "role": "transporter",
        "user_id": user.id,
        "transporter": {"id": transporter.id, "company_name": transporter.company_name,
                        "rating": transporter.rating,
                        "verification_status": transporter.verification_status},
        "generated_at": now.isoformat(),
        "vehicles": int(vehicles),
        "deliveries": [
            {"status": status, "count": int(count), "cost_ngn": round(float(cost or 0), 2),
             "distance_km": round(float(distance or 0), 2)}
            for status, count, cost, distance in deliveries
        ],
        "delivered_trips": int(delivered[1]) if delivered else 0,
        "revenue_ngn": round(float(delivered[2] or 0), 2) if delivered else 0.0,
        "delivered_km": round(float(delivered[3] or 0), 2) if delivered else 0.0,
        "period_start": start.date().isoformat(),
        "period_end": now.date().isoformat(),
    }


def cooperative_dashboard(db: Session, *, user: User) -> dict:
    from app.models import Cooperative, FarmerProfile

    cooperative = db.execute(select(Cooperative).where(Cooperative.manager_id == user.id)).scalar_one_or_none()
    if cooperative is None:
        return {"role": "cooperative", "user_role": user.role, "user_id": user.id, "cooperative": None,
                "generated_at": utcnow().isoformat(), "note": "No cooperative is linked to this manager"}
    farmer_ids = select(FarmerProfile.user_id).where(FarmerProfile.cooperative_id == cooperative.id)
    farmers = int(db.execute(select(func.count()).select_from(FarmerProfile).where(
        FarmerProfile.cooperative_id == cooperative.id)).scalar() or 0)
    listings = int(db.execute(select(func.count()).select_from(ProduceListing).where(
        ProduceListing.farmer_id.in_(farmer_ids))).scalar() or 0)
    active = int(db.execute(select(func.count()).select_from(ProduceListing).where(
        ProduceListing.farmer_id.in_(farmer_ids), ProduceListing.status.in_(LISTING_SELLABLE))).scalar() or 0)
    orders = db.execute(
        select(func.count(Order.id), func.coalesce(func.sum(Order.total_amount), 0.0),
               func.coalesce(func.sum(Order.quantity_kg), 0.0))
        .where(Order.farmer_id.in_(farmer_ids), Order.status.in_([ORDER_DELIVERED, ORDER_COMPLETED]))
    ).one()
    return {
        "role": "cooperative",
        "user_role": user.role,
        "user_id": user.id,
        "cooperative": {"id": cooperative.id, "name": cooperative.name, "member_count": cooperative.member_count,
                        "verified": cooperative.is_verified},
        "generated_at": utcnow().isoformat(),
        "farmers": farmers,
        "listings": {"total": listings, "active": active},
        "completed_orders": int(orders[0] or 0),
        "completed_value_ngn": round(float(orders[1] or 0), 2),
        "completed_volume_kg": round(float(orders[2] or 0), 3),
    }


def admin_dashboard(db: Session, *, user: User) -> dict:
    from app.models import AgentExecution, AiTask

    start, end = resolve_period(None, None)
    impact = compute_impact(db, period_start=start, period_end=end)
    counts = {
        "users": int(_scalar(db, select(func.count()).select_from(User))),
        "orders": int(_scalar(db, select(func.count()).select_from(Order))),
        "listings": int(_scalar(db, select(func.count()).select_from(ProduceListing))),
        "payments": int(_scalar(db, select(func.count()).select_from(Payment))),
        "disputes": int(_scalar(db, select(func.count()).select_from(Dispute))),
    }
    agent_failures = int(_scalar(
        db, select(func.count()).select_from(AgentExecution).where(AgentExecution.status == "failed")
    ))
    ai_tasks = int(_scalar(db, select(func.count()).select_from(AiTask)))
    return {
        "role": "admin",
        "user_id": user.id,
        "generated_at": utcnow().isoformat(),
        "counts": counts,
        # Platform-wide totals under an explicit namespace (same numbers as ``counts``).
        "platform": counts,
        "agent_failures": agent_failures,
        "ai_tasks": ai_tasks,
        "impact_metrics": [m for m in impact["metrics"] if m["key"] in
                           {"produce_rescued_kg", "gmv_ngn", "open_disputes", "delivered_orders"}],
        "order_status_breakdown": [
            {"status": status, "count": int(count)}
            for status, count in db.execute(
                select(Order.status, func.count(Order.id)).group_by(Order.status)
            ).all()
        ],
    }


ROLE_DASHBOARDS = {
    "farmer": farmer_dashboard,
    "seller": farmer_dashboard,
    "buyer": buyer_dashboard,
    "wholesaler": buyer_dashboard,
    "retailer": buyer_dashboard,
    "restaurant": buyer_dashboard,
    "transporter": transporter_dashboard,
    "cooperative": cooperative_dashboard,
    "cooperative_manager": cooperative_dashboard,
    "admin": admin_dashboard,
    "support_officer": admin_dashboard,
}


def role_dashboard(db: Session, *, actor: User, role: str | None = None, user_id: str | None = None) -> dict:
    resolved_role = role or actor.role
    handler = ROLE_DASHBOARDS.get(resolved_role)
    if handler is None:
        handler = ROLE_DASHBOARDS.get(actor.role, buyer_dashboard)
    target_id = _user_or_self(user_id, actor)
    if target_id != actor.id:
        target = db.get(User, target_id)
        if target is None:
            target = actor
        # Staff may inspect another user's dashboard using that user's role.
        if handler in (farmer_dashboard, buyer_dashboard, transporter_dashboard) and target.role:
            mapped = ROLE_DASHBOARDS.get(target.role)
            if mapped is not None:
                handler = mapped
        actor_for_handler = target
    else:
        actor_for_handler = actor
    payload = handler(db, user=actor_for_handler)
    payload["requested_role"] = resolved_role
    payload["scope"] = "self" if target_id == actor.id else "other_user"
    return payload


# --------------------------------------------------------------------------- #
# Metric definitions & persistence
# --------------------------------------------------------------------------- #
def metric_definitions() -> list[dict]:
    start, end = resolve_period(None, None)
    sample = compute_impact.__doc__ or ""
    definitions = [
        ("produce_rescued_kg", "kg", "SUM(orders.quantity_kg) for delivered/completed orders",
         "orders", False),
        ("delivered_orders", "count", "COUNT(orders) delivered in the period", "orders", False),
        ("completed_orders", "count", "COUNT(orders) completed in the period", "orders", False),
        ("orders_created", "count", "COUNT(orders) created in the period", "orders", False),
        ("gmv_ngn", "NGN", "SUM(orders.total_amount) for non-cancelled orders", "orders", False),
        ("platform_fee_ngn", "NGN", "SUM(orders.platform_fee) for delivered/completed orders", "orders", False),
        ("average_order_value_ngn", "NGN", "gmv_ngn / orders_created", "orders", True),
        ("produce_lost_kg", "kg", "SUM(orders.quantity_kg) for cancelled/refunded orders", "orders", False),
        ("waste_reduction_pct", "%", "rescued / (rescued + lost) * 100", "orders", True),
        ("farmers_active", "count", "COUNT(DISTINCT orders.farmer_id)", "orders", False),
        ("farmers_registered", "count", "COUNT(active users with seller role)", "users", False),
        ("buyers_active", "count", "COUNT(DISTINCT orders.buyer_id)", "orders", False),
        ("buyers_registered", "count", "COUNT(active users with buyer role)", "users", False),
        ("active_listings", "count", "COUNT(listings) with status active/partially_reserved",
         "produce_listings", False),
        ("listed_supply_kg", "kg", "SUM(quantity_kg - quantity_reserved) for sellable listings",
         "produce_listings", False),
        ("open_demand_kg", "kg", "SUM(quantity_kg - quantity_fulfilled_kg) for open demand",
         "demand_requests", False),
        ("logistics_distance_km", "km", "SUM(deliveries.distance_km) for delivered trips", "deliveries", True),
        ("average_delivery_hours", "hours", "AVG(delivered_at - assigned_at)", "deliveries", False),
        ("on_time_delivery_pct", "%", "on-time deliveries / delivered deliveries * 100", "deliveries", False),
        ("open_disputes", "count", "COUNT(open/under_review disputes)", "disputes", False),
        ("storage_capacity_available_kg", "kg", "SUM(storage_providers.available_capacity_kg)",
         "storage_providers", False),
    ]
    return [
        {
            "key": key,
            "unit": unit,
            "calculation": calculation,
            "source": source,
            "is_estimate": estimate,
            "verified_from_rows": not estimate,
            "period_basis": "orders use the period window on the stated timestamp; tables without a window "
                            "(listings, demand, storage) reflect current state at request time",
            "documentation": sample.strip().splitlines()[0] if sample.strip() else "",
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
        }
        for key, unit, calculation, source, estimate in definitions
    ]


def persist_impact_snapshot(db: Session, *, actor: User, period_start: date | None = None,
                            period_end: date | None = None, state: str | None = None,
                            kinds: list[str] | None = None) -> dict:
    from app.models import ImpactRecord

    impact = compute_impact(db, period_start=period_start, period_end=period_end, state=state)
    created = []
    for metric in impact["metrics"]:
        if kinds and metric["key"] not in kinds:
            continue
        record = ImpactRecord(
            kind=metric["key"],
            value=float(metric["value"] or 0),
            unit=metric["unit"],
            period_start=date.fromisoformat(impact["period_start"]),
            period_end=date.fromisoformat(impact["period_end"]),
            state=state,
            source=f"impact_service:{metric['source']}",
            computation=metric["calculation"],
            is_estimate=metric["is_estimate"],
            verified=metric["verified"],
            meta={"key": metric["key"], "label": metric["label"], "generated_by": actor.id},
        )
        db.add(record)
        created.append(record)
    db.flush()
    from app.services.audit import record as audit_record

    audit_record(db, action="impact.snapshot_created", entity_type="impact_record",
                 entity_id=created[0].id if created else None, actor=actor,
                 after={"count": len(created), "period_start": impact["period_start"],
                        "period_end": impact["period_end"], "state": state})
    db.commit()
    return {
        "created": len(created),
        "period_start": impact["period_start"],
        "period_end": impact["period_end"],
        "state": state,
        "records": [
            {"id": record.id, "kind": record.kind, "value": float(record.value or 0),
             "unit": record.unit, "is_estimate": record.is_estimate}
            for record in created
        ],
        "snapshot_at": utcnow().isoformat(),
    }
