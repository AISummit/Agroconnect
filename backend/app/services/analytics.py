"""Analytics service: usage telemetry, marketplace overview, impact delegation.

All values come from aggregate SQL over real rows. Daily series are grouped with
``DATE()`` in SQLite/PostgreSQL-compatible form (SQLAlchemy ``cast``) so the same
code runs on the local demo database and the production target.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import Date, cast, func, select
from sqlalchemy.orm import Session

from app.constants import LISTING_SELLABLE
from app.models import (
    AiTask,
    DemandRequest,
    Dispute,
    JobRun,
    Match,
    Notification,
    Order,
    ProduceListing,
    Quote,
    SupportTicket,
    User,
    utcnow,
)
from app.services import impact as impact_service


def usage_analytics(db: Session, *, days: int = 30) -> dict:
    """Operational usage: daily activity counts, totals and ticket load."""
    days = max(1, min(days, 180))
    end = date.today()
    start = end - timedelta(days=days - 1)
    start_dt = datetime(start.year, start.month, start.day, tzinfo=timezone.utc)

    def daily(model, column) -> dict[str, int]:
        rows = db.execute(
            select(cast(column, Date), func.count())
            .select_from(model)
            .where(column >= start_dt)
            .group_by(cast(column, Date))
        ).all()
        return {str(day): int(count) for day, count in rows}

    orders_daily = daily(Order, Order.created_at)
    listings_daily = daily(ProduceListing, ProduceListing.created_at)
    users_daily = daily(User, User.created_at)
    ai_daily = daily(AiTask, AiTask.created_at)

    def series(data: dict[str, int]) -> list[dict]:
        cursor = start
        out = []
        while cursor <= end:
            key = cursor.isoformat()
            out.append({"date": key, "count": data.get(key, 0)})
            cursor += timedelta(days=1)
        return out

    ticket_counts = {
        status: int(count)
        for status, count in db.execute(
            select(SupportTicket.status, func.count()).group_by(SupportTicket.status)
        ).all()
    }
    job_failures = int(db.execute(
        select(func.count()).select_from(JobRun).where(JobRun.status == "failed")
    ).scalar() or 0)
    notifications_sent = int(db.execute(
        select(func.count()).select_from(Notification).where(Notification.status == "sent")
    ).scalar() or 0)
    notifications_failed = int(db.execute(
        select(func.count()).select_from(Notification).where(Notification.status == "failed")
    ).scalar() or 0)

    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "generated_at": utcnow().isoformat(),
        "daily": {
            "orders_created": series(orders_daily),
            "listings_created": series(listings_daily),
            "users_registered": series(users_daily),
            "ai_tasks": series(ai_daily),
        },
        "totals": {
            "orders_created": sum(orders_daily.values()),
            "listings_created": sum(listings_daily.values()),
            "users_registered": sum(users_daily.values()),
            "ai_tasks": sum(ai_daily.values()),
            "orders_last_period": sum(orders_daily.values()),
            "listings_last_period": sum(listings_daily.values()),
            "users_last_period": sum(users_daily.values()),
            "ai_tasks_last_period": sum(ai_daily.values()),
            "users_total": int(db.execute(select(func.count()).select_from(User)).scalar() or 0),
            "active_users": int(db.execute(
                select(func.count()).select_from(User).where(User.is_active.is_(True))).scalar() or 0),
            "active_users_logged_in_period": int(db.execute(
                select(func.count(func.distinct(User.id))).where(
                    User.last_login_at.is_not(None),
                    User.last_login_at >= start_dt)).scalar() or 0),
        },
        "support_tickets": ticket_counts,
        "job_failures": job_failures,
        "notifications": {"sent": notifications_sent, "failed": notifications_failed},
        "calculation": "COUNT(*) grouped by DATE(created_at) for each source table within the period",
        "sources": ["orders", "produce_listings", "users", "ai_tasks", "support_tickets", "job_runs",
                    "notifications"],
    }


def marketplace_overview(db: Session, *, days: int | None = 30) -> dict:
    start = date.today() - timedelta(days=(days or 30) - 1)
    end = date.today()
    funnel = impact_service.marketplace_funnel(db, start=start, end=end)
    regional = impact_service.regional_breakdown(db, start=start, end=end)

    top_crops = db.execute(
        select(Order.crop_name, func.count(Order.id),
               func.coalesce(func.sum(Order.quantity_kg), 0.0),
               func.coalesce(func.sum(Order.total_amount), 0.0))
        .group_by(Order.crop_name)
        .order_by(func.coalesce(func.sum(Order.total_amount), 0.0).desc())
        .limit(10)
    ).all()

    active_listings = int(db.execute(
        select(func.count()).select_from(ProduceListing).where(ProduceListing.status.in_(LISTING_SELLABLE))
    ).scalar() or 0)
    open_demand = int(db.execute(
        select(func.count()).select_from(DemandRequest).where(DemandRequest.status == "open")
    ).scalar() or 0)
    open_quotes = int(db.execute(
        select(func.count()).select_from(Quote).where(Quote.status.in_(["draft", "sent", "countered"]))
    ).scalar() or 0)
    matches = int(db.execute(select(func.count()).select_from(Match)).scalar() or 0)
    disputes_open = int(db.execute(
        select(func.count()).select_from(Dispute).where(Dispute.status.in_(["open", "under_review"]))
    ).scalar() or 0)

    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "generated_at": utcnow().isoformat(),
        "funnel": funnel,
        "regional": regional,
        "top_crops": [
            {"crop_name": name, "orders": int(count), "volume_kg": round(float(volume or 0), 3),
             "value_ngn": round(float(value or 0), 2)}
            for name, count, volume, value in top_crops
        ],
        "live_state": {
            "active_listings": active_listings,
            "open_demand": open_demand,
            "open_quotes": open_quotes,
            "matches_total": matches,
            "open_disputes": disputes_open,
        },
        "calculation": "funnel counts by period; live_state is the current table state at request time",
        "sources": ["orders", "produce_listings", "demand_requests", "quotes", "matches", "disputes"],
    }


def impact_report(db: Session, *, period_start: date | None = None, period_end: date | None = None,
                  days: int | None = None, state: str | None = None) -> dict:
    return impact_service.compute_impact(db, period_start=period_start, period_end=period_end,
                                        days=days, state=state)


def latest_snapshots(db: Session, *, limit: int = 50) -> dict:
    from app.models import ImpactRecord

    rows = db.execute(
        select(ImpactRecord).order_by(ImpactRecord.created_at.desc()).limit(limit)
    ).scalars().all()
    return {
        "items": [
            {
                "id": row.id,
                "kind": row.kind,
                "value": float(row.value or 0),
                "unit": row.unit,
                "period_start": row.period_start.isoformat() if row.period_start else None,
                "period_end": row.period_end.isoformat() if row.period_end else None,
                "state": row.state,
                "source": row.source,
                "is_estimate": row.is_estimate,
                "verified": row.verified,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ],
        "total": len(rows),
        "note": "Snapshots are immutable ImpactRecord rows written by POST /analytics/impact/snapshot.",
    }
