"""Payment service: initiate, provider verification, idempotent webhooks, refunds.

Guarantees
----------
* A payment is only ever marked ``paid`` after server-side provider
  verification (``verify``) or a signature-validated webhook - never because a
  client claimed success.
* Webhook delivery is idempotent: ``PaymentEvent.event_id`` (provider event id)
  is unique, so re-delivering the same event records one event, one paid
  payment and one order transition.
* Order transitions go through ``app.services.orders.transition`` so the legal
  state machine is never bypassed.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.constants import (
    ORDER_ACCEPTED,
    ORDER_AWAITING_PAYMENT,
    ORDER_REFUNDED,
    ORDER_RESERVED,
    ORDER_TRANSITIONS,
    PAYMENT_FAILED,
    PAYMENT_INITIATED,
    PAYMENT_PAID,
    PAYMENT_PENDING,
    PAYMENT_REFUNDED,
    CURRENCY,
)
from app.core.errors import ConflictError, NotFoundError, PermissionDenied, ValidationFailed
from app.integrations import payments as gateway
from app.models import Order, Payment, PaymentEvent, User, utcnow
from app.services import orders as order_service
from app.services.audit import record as audit_record
from app.services.audit import snapshot
from app.services.ids import business_reference
from app.services.notifications import notify
from app.services.realtime import TOPIC_ORDERS, manager

PAY_SUCCESS_STATES = {"success", "successful", "paid", "completed"}
PAY_FAILURE_STATES = {"failed", "abandoned", "cancelled", "reversed"}


# --------------------------------------------------------------------------- #
# Serialisation
# --------------------------------------------------------------------------- #
def payment_view(payment: Payment) -> dict:
    raw = payment.raw or {}
    return {
        "id": payment.id,
        "order_id": payment.order_id,
        "provider": payment.provider,
        "reference": payment.reference,
        "provider_reference": payment.provider_reference,
        "amount": float(payment.amount or 0),
        "currency": payment.currency,
        "status": payment.status,
        "channel": payment.channel,
        "authorization_url": payment.authorization_url,
        "idempotency_key": payment.idempotency_key,
        "paid_at": payment.paid_at.isoformat() if payment.paid_at else None,
        "failure_reason": payment.failure_reason,
        "created_at": payment.created_at.isoformat() if payment.created_at else None,
        "updated_at": payment.updated_at.isoformat() if payment.updated_at else None,
        "simulated": bool(raw.get("simulated")) if isinstance(raw, dict) else False,
        "provider_mode": "sandbox_demo" if payment.provider == "demo" else "live",
        "raw_excerpt": {k: raw.get(k) for k in ("provider", "status", "reference", "simulated")} if isinstance(raw, dict) else {},
    }


def event_view(event: PaymentEvent) -> dict:
    return {
        "id": event.id,
        "provider": event.provider,
        "event_id": event.event_id,
        "event_type": event.event_type,
        "order_id": event.order_id,
        "signature_valid": event.signature_valid,
        "processed_at": event.processed_at.isoformat() if event.processed_at else None,
        "created_at": event.created_at.isoformat() if event.created_at else None,
    }


def get_payment(db: Session, payment_id: str) -> Payment:
    payment = db.get(Payment, payment_id)
    if payment is None:
        payment = db.execute(select(Payment).where(Payment.reference == payment_id)).scalar_one_or_none()
    if payment is None:
        raise NotFoundError(f"Payment '{payment_id}' not found")
    return payment


# --------------------------------------------------------------------------- #
# Initiation
# --------------------------------------------------------------------------- #
def initiate_payment(db: Session, *, actor: User, order: Order, provider_name: str | None = None,
                     callback_url: str | None = None, ip_address: str | None = None,
                     request_id: str | None = None) -> dict:
    if actor.id not in {order.buyer_id, order.farmer_id} and not order_service.sees_all_orders(actor):
        raise PermissionDenied("Only the buyer, farmer or staff may pay for this order", code="not_order_party")
    if order.payment_status == "paid" or order.status == PAYMENT_PAID:
        raise ConflictError(
            f"Order {order.order_number} is already paid",
            code="order_already_paid",
            details={"order_status": order.status, "payment_status": order.payment_status},
        )
    if order.status in ("cancelled", "refunded"):
        raise ConflictError(
            f"Order {order.order_number} is {order.status} and cannot be paid",
            code="order_not_payable",
            details={"order_status": order.status},
        )

    provider = gateway.get_provider(provider_name, db=db)

    existing = db.execute(
        select(Payment)
        .where(
            Payment.order_id == order.id,
            Payment.provider == provider.name,
            Payment.status.in_([PAYMENT_INITIATED, PAYMENT_PENDING]),
        )
        .order_by(Payment.created_at.desc())
    ).scalars().first()
    if existing is not None:
        if order.status in (ORDER_ACCEPTED, ORDER_RESERVED):
            order_service.transition(db, order, ORDER_AWAITING_PAYMENT, actor=actor,
                                     request_id=request_id, ip_address=ip_address)
            db.commit()
        return {"payment": payment_view(existing), "replayed": True, "provider_status": gateway.provider_status()}

    reference = business_reference("payment")
    buyer = db.get(User, order.buyer_id)
    init = provider.initialize(
        reference=reference,
        amount=float(order.total_amount or 0),
        currency=order.currency or CURRENCY,
        email=buyer.email if buyer else None,
        callback_url=callback_url,
        metadata={"order_id": order.id, "order_number": order.order_number},
    )

    payment = Payment(
        order_id=order.id,
        provider=provider.name,
        reference=reference,
        provider_reference=init.get("provider_reference"),
        amount=float(order.total_amount or 0),
        currency=order.currency or CURRENCY,
        status=PAYMENT_INITIATED,
        authorization_url=init.get("authorization_url"),
        idempotency_key=f"payment:{reference}",
        raw={**(init.get("raw") or {}), "simulated": bool(init.get("simulated")),
             "authorization_url": init.get("authorization_url")},
    )
    db.add(payment)
    db.flush()

    if order.status in (ORDER_ACCEPTED, ORDER_RESERVED):
        order_service.transition(db, order, ORDER_AWAITING_PAYMENT, actor=actor,
                                 request_id=request_id, ip_address=ip_address)

    audit_record(db, action="payment.initiated", entity_type="payment", entity_id=payment.id, actor=actor,
                 after=snapshot(payment), ip_address=ip_address, request_id=request_id)
    db.commit()
    db.refresh(payment)
    return {
        "payment": payment_view(payment),
        "authorization_url": payment.authorization_url,
        "provider_status": gateway.provider_status(),
        "simulated": payment.provider == "demo",
        "replayed": False,
        "next_step": (
            f"POST /api/v1/payments/demo/{payment.reference}/pay to settle this sandbox checkout"
            if payment.provider == "demo"
            else "Redirect the buyer to authorization_url; the provider calls the webhook on completion"
        ),
    }


# --------------------------------------------------------------------------- #
# Verified settlement
# --------------------------------------------------------------------------- #
def apply_verified_payment(db: Session, payment: Payment, *, provider_reference: str | None = None,
                           channel: str | None = None, amount: float | None = None,
                           raw: dict | None = None, actor: User | None = None,
                           source: str = "provider_verification") -> dict:
    """Mark a payment paid and advance the order. Idempotent on payment status."""
    if payment.status == PAYMENT_PAID:
        return {"applied": False, "reason": "already_paid", "payment_id": payment.id,
                "order_status": db.get(Order, payment.order_id).status if db.get(Order, payment.order_id) else None}

    if amount is not None and abs(float(amount) - float(payment.amount or 0)) > 0.01:
        payment.status = PAYMENT_FAILED
        payment.failure_reason = f"Amount mismatch: provider reported {amount}, expected {payment.amount}"
        audit_record(db, action="payment.amount_mismatch", entity_type="payment", entity_id=payment.id,
                     before={"status": PAYMENT_INITIATED}, after=snapshot(payment))
        db.commit()
        return {"applied": False, "reason": "amount_mismatch", "payment_id": payment.id,
                "expected": float(payment.amount or 0), "received": amount}

    before = snapshot(payment)
    payment.status = PAYMENT_PAID
    payment.paid_at = utcnow()
    payment.provider_reference = provider_reference or payment.provider_reference
    if channel:
        payment.channel = channel
    payment.raw = {**(payment.raw or {}), **(raw or {}), "verified_via": source}

    order = db.get(Order, payment.order_id)
    order.payment_status = "paid"
    order.paid_at = order.paid_at or utcnow()

    transitioned = False
    if order.status != "paid":
        if "paid" in ORDER_TRANSITIONS.get(order.status, []):
            order_service.transition(db, order, "paid", actor=actor, note=f"payment {payment.reference} verified")
            transitioned = True
        else:
            audit_record(
                db,
                action="payment.recorded_without_transition",
                entity_type="order",
                entity_id=order.id,
                actor=actor,
                after={"order_status": order.status, "payment_reference": payment.reference},
            )

    from app.services import escrow as escrow_service

    escrow_service.hold_for_order(db, order, payment, actor=actor)
    audit_record(db, action="payment.paid", entity_type="payment", entity_id=payment.id, actor=actor,
                 before=before, after=snapshot(payment))
    for user_id in {order.buyer_id, order.farmer_id}:
        notify(
            db,
            user=user_id,
            title="Payment received",
            body=f"Payment {payment.reference} for order {order.order_number} was verified ({payment.provider}).",
            category="orders",
            channels=("in_app", "whatsapp"),
            template="payment.paid",
            payload={"order_id": order.id, "payment_id": payment.id, "reference": payment.reference,
                     "provider": payment.provider, "simulated": payment.provider == "demo"},
            dedupe_key=f"payment:{payment.id}:paid:{user_id}",
        )
    manager.publish(TOPIC_ORDERS, {"type": "payment.paid", "order_id": order.id,
                                  "payment_id": payment.id, "status": order.status})
    db.commit()
    db.refresh(payment)
    return {"applied": True, "payment_id": payment.id, "order_status": order.status,
            "order_transitioned": transitioned, "status": payment.status}


def verify_payment(db: Session, *, reference: str, provider_name: str | None = None,
                   actor: User | None = None, ip_address: str | None = None,
                   request_id: str | None = None) -> dict:
    """Server-side provider verification of a checkout reference."""
    payment = db.execute(select(Payment).where(Payment.reference == reference)).scalar_one_or_none()
    if payment is None:
        payment = db.execute(select(Payment).where(Payment.provider_reference == reference)).scalar_one_or_none()
    if payment is None:
        raise NotFoundError(f"Payment reference '{reference}' not found")

    provider = gateway.get_provider(provider_name or payment.provider, db=db)
    result = provider.verify(payment.reference, payment=payment)
    status = result.get("status") or "pending"

    outcome: dict[str, Any]
    if status == "paid":
        outcome = apply_verified_payment(
            db,
            payment,
            provider_reference=result.get("provider_reference"),
            channel=result.get("channel"),
            amount=result.get("amount"),
            raw={"verification": result.get("raw")},
            actor=actor,
            source="verify_endpoint",
        )
    elif status == "failed":
        payment.status = PAYMENT_FAILED
        payment.failure_reason = "Provider reported a failed transaction"
        audit_record(db, action="payment.failed", entity_type="payment", entity_id=payment.id, actor=actor,
                     after=snapshot(payment), ip_address=ip_address, request_id=request_id)
        db.commit()
        outcome = {"applied": False, "reason": "provider_failed", "payment_id": payment.id}
    else:
        if payment.status == PAYMENT_INITIATED:
            payment.status = PAYMENT_PENDING
            db.commit()
        outcome = {"applied": False, "reason": "pending", "payment_id": payment.id}

    return {
        "payment": payment_view(payment),
        "verification": {
            "provider": provider.name,
            "provider_status": status,
            "amount": result.get("amount"),
            "simulated": bool(result.get("simulated")),
            "checked_at": utcnow().isoformat(),
        },
        "outcome": outcome,
    }


# --------------------------------------------------------------------------- #
# Webhooks
# --------------------------------------------------------------------------- #
def _event_reference(data: dict) -> str | None:
    return data.get("reference") or data.get("tx_ref") or data.get("txRef")


def _event_amount(provider_name: str, data: dict) -> float | None:
    amount = data.get("amount")
    if amount is None:
        return None
    amount = float(amount)
    return round(amount / 100, 2) if provider_name in {"paystack", "demo"} else round(amount, 2)


def _event_status(data: dict) -> str:
    raw = str(data.get("status") or "").strip().lower()
    if raw in PAY_SUCCESS_STATES:
        return "paid"
    if raw in PAY_FAILURE_STATES:
        return "failed"
    return "pending"


def handle_webhook(db: Session, provider_name: str, raw_body: bytes,
                   headers: dict[str, str]) -> dict:
    """Signature-verify, dedupe on the provider event id, then settle the payment."""
    provider = gateway.get_provider(provider_name, db=db)
    payload, valid = provider.verify_webhook(raw_body, headers)
    if not valid:
        raise ValidationFailed(
            "Webhook signature verification failed",
            code="invalid_signature",
            details={"provider": provider_name},
        )

    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    reference = _event_reference(data)
    event_type = payload.get("event") or payload.get("event.type") or payload.get("event_type") or "charge.success"
    raw_event_id = data.get("id") or payload.get("id") or f"{event_type}:{reference}"
    event_id = f"{provider_name}:{raw_event_id}"

    event = db.execute(select(PaymentEvent).where(PaymentEvent.event_id == event_id)).scalar_one_or_none()
    if event is not None and event.processed_at is not None:
        payment = db.execute(select(Payment).where(Payment.reference == reference)).scalar_one_or_none() \
            if reference else None
        return {
            "provider": provider_name,
            "event_id": event_id,
            "replayed": True,
            "signature_valid": True,
            "payment": payment_view(payment) if payment else None,
            "order_id": event.order_id,
            "message": "Event already processed (idempotent replay)",
        }

    if event is None:
        event = PaymentEvent(
            provider=provider_name,
            event_id=event_id,
            event_type=str(event_type),
            payload=payload if isinstance(payload, dict) else {"raw": str(payload)},
            signature_valid=True,
        )
        db.add(event)
        try:
            db.flush()
        except IntegrityError:  # concurrent duplicate delivery
            db.rollback()
            existing = db.execute(select(PaymentEvent).where(PaymentEvent.event_id == event_id)).scalar_one_or_none()
            return {
                "provider": provider_name,
                "event_id": event_id,
                "replayed": True,
                "signature_valid": True,
                "payment": None,
                "order_id": existing.order_id if existing else None,
                "message": "Duplicate event delivered concurrently",
            }

    if not reference:
        event.processed_at = utcnow()
        db.commit()
        return {"provider": provider_name, "event_id": event_id, "replayed": False,
                "signature_valid": True, "payment": None, "message": "Event had no payment reference"}

    payment = db.execute(select(Payment).where(Payment.reference == reference)).scalar_one_or_none()
    if payment is None:
        event.processed_at = utcnow()
        db.commit()
        return {"provider": provider_name, "event_id": event_id, "replayed": False,
                "signature_valid": True, "payment": None,
                "message": f"No payment found for reference {reference}"}

    event.order_id = payment.order_id
    status = _event_status(data)
    if status == "paid":
        outcome = apply_verified_payment(
            db,
            payment,
            provider_reference=str(data.get("provider_reference") or data.get("id") or payment.provider_reference or reference),
            channel=data.get("channel"),
            amount=_event_amount(provider_name, data),
            raw={"webhook_event_id": event_id, "event_type": str(event_type)},
            source="webhook",
        )
    elif status == "failed":
        payment.status = PAYMENT_FAILED
        payment.failure_reason = str(data.get("gateway_response") or "Provider reported failure")
        outcome = {"applied": False, "reason": "provider_failed"}
    else:
        payment.status = PAYMENT_PENDING if payment.status == PAYMENT_INITIATED else payment.status
        outcome = {"applied": False, "reason": "pending"}

    event.processed_at = utcnow()
    audit_record(db, action="payment.webhook_processed", entity_type="payment", entity_id=payment.id,
                 after={"event_id": event_id, "event_type": str(event_type), "outcome": outcome})
    db.commit()
    db.refresh(event)
    db.refresh(payment)
    return {
        "provider": provider_name,
        "event_id": event_id,
        "event_type": str(event_type),
        "replayed": False,
        "signature_valid": True,
        "payment": payment_view(payment),
        "order_id": payment.order_id,
        "outcome": outcome,
    }


def demo_pay(db: Session, *, reference: str, channel: str = "demo_card",
             failed: bool = False) -> dict:
    """Drive the demo provider's signed webhook through the real webhook handler."""
    payment = db.execute(select(Payment).where(Payment.reference == reference)).scalar_one_or_none()
    if payment is None:
        raise NotFoundError(f"Payment reference '{reference}' not found")
    if payment.provider != "demo":
        raise ValidationFailed(
            f"Payment {reference} belongs to provider '{payment.provider}'; the demo settle endpoint is demo-only",
            code="not_demo_payment",
        )
    event = gateway.demo_event(
        payment.reference,
        amount=float(payment.amount or 0),
        status="failed" if failed else "success",
        channel=channel,
        payment_id=payment.id,
    )
    import json

    body = json.dumps(event, separators=(",", ":"), sort_keys=True).encode()
    headers = {"x-demo-signature": gateway.demo_signature(body), "content-type": "application/json"}
    result = handle_webhook(db, "demo", body, headers)
    result["simulated"] = True
    result["provider_mode"] = "sandbox_demo"
    result["note"] = "Sandbox settlement: the demo event was signed and processed by the shared webhook handler."
    return result


# --------------------------------------------------------------------------- #
# Refunds & listing
# --------------------------------------------------------------------------- #
def refund_payment(db: Session, *, payment: Payment, actor: User, reason: str,
                   amount: float | None = None, ip_address: str | None = None,
                   request_id: str | None = None) -> dict:
    if payment.status != PAYMENT_PAID:
        raise ConflictError(
            f"Payment {payment.reference} is {payment.status}; only paid payments can be refunded",
            code="payment_not_refundable",
        )
    refund_amount = round(float(amount if amount is not None else payment.amount), 2)
    if refund_amount > float(payment.amount or 0) + 0.01:
        raise ValidationFailed("Refund amount exceeds the captured amount")

    before = snapshot(payment)
    payment.status = PAYMENT_REFUNDED
    payment.raw = {**(payment.raw or {}), "refund": {"amount": refund_amount, "reason": reason,
                                                     "at": utcnow().isoformat()}}

    order = db.get(Order, payment.order_id)
    order.payment_status = "refunded"
    order_transitioned = False
    if ORDER_REFUNDED in ORDER_TRANSITIONS.get(order.status, []):
        order_service.transition(db, order, ORDER_REFUNDED, actor=actor, note=f"refund: {reason}")
        order_transitioned = True
        order_service.release_stock(db, order, reason=f"refund: {reason}")
    from app.services import escrow as escrow_service

    escrow_service.refund_for_order(db, order, actor=actor, reason=reason)
    audit_record(db, action="payment.refunded", entity_type="payment", entity_id=payment.id, actor=actor,
                 before=before, after={**snapshot(payment), "refund_amount": refund_amount, "reason": reason},
                 ip_address=ip_address, request_id=request_id)
    for user_id in {order.buyer_id, order.farmer_id}:
        notify(
            db,
            user=user_id,
            title="Refund processed",
            body=f"Refund of NGN {refund_amount:,.2f} recorded for order {order.order_number}.",
            category="orders",
            channels=("in_app",),
            template="payment.refunded",
            payload={"order_id": order.id, "payment_id": payment.id, "amount": refund_amount},
            dedupe_key=f"payment:{payment.id}:refunded:{user_id}",
        )
    db.commit()
    db.refresh(payment)
    return {
        "payment": payment_view(payment),
        "refund": {"amount": refund_amount, "reason": reason, "currency": payment.currency,
                   "recorded_at": utcnow().isoformat()},
        "order": {"id": order.id, "status": order.status, "payment_status": order.payment_status,
                  "transitioned": order_transitioned},
        "provider_dispatch": {
            "provider": payment.provider,
            "mode": "recorded_only" if payment.provider == "demo" else "api_call_required",
            "note": "Demo refunds are recorded locally; live providers require the dashboard/API refund call.",
        },
    }


def payments_query(db: Session, user: User, *, order_id: str | None = None):
    stmt = select(Payment).join(Order, Order.id == Payment.order_id)
    if not order_service.sees_all_orders(user):
        stmt = stmt.where(*order_service.order_conditions(db, user))
    if order_id:
        stmt = stmt.where(Payment.order_id == order_id)
    return stmt.order_by(Payment.created_at.desc())


def payments_for_order(db: Session, order: Order, user: User) -> list[dict]:
    if not (order_service.can_view_order(order, user) or order_service.sees_all_orders(user)):
        raise PermissionDenied("You cannot view payments for this order", code="not_order_party")
    rows = db.execute(select(Payment).where(Payment.order_id == order.id).order_by(Payment.created_at.asc())).scalars().all()
    return [payment_view(row) for row in rows]
