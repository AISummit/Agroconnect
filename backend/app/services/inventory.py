"""Atomic inventory reservation helper (shared with the orders domain).

The orders owner imports this module. The public API is frozen:

    reserve(db, listing_id, quantity_kg, order_id=None, demand_id=None, ttl_minutes=60) -> dict
        Atomically reserve ``quantity_kg`` of a listing.

    release(db, *, reservation_id=None, listing_id=None, order_id=None, quantity_kg=None) -> dict
        Release a reservation (whole row, or ``quantity_kg`` of it).

    expire_stale(db, *, now=None) -> dict
        Release every active reservation whose TTL has passed. Call from a job.

Why a conditional UPDATE
------------------------
Stock must never be over-committed by two concurrent buyers. ``reserve`` performs a
single SQL statement::

    UPDATE produce_listings
       SET quantity_reserved = quantity_reserved + :qty
     WHERE id = :listing_id
       AND quantity_reserved + :qty <= quantity_kg
       AND status IN ('active', 'partially_reserved')

and succeeds only when the driver reports ``rowcount == 1``. There is no
read-modify-write in Python, so two racing requests cannot both pass the check.

Return value of ``reserve`` (dict, JSON safe)::

    {
      "success": True/False,
      "listing_id": str,
      "quantity_kg": float,          # requested
      "reserved_total_kg": float,    # total reserved on the listing afterwards
      "remaining_kg": float,         # what is still sellable
      "reservation_id": str | None,
      "expires_at": iso8601 str | None,
      "reason": str | None,          # when success is False
    }

A failed reservation returns ``success=False`` (it does not raise) so an order
draft can report "insufficient stock" with the remaining quantity. Missing
listings still raise ``NotFoundError`` because that is a client error, not a
stock shortage.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.constants import LISTING_SELLABLE
from app.core.errors import NotFoundError, ValidationFailed
from app.models import ProduceListing, Reservation, utcnow

ACTIVE = "active"
RELEASED = "released"
EXPIRED = "expired"
CONSUMED = "consumed"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _state(db: Session, listing_id: str) -> dict[str, Any]:
    listing = db.get(ProduceListing, listing_id)
    if listing is None:
        raise NotFoundError("Listing not found", code="listing_not_found")
    db.refresh(listing)
    reserved = float(listing.quantity_reserved or 0)
    total = float(listing.quantity_kg or 0)
    return {
        "listing_id": listing.id,
        "quantity_kg": total,
        "reserved_total_kg": round(reserved, 3),
        "remaining_kg": round(max(total - reserved, 0.0), 3),
        "status": listing.status,
    }


def reserve(
    db: Session,
    listing_id: str,
    quantity_kg: float,
    order_id: str | None = None,
    demand_id: str | None = None,
    ttl_minutes: int = 60,
) -> dict[str, Any]:
    """Atomically reserve ``quantity_kg`` on one listing. See module docstring."""
    if quantity_kg is None or float(quantity_kg) <= 0:
        raise ValidationFailed("quantity_kg must be greater than zero")
    qty = round(float(quantity_kg), 3)
    listing = db.get(ProduceListing, listing_id)
    if listing is None:
        raise NotFoundError("Listing not found", code="listing_not_found")

    stmt = (
        update(ProduceListing)
        .where(
            ProduceListing.id == listing_id,
            ProduceListing.status.in_(LISTING_SELLABLE),
            ProduceListing.quantity_reserved + qty <= ProduceListing.quantity_kg,
        )
        .values(quantity_reserved=ProduceListing.quantity_reserved + qty)
        .execution_options(synchronize_session=False)
    )
    result = db.execute(stmt)
    if result.rowcount != 1:
        db.flush()
        state = _state(db, listing_id)
        reason = "insufficient_stock"
        if state["status"] not in LISTING_SELLABLE:
            reason = f"listing_not_sellable:{state['status']}"
        return {
            "success": False,
            **state,
            "reason": reason,
            "reservation_id": None,
            "expires_at": None,
        }

    expires_at = _now() + timedelta(minutes=max(int(ttl_minutes), 1))
    reservation = Reservation(
        listing_id=listing_id,
        demand_id=demand_id,
        order_id=order_id,
        quantity=qty,
        quantity_kg=qty,
        status=ACTIVE,
        expires_at=expires_at,
    )
    db.add(reservation)
    db.flush()
    state = _state(db, listing_id)
    return {
        "success": True,
        **state,
        "reason": None,
        "reservation_id": reservation.id,
        "expires_at": expires_at.isoformat(),
    }


def release(
    db: Session,
    *,
    reservation_id: str | None = None,
    listing_id: str | None = None,
    order_id: str | None = None,
    quantity_kg: float | None = None,
) -> dict[str, Any]:
    """Release stock. Give a reservation id, an order id, or a listing + quantity."""
    rows: list[Reservation] = []
    if reservation_id:
        row = db.get(Reservation, reservation_id)
        if row is None:
            raise NotFoundError("Reservation not found", code="reservation_not_found")
        rows = [row]
    elif order_id:
        rows = list(
            db.execute(
                select(Reservation).where(Reservation.order_id == order_id, Reservation.status == ACTIVE)
            ).scalars().all()
        )
    elif listing_id:
        stmt = select(Reservation).where(Reservation.listing_id == listing_id, Reservation.status == ACTIVE)
        rows = list(db.execute(stmt).scalars().all())
    else:
        raise ValidationFailed("provide reservation_id, order_id or listing_id")

    released_kg = 0.0
    remaining_to_release = round(float(quantity_kg), 3) if quantity_kg else None
    touched = 0
    for row in rows:
        if row.status != ACTIVE:
            continue
        amount = float(row.quantity_kg or row.quantity or 0)
        if remaining_to_release is not None:
            if remaining_to_release <= 0:
                break
            amount = min(amount, remaining_to_release)
            remaining_to_release = round(remaining_to_release - amount, 3)
        listing = db.get(ProduceListing, row.listing_id)
        if listing is not None:
            db.execute(
                update(ProduceListing)
                .where(ProduceListing.id == row.listing_id)
                .values(
                    quantity_reserved=ProduceListing.quantity_reserved
                    - min(float(listing.quantity_reserved or 0), amount)
                )
                .execution_options(synchronize_session=False)
            )
        released_kg += amount
        touched += 1
        full_release = remaining_to_release is None or amount >= float(row.quantity_kg or 0)
        if full_release:
            row.status = RELEASED
            row.released_at = _now()
        else:
            row.quantity_kg = round(float(row.quantity_kg or 0) - amount, 3)
            row.quantity = row.quantity_kg
    db.flush()

    state = None
    if listing_id:
        state = _state(db, listing_id)
    elif rows:
        state = _state(db, rows[0].listing_id)
    return {
        "released": touched,
        "released_kg": round(released_kg, 3),
        "listing": state,
    }


def expire_stale(db: Session, *, now: datetime | None = None) -> dict[str, Any]:
    """Release every active reservation whose ``expires_at`` has passed."""
    now = _aware(now) or _now()
    rows = list(
        db.execute(
            select(Reservation).where(
                Reservation.status == ACTIVE,
                Reservation.expires_at.is_not(None),
                Reservation.expires_at < now,
            )
        ).scalars().all()
    )
    expired = 0
    released_kg = 0.0
    for row in rows:
        listing = db.get(ProduceListing, row.listing_id)
        amount = float(row.quantity_kg or row.quantity or 0)
        if listing is not None:
            db.execute(
                update(ProduceListing)
                .where(ProduceListing.id == row.listing_id)
                .values(
                    quantity_reserved=ProduceListing.quantity_reserved
                    - min(float(listing.quantity_reserved or 0), amount)
                )
                .execution_options(synchronize_session=False)
            )
        row.status = EXPIRED
        row.released_at = now
        expired += 1
        released_kg += amount
    db.flush()
    return {"expired": expired, "released_kg": round(released_kg, 3), "checked_at": now.isoformat()}


def consume(db: Session, *, order_id: str) -> dict[str, Any]:
    """Mark an order's reservations as consumed (stock leaves the listing on sale)."""
    rows = list(
        db.execute(
            select(Reservation).where(Reservation.order_id == order_id, Reservation.status == ACTIVE)
        ).scalars().all()
    )
    for row in rows:
        row.status = CONSUMED
    db.flush()
    return {"consumed": len(rows)}
