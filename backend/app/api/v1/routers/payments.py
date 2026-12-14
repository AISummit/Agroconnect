"""Payments router: provider checkout, server-side verification, signed webhooks.

Server-side truth only
----------------------
* ``POST /payments/initiate`` computes the amount from the stored order (never
  from the request body) and refuses orders that are not in a payable state.
* ``POST /payments/verify`` asks the provider (server-to-server) about a
  reference; a client redirect alone never marks anything paid.
* ``POST /payments/webhook/{provider}`` verifies the provider signature over the
  exact raw body and dedupes on ``PaymentEvent.event_id``.
* ``POST /payments/demo/{reference}/pay`` replays a signed demo event through
  the *same* webhook handler (sandbox only, clearly labelled).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.constants import (
    ORDER_ACCEPTED,
    ORDER_AWAITING_PAYMENT,
    ORDER_PAID,
    ORDER_RESERVED,
    ORDER_TRANSITIONS,
)
from app.core.db import get_db
from app.core.deps import client_meta, get_current_user, require_permissions, user_permissions
from app.core.errors import (
    AuthenticationError,
    ConflictError,
    PermissionDenied,
    ValidationFailed,
)
from app.core.pagination import PageParams, apply_sort, page_meta, paginate_query
from app.integrations import payments as gateway
from app.models import Order, Payment, PaymentEvent, User
from app.schemas.payments import DemoPaymentRequest, PaymentInitiate, PaymentRefund, PaymentVerify
from app.services import orders as order_service
from app.services import payments as payment_service

router = APIRouter()

#: An order may only be checked out from these states. ``paid`` is handled
#: separately (idempotent "already paid" conflict) and every other state either
#: has no agreed price yet or is terminal.
PAYABLE_ORDER_STATUSES = (ORDER_ACCEPTED, ORDER_RESERVED, ORDER_AWAITING_PAYMENT)


def _labelled(payload: dict, provider_name: str | None = None) -> dict:
    """Attach an explicit live-vs-sandbox label to a payment response."""
    payment = payload.get("payment") or {}
    provider = payment.get("provider") or provider_name or gateway.provider_status()["active"]
    payload["provider"] = provider
    payload["is_demo"] = provider == "demo"
    payload["mode"] = "sandbox_demo" if payload["is_demo"] else "live"
    return payload


def _visible_payment(db: Session, payment_id: str, user: User) -> Payment:
    payment = payment_service.get_payment(db, payment_id)
    order = db.get(Order, payment.order_id)
    if order is None or not order_service.can_view_order(order, user, db):
        raise PermissionDenied("You cannot view this payment", code="payment_not_visible")
    return payment


def _payment_verifier(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> User:
    """Either the payer (``payment:initiate``) or an operator (``payment:verify``)."""
    held = user_permissions(db, user)
    if not held & {"payment:initiate", "payment:verify"}:
        raise PermissionDenied(
            "Missing permission(s): payment:initiate, payment:verify",
            code="missing_permission",
            details={"required_any": ["payment:initiate", "payment:verify"]},
        )
    return user


@router.post("/initiate", summary="Start a checkout for an order")
def initiate_payment(payload: PaymentInitiate, request: Request, db: Session = Depends(get_db),
                     user: User = Depends(require_permissions("payment:initiate"))) -> dict:
    order = order_service.get_order(db, payload.order_id)
    if not order_service.can_view_order(order, user, db):
        raise PermissionDenied("You cannot pay for this order", code="order_not_visible")

    # The amount is read from the order row by the service; the request body is
    # never allowed to carry a price.
    if order.payment_status == "paid" or order.status == ORDER_PAID:
        raise ConflictError(
            f"Order {order.order_number} is already paid",
            code="order_already_paid",
            details={"order_status": order.status, "payment_status": order.payment_status},
        )
    if order.status not in PAYABLE_ORDER_STATUSES:
        raise ConflictError(
            f"Order {order.order_number} is '{order.status}' and is not in a payable state",
            code="order_not_payable",
            details={
                "order_status": order.status,
                "payable_statuses": list(PAYABLE_ORDER_STATUSES),
                "allowed_transitions": ORDER_TRANSITIONS.get(order.status, []),
            },
        )

    meta = client_meta(request)
    result = payment_service.initiate_payment(
        db,
        actor=user,
        order=order,
        provider_name=payload.provider,
        callback_url=payload.callback_url,
        ip_address=meta.ip,
        request_id=meta.request_id,
    )
    result = _labelled(result)
    # A replayed initiation (same order, still-open payment) returns the stored
    # checkout URL instead of creating a second Payment row.
    result.setdefault("authorization_url", result["payment"].get("authorization_url"))
    result["amount_source"] = {
        "field": "orders.total_amount",
        "order_id": order.id,
        "amount": float(order.total_amount or 0),
        "currency": order.currency,
        "note": "Computed from the stored order; any client-supplied amount is ignored.",
    }
    if result["is_demo"]:
        result["sandbox"] = True
        result["note"] = (
            "Sandbox checkout from the demo provider: no live money moves. "
            f"POST /api/v1/payments/demo/{result['payment']['reference']}/pay settles it "
            "through a signed demo webhook."
        )
    return result


@router.post("/verify", summary="Server-side provider verification of a reference")
def verify_payment(payload: PaymentVerify, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(_payment_verifier)) -> dict:
    meta = client_meta(request)
    result = payment_service.verify_payment(
        db,
        reference=payload.reference,
        provider_name=payload.provider,
        actor=user,
        ip_address=meta.ip,
        request_id=meta.request_id,
    )
    return _labelled(result, result["verification"]["provider"])


@router.post("/webhook/{provider}", summary="Provider webhook (signature verified, idempotent)")
async def payment_webhook(provider: str, request: Request, db: Session = Depends(get_db)) -> dict:
    # The signature must cover the exact bytes the provider sent: read the raw
    # body *before* any JSON parsing and never trust a frontend callback.
    raw_body = await request.body()
    headers = {key.lower(): value for key, value in request.headers.items()}
    try:
        result = payment_service.handle_webhook(db, provider, raw_body, headers)
    except ValidationFailed as exc:
        if exc.code == "invalid_signature":
            raise AuthenticationError(
                f"{provider} webhook signature verification failed",
                code="invalid_signature",
                details={"provider": provider},
            ) from exc
        raise
    return _labelled(result, provider)


@router.get("", summary="List payments (role scoped, paged)")
def list_payments(
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("payment:initiate")),
    params: PageParams = Depends(),
    order_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    provider: str | None = Query(default=None),
) -> dict:
    stmt = payment_service.payments_query(db, user, order_id=order_id)
    if status:
        stmt = stmt.where(Payment.status == status)
    if provider:
        stmt = stmt.where(Payment.provider == provider)
    stmt = apply_sort(stmt, Payment, params,
                      {"created_at": Payment.created_at, "amount": Payment.amount}, default="created_at")
    rows, total = paginate_query(db, stmt, params)
    return {
        "items": [payment_service.payment_view(row) for row in rows],
        "meta": page_meta(total, params).model_dump(),
        "filters": {"order_id": order_id, "status": status, "provider": provider},
    }


@router.get("/providers", summary="Configured payment providers and their live/sandbox mode")
def payment_providers() -> dict:
    return gateway.provider_status()


@router.post("/demo/{reference}/pay", summary="Settle a demo checkout through the signed webhook path")
def demo_pay(reference: str, payload: DemoPaymentRequest, db: Session = Depends(get_db),
             user: User = Depends(require_permissions("payment:initiate"))) -> dict:
    payment = payment_service.get_payment(db, reference)
    order = db.get(Order, payment.order_id)
    if order is None or not order_service.can_view_order(order, user, db):
        raise PermissionDenied("You cannot settle this payment", code="payment_not_visible")
    result = payment_service.demo_pay(db, reference=payment.reference, channel=payload.channel,
                                      failed=payload.failed)
    result["is_demo"] = True
    result["mode"] = "sandbox_demo"
    return result


@router.get("/{payment_id}", summary="Payment detail")
def read_payment(payment_id: str, db: Session = Depends(get_db),
                 user: User = Depends(require_permissions("payment:initiate"))) -> dict:
    payment = _visible_payment(db, payment_id, user)
    events = db.execute(
        select(PaymentEvent).where(PaymentEvent.order_id == payment.order_id).order_by(PaymentEvent.created_at.desc())
    ).scalars().all()
    return {**payment_service.payment_view(payment),
            "events": [payment_service.event_view(event) for event in events]}


@router.post("/{payment_id}/refund", summary="Refund a paid payment (staff)")
def refund_payment(payment_id: str, payload: PaymentRefund, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require_permissions("payment:refund"))) -> dict:
    payment = payment_service.get_payment(db, payment_id)
    meta = client_meta(request)
    result = payment_service.refund_payment(db, payment=payment, actor=user, reason=payload.reason,
                                            amount=payload.amount, ip_address=meta.ip,
                                            request_id=meta.request_id)
    result["is_demo"] = result["payment"]["provider"] == "demo"
    return result
