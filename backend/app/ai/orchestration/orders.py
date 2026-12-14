"""Approval-gated order creation for AI proposals.

Why this module exists
----------------------
``app/api/v1/routers/orders.py`` and ``app/services/orders.py`` are owned by the
orders worker. The AI module needs two guarantees that are specific to the
human-in-the-loop flow:

1. **Nothing exists before the farmer approves.** The approval node only writes
   a ``HumanApproval`` proposal; orders are created by this module after a
   decision.
2. **Exactly once, even on a retried decision.** Each allocation carries a
   deterministic ``Order.idempotency_key`` (``ai-approval:{approval_id}:{demand}``),
   unique in the database, so replaying the decision returns the existing orders
   instead of reserving stock twice. Inventory is taken with a *conditional
   UPDATE* (``quantity_reserved + qty <= quantity``) and the ``rowcount`` check,
   never a read-modify-write.

Both orders of one approval are written in a single transaction and committed
once, so a failure leaves no half-order behind.

INTEGRATOR NOTE: ``app/services/orders.create_order`` performs the same kind of
conditional reservation; if the orders owner exposes a multi-allocation approval
helper, this module can delegate to it. Until then this is a deliberate,
documented duplication (single source of truth for AI-driven orders).
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.constants import (
    CURRENCY,
    LISTING_RESERVED,
    LISTING_SELLABLE,
    ORDER_DRAFT,
    PLATFORM_FEE_RATE,
)
from app.core.errors import ConflictError, NotFoundError, ValidationFailed
from app.models import (
    DemandRequest,
    Order,
    OrderItem,
    PlatformConfig,
    ProduceListing,
    Reservation,
    User,
    utcnow,
)
from app.services import units as unit_service
from app.services.audit import record as audit_record
from app.services.audit import snapshot
from app.services.ids import business_reference
from app.services.notifications import notify
from app.services.realtime import TOPIC_ORDERS, manager

RESERVATION_TTL_HOURS = 48


# --------------------------------------------------------------------------- #
# Proposal merging (approve vs modify)
# --------------------------------------------------------------------------- #
def _fee_rate(db: Session) -> tuple[float, str]:
    row = db.execute(
        select(PlatformConfig).where(PlatformConfig.key == "platform_fee_rate")
    ).scalar_one_or_none()
    if row is not None and isinstance(row.value, dict) and isinstance(row.value.get("value"), (int, float)):
        return float(row.value["value"]), "platform_config:platform_fee_rate"
    return float(PLATFORM_FEE_RATE), "constants.PLATFORM_FEE_RATE"


def idempotency_key(approval_id: str, allocation: dict[str, Any]) -> str:
    reference = allocation.get("demand_id") or allocation.get("buyer_id") or allocation.get("index")
    return f"ai-approval:{approval_id}:{reference}"


def merge_modifications(
    proposal: dict[str, Any], modifications: dict[str, Any] | None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Apply the user's modifications and return ``(allocations, applied_diff)``."""
    allocations = [dict(item) for item in (proposal.get("allocations") or [])]
    if not modifications:
        return allocations, []
    if isinstance(modifications.get("requested"), dict):
        # ``HumanApproval.modifications`` stores the user's request under
        # "requested" and the applied diff beside it; unwrap the request.
        modifications = modifications["requested"]

    applied: list[dict[str, Any]] = []
    per_allocation = modifications.get("allocations") or []
    for change in per_allocation:
        if not isinstance(change, dict):
            continue
        target = None
        for allocation in allocations:
            if change.get("demand_id") and allocation.get("demand_id") == change.get("demand_id"):
                target = allocation
                break
            if change.get("buyer_id") and allocation.get("buyer_id") == change.get("buyer_id"):
                target = allocation
                break
        if target is None:
            continue
        for field in ("quantity", "unit_price", "unit"):
            if field in change and change[field] is not None:
                before = target.get(field)
                if before != change[field]:
                    target[field] = change[field]
                    applied.append(
                        {
                            "scope": target.get("demand_reference") or target.get("buyer_name"),
                            "field": field,
                            "from": before,
                            "to": change[field],
                        }
                    )

    for field in ("unit_price", "quantity"):
        if field in modifications and modifications[field] is not None and len(allocations) == 1:
            before = allocations[0].get(field)
            if before != modifications[field]:
                allocations[0][field] = modifications[field]
                applied.append(
                    {"scope": allocations[0].get("demand_reference") or "allocation", "field": field,
                     "from": before, "to": modifications[field]}
                )
    if modifications.get("drop_demand_ids"):
        drops = set(modifications["drop_demand_ids"])
        kept = [allocation for allocation in allocations if allocation.get("demand_id") not in drops]
        for allocation in allocations:
            if allocation.get("demand_id") in drops:
                applied.append(
                    {"scope": allocation.get("demand_reference"), "field": "dropped", "from": True, "to": False}
                )
        allocations = kept
    return allocations, applied


# --------------------------------------------------------------------------- #
# Reservation helper (conditional UPDATE, rowcount checked)
# --------------------------------------------------------------------------- #
def _reserve(db: Session, listing: ProduceListing, quantity: float) -> None:
    result = db.execute(
        update(ProduceListing)
        .where(
            ProduceListing.id == listing.id,
            ProduceListing.status.in_(LISTING_SELLABLE),
            ProduceListing.quantity_reserved + quantity <= ProduceListing.quantity,
        )
        .values(quantity_reserved=ProduceListing.quantity_reserved + quantity)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        fresh = db.execute(select(ProduceListing).where(ProduceListing.id == listing.id)).scalar_one_or_none()
        available = None
        if fresh is not None:
            available = round(float(fresh.quantity or 0) - float(fresh.quantity_reserved or 0), 3)
        raise ConflictError(
            "Insufficient unreserved stock for this listing",
            code="insufficient_inventory",
            details={
                "listing_id": listing.id,
                "requested": quantity,
                "available": available,
                "listing_status": fresh.status if fresh is not None else None,
            },
        )
    db.execute(
        update(ProduceListing)
        .where(ProduceListing.id == listing.id, ProduceListing.quantity_reserved >= ProduceListing.quantity)
        .values(status=LISTING_RESERVED)
        .execution_options(synchronize_session=False)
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
        .execution_options(synchronize_session=False)
    )
    db.expire(listing)


def order_payload(order: Order) -> dict[str, Any]:
    return {
        "id": order.id,
        "order_number": order.order_number,
        "listing_id": order.listing_id,
        "demand_id": order.demand_id,
        "buyer_id": order.buyer_id,
        "farmer_id": order.farmer_id,
        "crop_name": order.crop_name,
        "quantity": float(order.quantity or 0),
        "unit": order.unit,
        "quantity_kg": float(order.quantity_kg or 0),
        "unit_price": float(order.unit_price or 0),
        "subtotal": float(order.subtotal or 0),
        "platform_fee": float(order.platform_fee or 0),
        "total_amount": float(order.total_amount or 0),
        "currency": order.currency,
        "status": order.status,
        "payment_status": order.payment_status,
        "approval_id": order.approval_id,
        "is_demo": bool(order.is_demo),
        "reserved_at": order.reserved_at.isoformat() if order.reserved_at else None,
        "created_at": order.created_at.isoformat() if order.created_at else None,
    }


# --------------------------------------------------------------------------- #
# Public entry point
# --------------------------------------------------------------------------- #
def create_orders_from_approval(
    db: Session,
    *,
    approval,
    actor: User,
    ip_address: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Create one order per approved allocation, exactly once.

    Returns ``{"orders": [...], "created": n, "replayed": n, "diff": [...]}``.
    The caller commits (the graph node owns the transaction).
    """
    proposal = dict(approval.proposed_action or {})
    allocations, applied_diff = merge_modifications(proposal, approval.modifications or {})
    if not allocations:
        raise ValidationFailed(
            "The approval has no allocations to order",
            code="approval_payload_invalid",
            details={"approval_id": approval.id},
        )

    fee_rate, fee_source = _fee_rate(db)
    created = 0
    replayed = 0
    orders: list[Order] = []

    for index, allocation in enumerate(allocations):
        allocation = {**allocation, "index": index}
        key = idempotency_key(approval.id, allocation)
        existing = db.execute(select(Order).where(Order.idempotency_key == key)).scalar_one_or_none()
        if existing is not None:
            replayed += 1
            orders.append(existing)
            continue

        listing = db.get(ProduceListing, allocation.get("listing_id") or proposal.get("listing_id"))
        if listing is None:
            raise NotFoundError(
                f"Listing '{allocation.get('listing_id')}' not found",
                code="listing_not_found",
            )
        if listing.status not in LISTING_SELLABLE:
            raise ConflictError(
                f"Listing {listing.reference} is {listing.status} and cannot be ordered",
                code="listing_not_orderable",
                details={"listing_status": listing.status},
            )

        quantity = float(allocation.get("quantity") or 0)
        if quantity <= 0:
            raise ValidationFailed(
                "Allocation quantity must be greater than zero",
                code="invalid_quantity",
                details={"allocation": allocation},
            )
        unit = (allocation.get("unit") or listing.unit or "kg").strip()
        factor, factor_source = unit_service.kg_per_unit(db, unit, listing.crop_id, listing.crop_name)
        quantity_kg = unit_service.to_kg(quantity, unit, factor)

        unit_price = allocation.get("unit_price")
        if unit_price is None:
            if listing.unit_price is None:
                raise ValidationFailed(
                    "Neither the allocation nor the listing carries a price", code="no_price"
                )
            unit_price = float(listing.unit_price)
            allocation["price_source"] = "listing.asking_price"
        else:
            unit_price = float(unit_price)
            allocation["price_source"] = "approved_proposal"
        if unit_price <= 0:
            raise ValidationFailed("unit_price must be greater than zero", code="invalid_price")

        buyer_id = allocation.get("buyer_id")
        if not buyer_id:
            demand = db.get(DemandRequest, allocation["demand_id"]) if allocation.get("demand_id") else None
            buyer_id = demand.buyer_id if demand is not None else None
        if not buyer_id:
            raise ValidationFailed("Allocation has no buyer", code="missing_buyer")
        if buyer_id == listing.farmer_id:
            raise ValidationFailed("Buyer and farmer must be different parties", code="same_party")

        demand = db.get(DemandRequest, allocation["demand_id"]) if allocation.get("demand_id") else None
        subtotal = round(quantity * unit_price, 2)
        platform_fee = round(subtotal * fee_rate, 2)
        now = utcnow()

        order = Order(
            order_number=business_reference("order"),
            listing_id=listing.id,
            demand_id=demand.id if demand is not None else None,
            buyer_id=buyer_id,
            farmer_id=listing.farmer_id,
            crop_id=listing.crop_id,
            crop_name=listing.crop_name,
            quantity=quantity,
            unit=unit,
            quantity_kg=quantity_kg,
            unit_price=unit_price,
            subtotal=subtotal,
            logistics_fee=0.0,
            platform_fee=platform_fee,
            total_amount=round(subtotal + platform_fee, 2),
            currency=CURRENCY,
            status=ORDER_DRAFT,
            payment_status="unpaid",
            delivery_address=allocation.get("delivery_address") or (demand.delivery_address if demand else None),
            delivery_latitude=allocation.get("delivery_latitude") or (demand.latitude if demand else None),
            delivery_longitude=allocation.get("delivery_longitude") or (demand.longitude if demand else None),
            idempotency_key=key,
            is_demo=bool(listing.is_demo),
            approval_id=approval.id,
            reserved_at=now,
            meta={
                "source": "ai_approval",
                "approval_id": approval.id,
                "ai_task_id": approval.task_id,
                "price_source": allocation["price_source"],
                "price_breakdown": {
                    "unit_price": unit_price,
                    "quantity": quantity,
                    "subtotal": subtotal,
                    "platform_fee": platform_fee,
                    "platform_fee_rate": fee_rate,
                    "platform_fee_source": fee_source,
                },
                "unit_conversion": {
                    "unit": unit,
                    "kg_per_unit": float(factor),
                    "source": factor_source,
                    "quantity_kg": quantity_kg,
                },
                "transport_estimate": proposal.get("transport_estimate"),
                "risk_flags": [flag.get("code") for flag in (proposal.get("risk_flags") or [])],
            },
        )
        db.add(order)
        db.flush()

        db.add(
            OrderItem(
                order_id=order.id,
                listing_id=listing.id,
                crop_id=listing.crop_id,
                crop_name=listing.crop_name,
                quantity=quantity,
                unit=unit,
                unit_price=unit_price,
                line_total=subtotal,
                quality_grade=listing.quality_grade,
            )
        )
        _reserve(db, listing, quantity)
        db.add(
            Reservation(
                listing_id=listing.id,
                demand_id=order.demand_id,
                order_id=order.id,
                quantity=quantity,
                quantity_kg=quantity_kg,
                status="active",
                expires_at=now + timedelta(hours=RESERVATION_TTL_HOURS),
            )
        )
        audit_record(
            db,
            action="order.created_from_ai_approval",
            entity_type="order",
            entity_id=order.id,
            actor=actor,
            after=snapshot(order),
            ip_address=ip_address,
            request_id=request_id or f"approval:{approval.id}",
        )
        for user_id, title in (
            (order.farmer_id, "AI order created after your approval"),
            (order.buyer_id, "New order proposed by AGROCONNECT AI"),
        ):
            notify(
                db,
                user=user_id,
                title=title,
                body=(
                    f"Order {order.order_number}: {quantity:g} {unit} of {order.crop_name} "
                    f"at {unit_price:,.2f} NGN per {unit}."
                ),
                category="orders",
                channels=("in_app",),
                template="ai.order.created",
                payload={"order_id": order.id, "order_number": order.order_number,
                         "approval_id": approval.id},
                dedupe_key=f"ai-order:{order.id}:{user_id}:created",
            )
        manager.publish(
            TOPIC_ORDERS,
            {"type": "order.created", "order_id": order.id, "order_number": order.order_number,
             "status": order.status, "source": "ai_approval", "approval_id": approval.id},
        )
        orders.append(order)
        created += 1

    db.flush()
    return {
        "orders": [order_payload(order) for order in orders],
        "created": created,
        "replayed": replayed,
        "diff": applied_diff,
        "fee_rate": fee_rate,
        "fee_source": fee_source,
    }
