r"""Escrow: buyer funds are held when payment is verified and released to the
farmer only after delivery is confirmed; goods are reserved at order creation.

State machine::

    pending --(verified payment)--> held --(buyer confirms receipt)--> released
                                     | \--(dispute)--> disputed --(staff refund)--> refunded
                                     \--(order refunded / cancelled)--> refunded

Every transition writes an audit row and notifies both parties. Functions here
never commit; the calling service/router owns the transaction.
"""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Escrow, Order, Payment, User, utcnow
from app.services import audit
from app.services.ids import business_reference
from app.services.notifications import notify

ESCROW_PENDING = "pending"
ESCROW_HELD = "held"
ESCROW_RELEASED = "released"
ESCROW_DISPUTED = "disputed"
ESCROW_REFUNDED = "refunded"
ESCROW_STATUSES = [ESCROW_PENDING, ESCROW_HELD, ESCROW_RELEASED, ESCROW_DISPUTED, ESCROW_REFUNDED]

DISPUTE_WINDOW_HOURS = 48


def get_for_order(db: Session, order_id: str) -> Escrow | None:
    return db.execute(select(Escrow).where(Escrow.order_id == order_id)).scalar_one_or_none()


def ensure(db: Session, order: Order) -> Escrow:
    escrow = get_for_order(db, order.id)
    if escrow is not None:
        return escrow
    escrow = Escrow(
        order_id=order.id,
        reference=business_reference("escrow"),
        buyer_id=order.buyer_id,
        farmer_id=order.farmer_id,
        amount=float(order.total_amount or 0),
        currency=order.currency or "NGN",
        status=ESCROW_PENDING,
    )
    db.add(escrow)
    db.flush()
    return escrow


def hold_for_order(db: Session, order: Order, payment: Payment | None = None,
                   actor: User | None = None) -> Escrow:
    """Called when a payment is verified: buyer money is now held in escrow."""
    escrow = ensure(db, order)
    if escrow.status != ESCROW_PENDING:
        return escrow  # idempotent: already held / released / refunded
    escrow.status = ESCROW_HELD
    escrow.held_at = utcnow()
    escrow.amount = float(payment.amount) if payment is not None else float(order.total_amount or 0)
    escrow.release_due_at = utcnow() + timedelta(hours=DISPUTE_WINDOW_HOURS)
    escrow.payment_id = payment.id if payment is not None else escrow.payment_id
    audit.record(db, action="escrow.held", entity_type="escrow", entity_id=escrow.id, actor=actor,
                 after={"order_id": order.id, "amount": escrow.amount, "currency": escrow.currency,
                        "payment_id": escrow.payment_id})
    for user_id, title, body in (
        (order.buyer_id, "Payment held in escrow",
         f"{escrow.currency} {escrow.amount:,.2f} for order {order.order_number} is held until you confirm delivery."),
        (order.farmer_id, "Buyer payment secured",
         f"{escrow.currency} {escrow.amount:,.2f} for order {order.order_number} is held in escrow and releases on delivery confirmation."),
    ):
        notify(db, user=user_id, title=title, body=body, category="orders", channels=("in_app", "whatsapp"),
               template="escrow.held", payload={"order_id": order.id, "escrow_id": escrow.id, "amount": escrow.amount},
               dedupe_key=f"escrow:{escrow.id}:held:{user_id}")
    return escrow


def mark_disputed(db: Session, order: Order, actor: User | None = None) -> Escrow | None:
    """A dispute freezes the escrow until staff resolve it."""
    escrow = get_for_order(db, order.id)
    if escrow is None or escrow.status not in (ESCROW_HELD,):
        return escrow
    escrow.status = ESCROW_DISPUTED
    audit.record(db, action="escrow.disputed", entity_type="escrow", entity_id=escrow.id, actor=actor,
                 after={"order_id": order.id, "amount": escrow.amount})
    return escrow


def release_for_order(db: Session, order: Order, actor: User | None = None,
                      basis: str = "buyer_confirmed_receipt") -> Escrow | None:
    """Release held funds to the farmer. Idempotent; never releases a disputed escrow."""
    escrow = get_for_order(db, order.id)
    if escrow is None or escrow.status != ESCROW_HELD:
        return escrow
    escrow.status = ESCROW_RELEASED
    escrow.released_at = utcnow()
    escrow.release_basis = basis
    escrow.released_by = actor.id if actor is not None else None
    audit.record(db, action="escrow.released", entity_type="escrow", entity_id=escrow.id, actor=actor,
                 after={"order_id": order.id, "amount": escrow.amount, "basis": basis})
    for user_id, title, body in (
        (order.farmer_id, "Escrow released to you",
         f"{escrow.currency} {escrow.amount:,.2f} for order {order.order_number} has been released after delivery confirmation."),
        (order.buyer_id, "Escrow settled",
         f"Your escrow payment for order {order.order_number} was released to the farmer after you confirmed receipt."),
    ):
        notify(db, user=user_id, title=title, body=body, category="orders", channels=("in_app", "whatsapp"),
               template="escrow.released", payload={"order_id": order.id, "escrow_id": escrow.id, "amount": escrow.amount},
               dedupe_key=f"escrow:{escrow.id}:released:{user_id}")
    return escrow


def refund_for_order(db: Session, order: Order, actor: User | None = None,
                     reason: str = "order refunded") -> Escrow | None:
    """Return held (or disputed) funds to the buyer. Idempotent."""
    escrow = get_for_order(db, order.id)
    if escrow is None or escrow.status not in (ESCROW_HELD, ESCROW_DISPUTED):
        return escrow
    escrow.status = ESCROW_REFUNDED
    escrow.refunded_at = utcnow()
    escrow.notes = reason
    audit.record(db, action="escrow.refunded", entity_type="escrow", entity_id=escrow.id, actor=actor,
                 after={"order_id": order.id, "amount": escrow.amount, "reason": reason})
    notify(db, user=order.buyer_id, title="Escrow refunded", category="orders", channels=("in_app", "whatsapp"),
           body=f"{escrow.currency} {escrow.amount:,.2f} for order {order.order_number} was refunded from escrow ({reason}).",
           template="escrow.refunded", payload={"order_id": order.id, "escrow_id": escrow.id, "amount": escrow.amount},
           dedupe_key=f"escrow:{escrow.id}:refunded:{order.buyer_id}")
    return escrow


def escrow_view(escrow: Escrow, order: Order | None) -> dict:
    goods_reserved = bool(order is not None and order.status not in ("cancelled", "refunded"))
    return {
        "id": escrow.id,
        "reference": escrow.reference,
        "order_id": escrow.order_id,
        "order_number": order.order_number if order else None,
        "order_status": order.status if order else None,
        "buyer_id": escrow.buyer_id,
        "farmer_id": escrow.farmer_id,
        "amount": float(escrow.amount or 0),
        "currency": escrow.currency,
        "status": escrow.status,
        "held_at": escrow.held_at,
        "release_due_at": escrow.release_due_at,
        "released_at": escrow.released_at,
        "refunded_at": escrow.refunded_at,
        "release_basis": escrow.release_basis,
        "notes": escrow.notes,
        "payment_id": escrow.payment_id,
        "goods": {
            "held": goods_reserved,
            "quantity_kg": float(order.quantity_kg or 0) if order else 0.0,
            "basis": "inventory reserved atomically when the order was created",
        },
        "is_demo": True if order is None or getattr(order, "is_demo", False) else False,
        "next_step": {
            ESCROW_PENDING: "Awaiting verified payment from the buyer.",
            ESCROW_HELD: "Funds held. Release happens when the buyer confirms receipt.",
            ESCROW_DISPUTED: "Frozen while the dispute is reviewed by support.",
            ESCROW_RELEASED: "Settled: funds released to the farmer.",
            ESCROW_REFUNDED: "Settled: funds returned to the buyer.",
        }.get(escrow.status, ""),
    }


def visible_query(db: Session, user: User, *, status: str | None = None, order_id: str | None = None):
    from app.constants import ROLE_ADMIN, ROLE_SUPPORT

    stmt = select(Escrow)
    if user.role not in (ROLE_ADMIN, ROLE_SUPPORT):
        stmt = stmt.where((Escrow.buyer_id == user.id) | (Escrow.farmer_id == user.id))
    if status:
        stmt = stmt.where(Escrow.status == status)
    if order_id:
        stmt = stmt.where(Escrow.order_id == order_id)
    return stmt.order_by(Escrow.created_at.desc())


def summary(db: Session, user: User | None = None) -> dict:
    stmt = select(Escrow.status, func.count(Escrow.id), func.coalesce(func.sum(Escrow.amount), 0.0)).group_by(Escrow.status)
    if user is not None:
        from app.constants import ROLE_ADMIN, ROLE_SUPPORT

        if user.role not in (ROLE_ADMIN, ROLE_SUPPORT):
            stmt = stmt.where((Escrow.buyer_id == user.id) | (Escrow.farmer_id == user.id))
    rows = db.execute(stmt).all()
    by_status = {status: {"count": int(count), "amount": float(amount or 0)} for status, count, amount in rows}
    for status in ESCROW_STATUSES:
        by_status.setdefault(status, {"count": 0, "amount": 0.0})
    return {
        "as_of": utcnow(),
        "currency": "NGN",
        "by_status": by_status,
        "held_amount": by_status[ESCROW_HELD]["amount"] + by_status[ESCROW_DISPUTED]["amount"],
        "released_amount": by_status[ESCROW_RELEASED]["amount"],
        "refunded_amount": by_status[ESCROW_REFUNDED]["amount"],
        "total_escrows": sum(v["count"] for v in by_status.values()),
        "rule": "Released only after buyer-confirmed delivery; disputed escrows are frozen until staff resolve",
    }
