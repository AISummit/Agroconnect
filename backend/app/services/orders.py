"""Order lifecycle service: pricing, atomic reservation, state machine, documents.

Public entry points used by other modules
-----------------------------------------
``create_order_from_approval(db, *, approval, actor)``
    The AI orchestration owner calls this when a human approves an AI-proposed
    order. It is **idempotent on ``approval.id``**: replaying the same approval
    returns the existing order (``replayed=True``) instead of reserving stock
    twice. The proposed action / approved modifications are merged and pushed
    through the same validated :func:`create_order` path, so every rule
    (listing availability, quantity conversion, fee computation, audit trail,
    notification) applies exactly as it does for the HTTP endpoint.

        order, replayed = create_order_from_approval(db, approval=approval, actor=user)

Other modules may import ``create_order``, ``transition``, ``invoice`` and
``scope_orders``; nothing here mutates another owner's module.
"""
from __future__ import annotations

import inspect
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.constants import (
    CURRENCY,
    LISTING_RESERVED,
    LISTING_SELLABLE,
    ORDER_ACCEPTED,
    ORDER_AWAITING_APPROVAL,
    ORDER_AWAITING_PAYMENT,
    ORDER_AWAITING_PICKUP,
    ORDER_CANCELLED,
    ORDER_COMPLETED,
    ORDER_DELIVERED,
    ORDER_DISPUTED,
    ORDER_DRAFT,
    ORDER_IN_TRANSIT,
    ORDER_PAID,
    ORDER_QUOTED,
    ORDER_REFUNDED,
    ORDER_RESERVED,
    ORDER_STATUSES,
    ORDER_TRANSITIONS,
    PLATFORM_FEE_RATE,
    QUOTE_ACCEPTED,
    ROLE_COOPERATIVE_MANAGER,
    ROLE_STORAGE_PROVIDER,
    ROLE_TRANSPORTER,
    STAFF_ROLES,
)
from app.core.config import settings
from app.core.errors import (
    ConflictError,
    NotFoundError,
    PermissionDenied,
    ValidationFailed,
)
from app.models import (
    AuditLog,
    Delivery,
    DemandRequest,
    Order,
    OrderItem,
    Payment,
    PlatformConfig,
    ProduceListing,
    Quote,
    Reservation,
    Transporter,
    User,
    utcnow,
)
from app.services import units
from app.services.audit import record as audit_record
from app.services.audit import snapshot
from app.services.ids import business_reference
from app.services.notifications import notify
from app.services.realtime import TOPIC_ORDERS, manager

RESERVATION_TTL_HOURS = 48
STATUS_TIMESTAMP_FIELD = {
    ORDER_RESERVED: "reserved_at",
    ORDER_PAID: "paid_at",
    ORDER_DELIVERED: "delivered_at",
    ORDER_COMPLETED: "completed_at",
    ORDER_CANCELLED: "cancelled_at",
}

STATUS_NOTIFICATIONS: dict[str, tuple[str, str]] = {
    ORDER_AWAITING_APPROVAL: ("Order submitted for approval", "Order {number} is awaiting farmer approval."),
    ORDER_ACCEPTED: ("Order accepted", "Order {number} has been accepted and is ready for payment."),
    ORDER_RESERVED: ("Stock reserved", "Produce for order {number} is now reserved."),
    ORDER_AWAITING_PAYMENT: ("Awaiting payment", "Order {number} is awaiting payment."),
    ORDER_PAID: ("Payment received", "Payment for order {number} has been verified."),
    ORDER_AWAITING_PICKUP: ("Awaiting pickup", "Transport for order {number} is assigned and awaiting pickup."),
    ORDER_IN_TRANSIT: ("Order in transit", "Order {number} is now in transit."),
    ORDER_DELIVERED: ("Order delivered", "Order {number} has been delivered - please confirm receipt."),
    ORDER_COMPLETED: ("Order completed", "Order {number} is complete."),
    ORDER_DISPUTED: ("Order disputed", "Order {number} is under dispute."),
    ORDER_CANCELLED: ("Order cancelled", "Order {number} has been cancelled."),
    ORDER_REFUNDED: ("Order refunded", "Order {number} has been refunded."),
}


# --------------------------------------------------------------------------- #
# Configuration helpers
# --------------------------------------------------------------------------- #
def get_config(db: Session, key: str, default: Any = None) -> Any:
    """Read a ``platform_config`` value (stored as ``{"value": ...}``)."""
    row = db.execute(select(PlatformConfig).where(PlatformConfig.key == key)).scalar_one_or_none()
    if row is None or row.value is None:
        return default
    value = row.value
    if isinstance(value, dict) and "value" in value:
        return value["value"]
    return value


def platform_fee_rate(db: Session) -> tuple[float, dict]:
    """Coordination fee rate plus provenance for the invoice."""
    configured = get_config(db, "platform_fee_rate", None)
    if isinstance(configured, (int, float)) and configured >= 0:
        return float(configured), {"source": "platform_config:platform_fee_rate", "rate": float(configured)}
    return float(PLATFORM_FEE_RATE), {"source": "constants.PLATFORM_FEE_RATE", "rate": float(PLATFORM_FEE_RATE)}


def logistics_rules(db: Session) -> tuple[dict, dict]:
    """Transport cost rules from settings/platform config (never hard-coded twice)."""
    config = get_config(db, "logistics", {}) or {}
    rules = {
        "base_fee_ngn": float(config.get("base_fee_ngn", settings.logistics_base_fee)),
        "cost_per_km_per_tonne_ngn": float(config.get("cost_per_km_per_tonne_ngn", settings.logistics_cost_per_km_per_tonne)),
        "road_factor": float(config.get("road_factor", 1.28)),
        "loading_minutes": float(config.get("loading_minutes", 45)),
        "loading_hourly_rate_ngn": float(config.get("loading_hourly_rate_ngn", 2500.0)),
        "refrigeration_surcharge_rate": float(config.get("refrigeration_surcharge_rate", 0.15)),
    }
    provenance = {
        "settings": ["logistics_base_fee", "logistics_cost_per_km_per_tonne"],
        "platform_config": "logistics" if config else None,
        "defaults": ["road_factor=1.28", "loading_minutes=45", "loading_hourly_rate_ngn=2500",
                     "refrigeration_surcharge_rate=0.15"],
    }
    return rules, provenance


def compute_totals(db: Session, *, unit_price: float, quantity: float, logistics_fee: float = 0.0) -> dict:
    """subtotal -> platform fee -> total (all money in NGN floats)."""
    subtotal = round(float(quantity) * float(unit_price), 2)
    rate, provenance = platform_fee_rate(db)
    platform_fee = round(subtotal * rate, 2)
    total = round(subtotal + platform_fee + float(logistics_fee or 0.0), 2)
    return {
        "currency": CURRENCY,
        "subtotal": subtotal,
        "logistics_fee": round(float(logistics_fee or 0.0), 2),
        "platform_fee": platform_fee,
        "platform_fee_rate": rate,
        "platform_fee_source": provenance["source"],
        "total_amount": total,
    }


# --------------------------------------------------------------------------- #
# Inventory reservation (delegates to app.services.inventory when present)
# --------------------------------------------------------------------------- #
def _inventory_reserve():
    try:  # pragma: no cover - import guard for a module owned by another worker
        from app.services import inventory as inventory_module
    except Exception:
        return None
    reserve = getattr(inventory_module, "reserve", None)
    return reserve if callable(reserve) else None


def reserve_stock(db: Session, listing: ProduceListing, quantity: float, *, order_id: str | None = None,
                  demand_id: str | None = None, expires_at: datetime | None = None) -> Reservation:
    """Atomically reserve ``quantity`` (in the listing's unit) and log a Reservation.

    Delegates to ``app.services.inventory.reserve`` when that shared module is
    available; otherwise performs the same conditional UPDATE inline so the
    order service never depends on import order between workers.
    """
    quantity = float(quantity)
    if quantity <= 0:
        raise ValidationFailed("Reservation quantity must be greater than zero")

    inventory_reserve = _inventory_reserve()
    if inventory_reserve is not None:
        kwargs = {
            "order_id": order_id,
            "demand_id": demand_id,
            "expires_at": expires_at,
            "db": db,
            "listing": listing,
            "listing_id": listing.id,
            "quantity": quantity,
            "quantity_kg": round(quantity * _listing_factor(db, listing), 3),
        }
        try:
            accepted = set(inspect.signature(inventory_reserve).parameters)
        except (TypeError, ValueError):  # pragma: no cover - builtins
            accepted = set()
        filtered = {k: v for k, v in kwargs.items() if not accepted or k in accepted}
        try:
            result = inventory_reserve(**filtered)
        except (ImportError, AttributeError):  # pragma: no cover - defensive
            result = None
        if result is not None:
            # ``app.services.inventory.reserve`` has a frozen dict API
            # ({success, reservation_id, ...}); normalise it to the Reservation
            # row that the rest of this service uses.
            if isinstance(result, dict):
                if not result.get("success"):
                    raise ConflictError(
                        "Insufficient unreserved stock for this listing",
                        code="insufficient_inventory",
                        details={
                            "listing_id": listing.id,
                            "requested_kg": filtered.get("quantity_kg"),
                            "available_kg": result.get("remaining_kg"),
                            "listing_status": result.get("status"),
                            "reason": result.get("reason"),
                        },
                    )
                reservation_row = db.get(Reservation, result.get("reservation_id"))
                if reservation_row is None:  # pragma: no cover - defensive
                    raise ConflictError(
                        "Reservation row not found after atomic update",
                        code="reservation_missing",
                        details={"listing_id": listing.id},
                    )
                if expires_at is not None:
                    reservation_row.expires_at = expires_at
                    db.flush()
                db.refresh(listing)
                return reservation_row
            return result

    return _inline_reserve(db, listing, quantity, order_id=order_id, demand_id=demand_id, expires_at=expires_at)


def _listing_factor(db: Session, listing: ProduceListing) -> float:
    factor, _ = units.kg_per_unit(db, listing.unit or "kg", listing.crop_id, listing.crop_name)
    return float(factor or 1.0)


def _inline_reserve(db: Session, listing: ProduceListing, quantity: float, *, order_id: str | None,
                    demand_id: str | None, expires_at: datetime | None) -> Reservation:
    result = db.execute(
        update(ProduceListing)
        .where(
            ProduceListing.id == listing.id,
            ProduceListing.status.in_(LISTING_SELLABLE),
            ProduceListing.quantity_reserved + quantity <= ProduceListing.quantity,
        )
        .values(quantity_reserved=ProduceListing.quantity_reserved + quantity)
    )
    if result.rowcount != 1:
        row = db.execute(select(ProduceListing).where(ProduceListing.id == listing.id)).scalar_one_or_none()
        available = None
        if row is not None:
            available = round(float(row.quantity or 0) - float(row.quantity_reserved or 0), 3)
        raise ConflictError(
            "Insufficient unreserved stock for this listing",
            code="insufficient_inventory",
            details={
                "listing_id": listing.id,
                "requested": quantity,
                "available": available,
                "listing_status": row.status if row is not None else None,
            },
        )

    # Derived listing status, also with conditional updates (no read-modify-write).
    db.execute(
        update(ProduceListing)
        .where(ProduceListing.id == listing.id, ProduceListing.quantity_reserved >= ProduceListing.quantity)
        .values(status=LISTING_RESERVED)
    )
    db.execute(
        update(ProduceListing)
        .where(
            ProduceListing.id == listing.id,
            ProduceListing.quantity_reserved > 0,
            ProduceListing.quantity_reserved < ProduceListing.quantity,
            ProduceListing.status.in_(LISTING_SELLABLE),
        )
        .values(status="partially_reserved")
    )

    reservation = Reservation(
        listing_id=listing.id,
        demand_id=demand_id,
        order_id=order_id,
        quantity=quantity,
        quantity_kg=round(quantity * _listing_factor(db, listing), 3),
        status="active",
        expires_at=expires_at,
    )
    db.add(reservation)
    db.flush()
    db.refresh(listing)
    return reservation


def release_stock(db: Session, order: Order, *, reason: str = "order closed") -> list[str]:
    """Release every active reservation belonging to an order."""
    reservations = db.execute(
        select(Reservation).where(Reservation.order_id == order.id, Reservation.status == "active")
    ).scalars().all()
    released: list[str] = []
    for reservation in reservations:
        db.execute(
            update(ProduceListing)
            .where(ProduceListing.id == reservation.listing_id, ProduceListing.quantity_reserved >= reservation.quantity)
            .values(quantity_reserved=ProduceListing.quantity_reserved - reservation.quantity)
        )
        db.execute(
            update(ProduceListing)
            .where(
                ProduceListing.id == reservation.listing_id,
                ProduceListing.quantity_reserved == 0,
                ProduceListing.status.in_([LISTING_RESERVED, "partially_reserved"]),
            )
            .values(status="active")
        )
        reservation.status = "released"
        reservation.released_at = utcnow()
        released.append(reservation.id)
    if released:
        audit_record(
            db,
            action="inventory.released",
            entity_type="order",
            entity_id=order.id,
            after={"released_reservations": released, "reason": reason},
        )
    return released


# --------------------------------------------------------------------------- #
# Access helpers
# --------------------------------------------------------------------------- #
def is_staff(user: User) -> bool:
    return user.role in STAFF_ROLES


def sees_all_orders(user: User) -> bool:
    return user.role in STAFF_ROLES or user.role == ROLE_COOPERATIVE_MANAGER


def can_view_order(order: Order, user: User, db: Session | None = None) -> bool:
    if sees_all_orders(user):
        return True
    if order.buyer_id == user.id or order.farmer_id == user.id:
        return True
    if db is not None:
        conditions = order_conditions(db, user)
        if conditions:
            return db.execute(select(Order.id).where(Order.id == order.id, *conditions)).first() is not None
    return False


def order_conditions(db: Session, user: User) -> list:
    """SQL conditions implementing the role-scoped order visibility rule."""
    if sees_all_orders(user):
        return []
    if user.role == ROLE_TRANSPORTER:
        transporter_ids = select(Transporter.id).where(Transporter.user_id == user.id)
        return [Order.id.in_(select(Delivery.order_id).where(Delivery.transporter_id.in_(transporter_ids)))]
    if user.role == ROLE_STORAGE_PROVIDER:
        # Storage providers see the cold-chain pipeline (orders that have a delivery).
        return [Order.id.in_(select(Delivery.order_id))]
    return [or_(Order.buyer_id == user.id, Order.farmer_id == user.id)]


def scope_orders(db: Session, user: User):
    """Role-scoped order query (buyer own, farmer own, transporter assigned, staff all)."""
    return select(Order).where(*order_conditions(db, user))


def _notify(db: Session, user_id: str | None, *, title: str, body: str, template: str, payload: dict,
            dedupe: str) -> None:
    if not user_id:
        return
    notify(
        db,
        user=user_id,
        title=title,
        body=body,
        category="orders",
        channels=("in_app", "whatsapp"),
        template=template,
        payload=payload,
        dedupe_key=f"{dedupe}:{user_id}",
    )


# --------------------------------------------------------------------------- #
# State machine
# --------------------------------------------------------------------------- #
def transition(db: Session, order: Order, new_status: str, *, actor: User | None, note: str | None = None,
               ip_address: str | None = None, request_id: str | None = None, user_agent: str | None = None,
               extra_meta: dict | None = None, notify_parties: bool = True,
               enforce: bool = True) -> Order:
    """Apply one legal transition from ``ORDER_TRANSITIONS`` and audit it."""
    if new_status not in ORDER_STATUSES:
        raise ValidationFailed(f"Unknown order status '{new_status}'", details={"allowed": ORDER_STATUSES})
    if order.status == new_status:
        return order
    allowed = ORDER_TRANSITIONS.get(order.status, [])
    if enforce and new_status not in allowed:
        raise ConflictError(
            f"Illegal order transition {order.status} -> {new_status}",
            code="illegal_transition",
            details={"from": order.status, "to": new_status, "allowed": list(allowed)},
        )

    before = snapshot(order)
    order.status = new_status
    stamp_field = STATUS_TIMESTAMP_FIELD.get(new_status)
    if stamp_field:
        setattr(order, stamp_field, utcnow())
    if extra_meta:
        order.meta = {**(order.meta or {}), **extra_meta}

    audit_record(
        db,
        action=f"order.{new_status}",
        entity_type="order",
        entity_id=order.id,
        actor=actor,
        before=before,
        after=snapshot(order),
        ip_address=ip_address,
        request_id=request_id,
        user_agent=user_agent,
    )

    if notify_parties and new_status in STATUS_NOTIFICATIONS:
        title, template = STATUS_NOTIFICATIONS[new_status]
        body = template.format(number=order.order_number)
        payload = {"order_id": order.id, "order_number": order.order_number, "status": new_status}
        for user_id in {order.buyer_id, order.farmer_id}:
            _notify(db, user_id, title=title, body=body, template=f"order.{new_status}",
                    payload=payload, dedupe=f"order:{order.id}:{new_status}")

    manager.publish(TOPIC_ORDERS, {
        "type": "order.status",
        "order_id": order.id,
        "order_number": order.order_number,
        "status": new_status,
        "previous_status": before.get("status"),
    })
    return order


# --------------------------------------------------------------------------- #
# Order creation
# --------------------------------------------------------------------------- #
def _resolve_price_source(db: Session, actor: User, data: dict, listing: ProduceListing) -> dict:
    quote: Quote | None = None
    demand: DemandRequest | None = None
    if data.get("quote_id"):
        quote = db.get(Quote, data["quote_id"])
        if quote is None:
            raise NotFoundError(f"Quote '{data['quote_id']}' not found")
        if quote.status not in (QUOTE_ACCEPTED, "sent"):
            raise ConflictError(
                f"Quote {quote.reference} is {quote.status}; only sent or accepted quotes can become orders",
                code="quote_not_actionable",
                details={"quote_status": quote.status},
            )
    if data.get("demand_id"):
        demand = db.get(DemandRequest, data["demand_id"])
        if demand is None:
            raise NotFoundError(f"Demand '{data['demand_id']}' not found")
        if demand.status not in ("open", "matched"):
            raise ConflictError(f"Demand {demand.reference} is {demand.status}", code="demand_not_open")

    if quote is not None:
        buyer_id, farmer_id = quote.buyer_id, quote.farmer_id
        unit_price = float(quote.unit_price)
        crop_id = quote.crop_id or listing.crop_id
        source = "quote"
    elif demand is not None:
        buyer_id, farmer_id = demand.buyer_id, listing.farmer_id
        if listing.unit_price is None:
            raise ValidationFailed("Listing has no asking price; agree a quote first", code="no_price")
        unit_price = float(listing.unit_price)
        crop_id = listing.crop_id
        source = "demand"
    else:
        buyer_id = data.get("buyer_id") or actor.id
        farmer_id = listing.farmer_id
        if listing.unit_price is None:
            raise ValidationFailed("Listing has no asking price; agree a quote first", code="no_price")
        unit_price = float(listing.unit_price)
        crop_id = listing.crop_id
        source = "listing"

    if farmer_id != listing.farmer_id:
        raise ConflictError("The listing does not belong to the quoting farmer", code="listing_farmer_mismatch")
    if buyer_id == farmer_id:
        raise ValidationFailed("Buyer and farmer must be different parties", code="same_party")

    return {
        "quote": quote,
        "demand_id": demand.id if demand is not None else None,
        "buyer_id": buyer_id,
        "farmer_id": farmer_id,
        "unit_price": unit_price,
        "crop_id": crop_id,
        "price_source": source,
    }


def create_order(
    db: Session,
    *,
    actor: User,
    data: dict,
    ip_address: str | None = None,
    request_id: str | None = None,
    user_agent: str | None = None,
    approval_id: str | None = None,
) -> tuple[Order, bool]:
    """Create a draft order with an atomic reservation. Returns ``(order, replayed)``."""
    idem_key = (data.get("idempotency_key") or "").strip() or None
    if idem_key:
        existing = db.execute(select(Order).where(Order.idempotency_key == idem_key)).scalar_one_or_none()
        if existing is not None:
            if not can_view_order(existing, actor):
                raise ConflictError(
                    "idempotency_key already used by another party",
                    code="idempotency_key_reused",
                    details={"order_id": existing.id},
                )
            return existing, True

    listing = db.get(ProduceListing, data["listing_id"])
    if listing is None:
        raise NotFoundError(f"Listing '{data['listing_id']}' not found")
    if listing.status not in LISTING_SELLABLE:
        raise ConflictError(
            f"Listing {listing.reference} is {listing.status} and cannot be ordered",
            code="listing_not_orderable",
            details={"listing_status": listing.status},
        )
    if listing.expires_at is not None and listing.expires_at <= utcnow():
        raise ConflictError(
            f"Listing {listing.reference} expired at {listing.expires_at.isoformat()}",
            code="listing_expired",
        )

    resolved = _resolve_price_source(db, actor, data, listing)
    buyer_id = resolved["buyer_id"]
    farmer_id = resolved["farmer_id"]
    if actor.id not in {buyer_id, farmer_id} and not sees_all_orders(actor):
        raise PermissionDenied(
            "Only the buyer, the farmer or staff may create this order",
            code="not_order_party",
            details={"buyer_id": buyer_id, "farmer_id": farmer_id},
        )

    quantity = float(data["quantity"])
    unit = (data.get("unit") or listing.unit or "kg").strip()
    unit_factor, unit_note = units.kg_per_unit(db, unit, resolved["crop_id"] or listing.crop_id, listing.crop_name)
    listing_factor = _listing_factor(db, listing)
    quantity_kg = units.to_kg(quantity, unit, unit_factor)
    reserve_quantity = round(quantity_kg / listing_factor, 3) if listing_factor else quantity_kg
    if reserve_quantity <= 0:
        raise ValidationFailed("Quantity must be greater than zero")

    totals = compute_totals(db, unit_price=resolved["unit_price"], quantity=quantity,
                            logistics_fee=float(data.get("logistics_fee") or 0.0))

    now = utcnow()
    order = Order(
        order_number=business_reference("order"),
        listing_id=listing.id,
        demand_id=resolved["demand_id"],
        quote_id=resolved["quote"].id if resolved["quote"] is not None else None,
        buyer_id=buyer_id,
        farmer_id=farmer_id,
        crop_id=resolved["crop_id"] or listing.crop_id,
        crop_name=listing.crop_name,
        quantity=quantity,
        unit=unit,
        quantity_kg=quantity_kg,
        unit_price=resolved["unit_price"],
        subtotal=totals["subtotal"],
        logistics_fee=totals["logistics_fee"],
        platform_fee=totals["platform_fee"],
        total_amount=totals["total_amount"],
        currency=CURRENCY,
        status=ORDER_DRAFT,
        payment_status="unpaid",
        delivery_address=data.get("delivery_address"),
        delivery_latitude=data.get("delivery_latitude"),
        delivery_longitude=data.get("delivery_longitude"),
        required_by=data.get("required_by"),
        idempotency_key=idem_key,
        is_demo=bool(listing.is_demo or settings.demo_mode),
        approval_id=approval_id,
        meta={},
    )
    db.add(order)
    db.flush()

    db.add(
        OrderItem(
            order_id=order.id,
            listing_id=listing.id,
            crop_id=order.crop_id,
            crop_name=listing.crop_name,
            quantity=quantity,
            unit=unit,
            unit_price=resolved["unit_price"],
            line_total=totals["subtotal"],
            quality_grade=listing.quality_grade,
        )
    )

    reservation = reserve_stock(
        db,
        listing,
        reserve_quantity,
        order_id=order.id,
        demand_id=resolved["demand_id"],
        expires_at=now + timedelta(hours=RESERVATION_TTL_HOURS),
    )
    order.reserved_at = now
    order.meta = {
        "price_breakdown": totals,
        "price_source": resolved["price_source"],
        "unit_conversion": {"unit": unit, "kg_per_unit": float(unit_factor), "source": unit_note,
                            "quantity_kg": quantity_kg, "listing_unit": listing.unit,
                            "reserved_quantity": reserve_quantity},
        "reservation": {
            "id": reservation.id,
            "listing_id": listing.id,
            "listing_reference": listing.reference,
            "quantity": reserve_quantity,
            "unit": listing.unit,
            "status": reservation.status,
            "expires_at": reservation.expires_at.isoformat() if reservation.expires_at else None,
        },
        "source": "approval" if approval_id else "api",
        "notes": data.get("notes"),
    }

    audit_record(
        db,
        action="order.created",
        entity_type="order",
        entity_id=order.id,
        actor=actor,
        after=snapshot(order),
        ip_address=ip_address,
        request_id=request_id,
        user_agent=user_agent,
    )
    _notify(
        db,
        farmer_id,
        title="New order received",
        body=f"Order {order.order_number}: {quantity:g} {unit} of {order.crop_name}.",
        template="order.created",
        payload={"order_id": order.id, "order_number": order.order_number, "status": order.status},
        dedupe=f"order:{order.id}:created",
    )
    manager.publish(TOPIC_ORDERS, {"type": "order.created", "order_id": order.id,
                                  "order_number": order.order_number, "status": order.status})
    db.commit()
    db.refresh(order)
    return order, False


def create_order_from_approval(db: Session, *, approval, actor: User) -> tuple[Order, bool]:
    """Idempotent order creation for an approved AI proposal (see module docstring)."""
    if approval is None:
        raise ValidationFailed("approval is required")
    existing = db.execute(select(Order).where(Order.approval_id == approval.id)).scalars().first()
    if existing is not None:
        return existing, True
    by_key = db.execute(
        select(Order).where(Order.idempotency_key == f"approval:{approval.id}")
    ).scalar_one_or_none()
    if by_key is not None:
        if by_key.approval_id != approval.id:
            by_key.approval_id = approval.id
            db.commit()
        return by_key, True

    proposed = dict(getattr(approval, "proposed_action", {}) or {})
    modifications = dict(getattr(approval, "modifications", {}) or {})
    data = {**proposed, **{k: v for k, v in modifications.items() if v is not None}}
    if not data.get("listing_id"):
        raise ValidationFailed(
            "Approval payload has no listing_id",
            code="approval_payload_invalid",
            details={"approval_id": approval.id},
        )
    data.setdefault("quantity", None)
    if data.get("quantity") in (None, 0):
        raise ValidationFailed(
            "Approval payload has no usable quantity",
            code="approval_payload_invalid",
            details={"approval_id": approval.id},
        )
    data["idempotency_key"] = f"approval:{approval.id}"
    if isinstance(data.get("required_by"), str):
        try:
            data["required_by"] = date.fromisoformat(data["required_by"][:10])
        except ValueError:
            data["required_by"] = None

    order, replayed = create_order(
        db,
        actor=actor,
        data=data,
        approval_id=approval.id,
        request_id=f"approval:{approval.id}",
    )
    if order.approval_id != approval.id:
        order.approval_id = approval.id
        db.commit()
    audit_record(
        db,
        action="order.created_from_approval",
        entity_type="order",
        entity_id=order.id,
        actor=actor,
        after={"approval_id": approval.id, "replayed": replayed},
        request_id=f"approval:{approval.id}",
    )
    db.commit()
    return order, replayed


# --------------------------------------------------------------------------- #
# Lifecycle actions
# --------------------------------------------------------------------------- #
def get_order(db: Session, order_id: str) -> Order:
    order = db.get(Order, order_id)
    if order is None:
        order = db.execute(select(Order).where(Order.order_number == order_id)).scalar_one_or_none()
    if order is None:
        raise NotFoundError(f"Order '{order_id}' not found")
    return order


def submit_order(db: Session, order: Order, actor: User, *, note: str | None = None,
                 ip_address: str | None = None, request_id: str | None = None) -> Order:
    if actor.id not in {order.buyer_id, order.farmer_id} and not sees_all_orders(actor):
        raise PermissionDenied("Only an order party may submit this order", code="not_order_party")
    transition(db, order, ORDER_AWAITING_APPROVAL, actor=actor, note=note,
               ip_address=ip_address, request_id=request_id)
    audit_record(db, action="order.submitted", entity_type="order", entity_id=order.id, actor=actor,
                 after={"note": note}, ip_address=ip_address, request_id=request_id)
    db.commit()
    db.refresh(order)
    return order


def approve_order(db: Session, order: Order, actor: User, *, note: str | None = None,
                  ip_address: str | None = None, request_id: str | None = None) -> Order:
    if actor.id not in {order.farmer_id, order.buyer_id} and not sees_all_orders(actor):
        raise PermissionDenied("Only an order party may approve this order", code="not_order_party")
    if order.status != ORDER_AWAITING_APPROVAL:
        raise ConflictError(
            f"Order {order.order_number} is {order.status}; only awaiting_approval orders can be approved",
            code="order_not_awaiting_approval",
        )
    transition(db, order, ORDER_ACCEPTED, actor=actor, note=note,
               ip_address=ip_address, request_id=request_id)
    audit_record(db, action="order.approved", entity_type="order", entity_id=order.id, actor=actor,
                 after={"note": note}, ip_address=ip_address, request_id=request_id)
    db.commit()
    db.refresh(order)
    return order


def cancel_order(db: Session, order: Order, actor: User, *, reason: str,
                 ip_address: str | None = None, request_id: str | None = None) -> Order:
    if actor.id not in {order.buyer_id, order.farmer_id} and not sees_all_orders(actor):
        raise PermissionDenied("Only an order party may cancel this order", code="not_order_party")
    if order.status == ORDER_CANCELLED:
        return order
    before = snapshot(order)
    transition(db, order, ORDER_CANCELLED, actor=actor, note=reason,
               ip_address=ip_address, request_id=request_id)
    order.cancel_reason = reason
    release_stock(db, order, reason=f"cancelled: {reason}")
    audit_record(db, action="order.cancel_requested", entity_type="order", entity_id=order.id, actor=actor,
                 before=before, after={"reason": reason}, ip_address=ip_address, request_id=request_id)
    db.commit()
    db.refresh(order)
    return order


# --------------------------------------------------------------------------- #
# Read models
# --------------------------------------------------------------------------- #
def order_summary(db: Session, order: Order) -> dict:
    buyer = db.get(User, order.buyer_id)
    farmer = db.get(User, order.farmer_id)
    return {
        "id": order.id,
        "order_number": order.order_number,
        "status": order.status,
        "payment_status": order.payment_status,
        "listing_id": order.listing_id,
        "demand_id": order.demand_id,
        "quote_id": order.quote_id,
        "buyer": {"id": order.buyer_id, "name": buyer.full_name if buyer else None},
        "farmer": {"id": order.farmer_id, "name": farmer.full_name if farmer else None},
        "crop_id": order.crop_id,
        "crop_name": order.crop_name,
        "quantity": float(order.quantity or 0),
        "unit": order.unit,
        "quantity_kg": float(order.quantity_kg or 0),
        "unit_price": float(order.unit_price or 0),
        "subtotal": float(order.subtotal or 0),
        "logistics_fee": float(order.logistics_fee or 0),
        "platform_fee": float(order.platform_fee or 0),
        "total_amount": float(order.total_amount or 0),
        "currency": order.currency,
        "delivery_address": order.delivery_address,
        "required_by": order.required_by.isoformat() if order.required_by else None,
        "idempotency_key": order.idempotency_key,
        "approval_id": order.approval_id,
        "is_demo": order.is_demo,
        "reserved_at": order.reserved_at.isoformat() if order.reserved_at else None,
        "paid_at": order.paid_at.isoformat() if order.paid_at else None,
        "delivered_at": order.delivered_at.isoformat() if order.delivered_at else None,
        "completed_at": order.completed_at.isoformat() if order.completed_at else None,
        "cancelled_at": order.cancelled_at.isoformat() if order.cancelled_at else None,
        "created_at": order.created_at.isoformat() if order.created_at else None,
        "updated_at": order.updated_at.isoformat() if order.updated_at else None,
        "allowed_transitions": list(ORDER_TRANSITIONS.get(order.status, [])),
        "meta": order.meta or {},
    }


def order_detail(db: Session, order: Order) -> dict:
    data = order_summary(db, order)
    items = db.execute(select(OrderItem).where(OrderItem.order_id == order.id)).scalars().all()
    data["items"] = [
        {
            "id": item.id,
            "listing_id": item.listing_id,
            "crop_name": item.crop_name,
            "quantity": float(item.quantity or 0),
            "unit": item.unit,
            "unit_price": float(item.unit_price or 0),
            "line_total": float(item.line_total or 0),
            "quality_grade": item.quality_grade,
        }
        for item in items
    ]
    delivery = db.execute(select(Delivery).where(Delivery.order_id == order.id)).scalars().first()
    data["delivery"] = (
        {
            "id": delivery.id,
            "status": delivery.status,
            "vehicle_id": delivery.vehicle_id,
            "transporter_id": delivery.transporter_id,
            "distance_km": delivery.distance_km,
            "cost": float(delivery.cost or 0) if delivery.cost is not None else None,
            "eta": delivery.eta.isoformat() if delivery.eta else None,
        }
        if delivery is not None
        else None
    )
    payments = db.execute(select(Payment).where(Payment.order_id == order.id)).scalars().all()
    data["payments"] = [
        {
            "id": payment.id,
            "provider": payment.provider,
            "reference": payment.reference,
            "amount": float(payment.amount or 0),
            "status": payment.status,
            "paid_at": payment.paid_at.isoformat() if payment.paid_at else None,
        }
        for payment in payments
    ]
    return data


def timeline(db: Session, order: Order) -> dict:
    """Chronological order history from AuditLog plus status timestamps."""
    entries = db.execute(
        select(AuditLog)
        .where(AuditLog.entity_type == "order", AuditLog.entity_id == order.id)
        .order_by(AuditLog.created_at.asc())
    ).scalars().all()
    events = [
        {
            "type": "audit",
            "action": entry.action,
            "at": entry.created_at.isoformat() if entry.created_at else None,
            "actor_id": entry.actor_id,
            "actor_role": entry.actor_role,
            "request_id": entry.request_id,
            "changes": {"before": entry.before, "after": entry.after},
        }
        for entry in entries
    ]
    for field, label in (
        ("created_at", "order.created"),
        ("reserved_at", "order.reserved"),
        ("paid_at", "order.paid"),
        ("delivered_at", "order.delivered"),
        ("completed_at", "order.completed"),
        ("cancelled_at", "order.cancelled"),
    ):
        value = getattr(order, field, None)
        if value is not None:
            events.append({"type": "status_timestamp", "action": label,
                           "at": value.isoformat() if hasattr(value, "isoformat") else value})
    events.sort(key=lambda e: e["at"] or "")
    return {
        "order_id": order.id,
        "order_number": order.order_number,
        "current_status": order.status,
        "payment_status": order.payment_status,
        "events": events,
    }


def invoice(db: Session, order: Order) -> dict:
    buyer = db.get(User, order.buyer_id)
    farmer = db.get(User, order.farmer_id)
    listing = db.get(ProduceListing, order.listing_id) if order.listing_id else None
    quote = db.get(Quote, order.quote_id) if order.quote_id else None
    items = db.execute(select(OrderItem).where(OrderItem.order_id == order.id)).scalars().all()
    breakdown = (order.meta or {}).get("price_breakdown", {})
    rate, fee_provenance = platform_fee_rate(db)

    line_items = [
        {
            "kind": "produce",
            "description": f"{item.crop_name} ({item.quality_grade or 'ungraded'})",
            "quantity": float(item.quantity or 0),
            "unit": item.unit,
            "unit_price": float(item.unit_price or 0),
            "line_total": float(item.line_total or 0),
            "listing_id": item.listing_id,
        }
        for item in items
    ]
    line_items.append({
        "kind": "logistics",
        "description": "Transport and coordination",
        "quantity": 1,
        "unit": "trip",
        "unit_price": float(order.logistics_fee or 0),
        "line_total": float(order.logistics_fee or 0),
    })
    line_items.append({
        "kind": "platform_fee",
        "description": f"AGROCONNECT coordination fee ({rate * 100:.2f}%)",
        "quantity": 1,
        "unit": "fee",
        "unit_price": float(order.platform_fee or 0),
        "line_total": float(order.platform_fee or 0),
    })

    return {
        "document": "invoice",
        "invoice_number": f"INV-{order.order_number}",
        "issued_at": utcnow().isoformat(),
        "order_id": order.id,
        "order_number": order.order_number,
        "order_status": order.status,
        "payment_status": order.payment_status,
        "currency": order.currency,
        "buyer": {"id": order.buyer_id, "name": buyer.full_name if buyer else None,
                  "email": buyer.email if buyer else None,
                  "delivery_address": order.delivery_address},
        "farmer": {"id": order.farmer_id, "name": farmer.full_name if farmer else None,
                   "email": farmer.email if farmer else None},
        "line_items": line_items,
        "subtotal": float(order.subtotal or 0),
        "logistics_fee": float(order.logistics_fee or 0),
        "platform_fee": float(order.platform_fee or 0),
        "total_amount": float(order.total_amount or 0),
        "price_provenance": {
            "listing_reference": listing.reference if listing else None,
            "listing_unit_price": float(listing.unit_price) if listing and listing.unit_price is not None else None,
            "quote_reference": quote.reference if quote else None,
            "quote_unit_price": float(quote.unit_price) if quote else None,
            "price_source": (order.meta or {}).get("price_source"),
            "unit_conversion": (order.meta or {}).get("unit_conversion"),
            "platform_fee_rate": rate,
            "platform_fee_source": fee_provenance["source"],
            "breakdown": breakdown,
            "recomputed_from_rows": True,
        },
        "is_demo": order.is_demo,
    }


def receipt(db: Session, order: Order) -> dict:
    payments = db.execute(
        select(Payment).where(Payment.order_id == order.id).order_by(Payment.created_at.asc())
    ).scalars().all()
    paid = [p for p in payments if p.status == "paid"]
    document = invoice(db, order)
    document.update(
        {
            "document": "receipt",
            "receipt_number": f"RCPT-{order.order_number}",
            "paid_at": paid[-1].paid_at.isoformat() if paid and paid[-1].paid_at else None,
            "payments": [
                {
                    "id": payment.id,
                    "provider": payment.provider,
                    "reference": payment.reference,
                    "provider_reference": payment.provider_reference,
                    "amount": float(payment.amount or 0),
                    "status": payment.status,
                    "channel": payment.channel,
                }
                for payment in payments
            ],
            "amount_paid": round(sum(float(p.amount or 0) for p in paid), 2),
            "fully_paid": bool(paid) and round(sum(float(p.amount or 0) for p in paid), 2) >= float(order.total_amount or 0) - 0.01,
        }
    )
    return document


def stats_summary(db: Session, user: User) -> dict:
    conditions = order_conditions(db, user)
    rows = db.execute(
        select(Order.status, func.count(Order.id), func.coalesce(func.sum(Order.total_amount), 0.0),
               func.coalesce(func.sum(Order.quantity_kg), 0.0))
        .where(*conditions)
        .group_by(Order.status)
    ).all()
    by_status = [
        {"status": status, "count": int(count), "total_amount": round(float(total or 0), 2),
         "volume_kg": round(float(volume or 0), 3)}
        for status, count, total, volume in rows
    ]
    total_orders = sum(item["count"] for item in by_status)
    gross = round(sum(item["total_amount"] for item in by_status), 2)
    completed = next((item for item in by_status if item["status"] == ORDER_COMPLETED), None)
    paid_statuses = {ORDER_PAID, ORDER_AWAITING_PICKUP, ORDER_IN_TRANSIT, ORDER_DELIVERED, ORDER_COMPLETED}
    paid_value = round(sum(item["total_amount"] for item in by_status if item["status"] in paid_statuses), 2)
    dispute_count = db.execute(
        select(func.count()).select_from(Order).where(*conditions, Order.status == ORDER_DISPUTED)
    ).scalar() or 0
    return {
        "scope": "all" if sees_all_orders(user) else user.role,
        "total_orders": total_orders,
        "gross_value": gross,
        "paid_value": paid_value,
        "average_order_value": round(gross / total_orders, 2) if total_orders else 0.0,
        "completed_orders": completed["count"] if completed else 0,
        "completed_volume_kg": completed["volume_kg"] if completed else 0.0,
        "open_disputes": int(dispute_count),
        "by_status": by_status,
        "currency": CURRENCY,
        "generated_at": utcnow().isoformat(),
    }
