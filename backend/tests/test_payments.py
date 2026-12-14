"""Payments domain tests: initiation, verified webhooks, idempotency, refunds.

The orders router is owned by another module worker, so these tests create the
Order rows directly through the shared models (allowed by the build contract).
"""
from __future__ import annotations

import hashlib
import hmac
import json
from uuid import uuid4

from sqlalchemy import func, select

from app.core.config import settings
from app.integrations import payments as gateway
from app.models import AuditLog, Order, Payment, PaymentEvent
from app.services import payments as payment_service

API = "/api/v1"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def make_order(db, accounts, *, status: str = "accepted", total: float = 96_000.0,
               buyer: str = "buyer_a", farmer: str = "farmer_amina",
               payment_status: str = "unpaid") -> Order:
    order = Order(
        order_number=f"ORD-T{uuid4().hex[:8].upper()}",
        buyer_id=accounts[buyer].id,
        farmer_id=accounts[farmer].id,
        crop_name="tomato",
        quantity=200.0,
        unit="crate",
        quantity_kg=10_000.0,
        unit_price=round(total / 200.0, 2),
        subtotal=total,
        logistics_fee=0.0,
        platform_fee=round(total * 0.015, 2),
        total_amount=total,
        currency="NGN",
        status=status,
        payment_status=payment_status,
        meta={},
    )
    db.add(order)
    db.commit()
    db.refresh(order)
    return order


def initiate(client, auth, order_id: str, account: str = "buyer_a", **extra):
    return client.post(f"{API}/payments/initiate", json={"order_id": order_id, **extra},
                       headers=auth(account))


def sign_demo(body: bytes, secret: str | None = None) -> str:
    return hmac.new((secret or settings.jwt_secret).encode(), body, hashlib.sha256).hexdigest()


def demo_payload(reference: str, amount: float, status: str = "success") -> bytes:
    event = gateway.demo_event(reference, amount=amount, status=status)
    return json.dumps(event, separators=(",", ":"), sort_keys=True).encode()


def post_demo_webhook(client, body: bytes, signature: str):
    return client.post(f"{API}/payments/webhook/demo", content=body,
                       headers={"x-demo-signature": signature, "content-type": "application/json"})


def pay_demo(client, auth, reference: str, account: str = "buyer_a"):
    return client.post(f"{API}/payments/demo/{reference}/pay", json={}, headers=auth(account))


# --------------------------------------------------------------------------- #
# Initiation
# --------------------------------------------------------------------------- #
def test_initiate_uses_stored_order_amount_and_labelled_demo_url(client, db, accounts, auth):
    order = make_order(db, accounts, total=96_000.0)

    # A hostile client tries to pay 1 NGN; the body amount must be ignored.
    response = initiate(client, auth, order.id, amount=1)
    assert response.status_code == 200, response.text
    body = response.json()

    payment = body["payment"]
    assert payment["amount"] == 96_000.0
    assert payment["provider"] == "demo"
    assert payment["reference"].startswith("PAY-")
    assert payment["status"] == "initiated"
    assert body["provider"] == "demo" and body["is_demo"] is True
    assert body["authorization_url"].endswith(f"/payments/demo/{payment['reference']}")
    assert body["amount_source"]["field"] == "orders.total_amount"
    assert body["amount_source"]["amount"] == 96_000.0
    assert body["simulated"] is True and "Sandbox" in body["note"]

    db.expire_all()
    row = db.execute(select(Payment).where(Payment.reference == payment["reference"])).scalar_one()
    assert row.amount == 96_000.0
    assert row.provider == "demo"
    assert row.raw["simulated"] is True

    order = db.execute(select(Order).where(Order.id == order.id)).scalar_one()
    assert order.status == "awaiting_payment"  # ORDER_TRANSITIONS: accepted -> awaiting_payment
    assert order.payment_status == "unpaid"

    audit = db.execute(select(AuditLog).where(AuditLog.action == "payment.initiated")).scalars().all()
    assert len(audit) == 1 and audit[0].entity_id == row.id


def test_initiate_rejects_unrelated_user(client, db, accounts, auth):
    order = make_order(db, accounts)

    response = initiate(client, auth, order.id, account="buyer_b")
    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "order_not_visible"

    assert db.execute(select(func.count()).select_from(Payment)).scalar() == 0


def test_initiate_rejects_non_payable_and_already_paid_orders(client, db, accounts, auth):
    draft = make_order(db, accounts, status="draft")
    draft_response = initiate(client, auth, draft.id)
    assert draft_response.status_code == 409, draft_response.text
    assert draft_response.json()["error"]["code"] == "order_not_payable"

    paid = make_order(db, accounts, status="paid", payment_status="paid")
    paid_response = initiate(client, auth, paid.id)
    assert paid_response.status_code == 409, paid_response.text
    assert paid_response.json()["error"]["code"] == "order_already_paid"


def test_initiate_requires_authentication(client, db, accounts):
    order = make_order(db, accounts)
    response = client.post(f"{API}/payments/initiate", json={"order_id": order.id})
    assert response.status_code == 401


def test_initiate_is_idempotent_for_open_checkout(client, db, accounts, auth):
    order = make_order(db, accounts)
    first = initiate(client, auth, order.id).json()
    second = initiate(client, auth, order.id).json()

    assert second["replayed"] is True
    assert second["payment"]["reference"] == first["payment"]["reference"]
    assert second["authorization_url"] == first["authorization_url"]
    assert db.execute(select(func.count()).select_from(Payment)).scalar() == 1


# --------------------------------------------------------------------------- #
# Verified webhooks
# --------------------------------------------------------------------------- #
def test_valid_demo_webhook_marks_order_paid(client, db, accounts, auth):
    order = make_order(db, accounts)
    reference = initiate(client, auth, order.id).json()["payment"]["reference"]

    body = demo_payload(reference, 96_000.0)
    response = post_demo_webhook(client, body, sign_demo(body))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["signature_valid"] is True and result["replayed"] is False
    assert result["payment"]["status"] == "paid"
    assert result["outcome"]["applied"] is True
    assert result["is_demo"] is True

    db.expire_all()
    payment = db.execute(select(Payment).where(Payment.reference == reference)).scalar_one()
    assert payment.status == "paid" and payment.paid_at is not None
    order = db.execute(select(Order).where(Order.id == order.id)).scalar_one()
    assert order.status == "paid" and order.payment_status == "paid" and order.paid_at is not None
    event = db.execute(select(PaymentEvent).where(PaymentEvent.order_id == order.id)).scalar_one()
    assert event.signature_valid is True and event.processed_at is not None


def test_duplicate_webhook_is_idempotent(client, db, accounts, auth):
    order = make_order(db, accounts)
    reference = initiate(client, auth, order.id).json()["payment"]["reference"]

    body = demo_payload(reference, 96_000.0)
    signature = sign_demo(body)
    first = post_demo_webhook(client, body, signature)
    assert first.status_code == 200, first.text
    db.expire_all()
    paid_at = db.execute(select(Payment).where(Payment.reference == reference)).scalar_one().paid_at

    second = post_demo_webhook(client, body, signature)
    assert second.status_code == 200, second.text
    replay = second.json()
    assert replay["replayed"] is True
    assert replay["payment"]["status"] == "paid"

    db.expire_all()
    assert db.execute(select(func.count()).select_from(PaymentEvent)).scalar() == 1
    assert db.execute(select(Payment).where(Payment.reference == reference)).scalar_one().paid_at == paid_at
    paid_audits = db.execute(
        select(func.count()).select_from(AuditLog).where(AuditLog.action == "payment.paid")
    ).scalar()
    assert paid_audits == 1
    order = db.execute(select(Order).where(Order.id == order.id)).scalar_one()
    assert order.status == "paid"


def test_webhook_invalid_signature_returns_401(client, db, accounts, auth):
    order = make_order(db, accounts)
    reference = initiate(client, auth, order.id).json()["payment"]["reference"]

    body = demo_payload(reference, 96_000.0)
    # Sign with the old documented constant: the demo key is derived from
    # settings.jwt_secret, so this must be rejected.
    response = post_demo_webhook(client, body, sign_demo(body, "agroconnect-demo-sandbox-webhook-secret"))
    assert response.status_code == 401, response.text
    assert response.json()["error"]["code"] == "invalid_signature"

    db.expire_all()
    assert db.execute(select(Payment).where(Payment.reference == reference)).scalar_one().status == "initiated"
    assert db.execute(select(func.count()).select_from(PaymentEvent)).scalar() == 0


def test_webhook_tampered_body_is_rejected(client, db, accounts, auth):
    order = make_order(db, accounts)
    reference = initiate(client, auth, order.id).json()["payment"]["reference"]

    body = demo_payload(reference, 96_000.0)
    signature = sign_demo(body)
    tampered = body.replace(b"success", b"succes5")
    response = post_demo_webhook(client, tampered, signature)
    assert response.status_code == 401, response.text


def test_paystack_webhook_uses_hmac_sha512_of_raw_body(client, db, accounts, auth, monkeypatch):
    monkeypatch.setattr(settings, "paystack_secret_key", "sk_test_paystack_webhook")
    monkeypatch.setattr(settings, "paystack_webhook_secret", None)

    order = make_order(db, accounts, status="awaiting_payment")
    reference = "PAY-PSTEST001"
    payment = Payment(order_id=order.id, provider="paystack", reference=reference,
                      amount=96_000.0, currency="NGN", status="initiated",
                      authorization_url="https://checkout.paystack.com/test", raw={})
    db.add(payment)
    db.commit()

    event = {"event": "charge.success", "data": {"id": 77123, "reference": reference, "status": "success",
                                                 "amount": 9_600_000, "currency": "NGN", "channel": "card"}}
    body = json.dumps(event, separators=(",", ":")).encode()
    signature = hmac.new(b"sk_test_paystack_webhook", body, hashlib.sha512).hexdigest()

    response = client.post(f"{API}/payments/webhook/paystack", content=body,
                           headers={"x-paystack-signature": signature, "content-type": "application/json"})
    assert response.status_code == 200, response.text
    assert response.json()["payment"]["status"] == "paid"

    db.expire_all()
    order = db.execute(select(Order).where(Order.id == order.id)).scalar_one()
    assert order.status == "paid"
    event_row = db.execute(select(PaymentEvent)).scalar_one()
    assert event_row.event_id == "paystack:77123"


def test_flutterwave_webhook_uses_verif_hash(client, db, accounts, monkeypatch):
    monkeypatch.setattr(settings, "flutterwave_webhook_hash", "flw-test-hash")

    order = make_order(db, accounts, status="awaiting_payment")
    reference = "PAY-FLWTEST001"
    db.add(Payment(order_id=order.id, provider="flutterwave", reference=reference, amount=96_000.0,
                   currency="NGN", status="initiated", raw={}))
    db.commit()

    event = {"event": "charge.completed",
             "data": {"id": 9182, "tx_ref": reference, "status": "successful",
                      "amount": 96_000.0, "currency": "NGN", "payment_type": "card"}}
    body = json.dumps(event, separators=(",", ":")).encode()

    rejected = client.post(f"{API}/payments/webhook/flutterwave", content=body,
                           headers={"verif-hash": "wrong", "content-type": "application/json"})
    assert rejected.status_code == 401, rejected.text

    accepted = client.post(f"{API}/payments/webhook/flutterwave", content=body,
                           headers={"verif-hash": "flw-test-hash", "content-type": "application/json"})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["payment"]["status"] == "paid"


# --------------------------------------------------------------------------- #
# Server-side verification + demo settlement
# --------------------------------------------------------------------------- #
def test_verify_endpoint_reports_pending_then_paid(client, db, accounts, auth):
    order = make_order(db, accounts)
    reference = initiate(client, auth, order.id).json()["payment"]["reference"]

    pending = client.post(f"{API}/payments/verify", json={"reference": reference}, headers=auth("buyer_a"))
    assert pending.status_code == 200, pending.text
    assert pending.json()["verification"]["provider_status"] == "pending"
    assert pending.json()["outcome"]["applied"] is False

    assert pay_demo(client, auth, reference).status_code == 200

    confirmed = client.post(f"{API}/payments/verify", json={"reference": reference}, headers=auth("buyer_a"))
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["payment"]["status"] == "paid"
    assert confirmed.json()["verification"]["provider_status"] == "paid"


def test_verify_endpoint_settles_order_when_provider_confirms(client, db, accounts, auth, monkeypatch):
    order = make_order(db, accounts)
    reference = initiate(client, auth, order.id).json()["payment"]["reference"]

    class _ConfirmingProvider:
        name = "demo"
        is_demo = True

        def verify(self, ref, *, payment=None):
            return {"status": "paid", "amount": float(payment.amount), "provider_reference": f"demo-{ref}",
                    "channel": "demo_card", "simulated": True, "raw": {"stub": "provider verification"}}

    monkeypatch.setattr(payment_service.gateway, "get_provider", lambda name=None, db=None: _ConfirmingProvider())

    response = client.post(f"{API}/payments/verify", json={"reference": reference}, headers=auth("buyer_a"))
    assert response.status_code == 200, response.text
    assert response.json()["outcome"]["applied"] is True

    db.expire_all()
    order = db.execute(select(Order).where(Order.id == order.id)).scalar_one()
    assert order.status == "paid" and order.payment_status == "paid"


def test_demo_pay_settles_through_signed_webhook_and_replays(client, db, accounts, auth):
    order = make_order(db, accounts)
    reference = initiate(client, auth, order.id).json()["payment"]["reference"]

    first = pay_demo(client, auth, reference)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["simulated"] is True and body["is_demo"] is True
    assert body["payment"]["status"] == "paid"
    assert "Sandbox settlement" in body["note"]

    second = pay_demo(client, auth, reference)
    assert second.status_code == 200, second.text
    assert second.json()["replayed"] is True

    db.expire_all()
    assert db.execute(select(func.count()).select_from(PaymentEvent)).scalar() == 1
    assert db.execute(select(Order).where(Order.id == order.id)).scalar_one().status == "paid"


def test_demo_pay_failure_path_does_not_mark_order_paid(client, db, accounts, auth):
    order = make_order(db, accounts)
    reference = initiate(client, auth, order.id).json()["payment"]["reference"]

    response = client.post(f"{API}/payments/demo/{reference}/pay", json={"failed": True}, headers=auth("buyer_a"))
    assert response.status_code == 200, response.text
    assert response.json()["payment"]["status"] == "failed"

    db.expire_all()
    order = db.execute(select(Order).where(Order.id == order.id)).scalar_one()
    assert order.status == "awaiting_payment" and order.payment_status == "unpaid"


# --------------------------------------------------------------------------- #
# Refunds, listing and detail
# --------------------------------------------------------------------------- #
def test_refund_is_staff_only_and_labels_demo_provider(client, db, accounts, auth):
    order = make_order(db, accounts)
    reference = initiate(client, auth, order.id).json()["payment"]["reference"]
    pay_demo(client, auth, reference)

    forbidden = client.post(f"{API}/payments/{reference}/refund", json={"reason": "buyer wants money back"},
                           headers=auth("buyer_a"))
    assert forbidden.status_code == 403, forbidden.text
    assert forbidden.json()["error"]["code"] == "missing_permission"

    refund = client.post(f"{API}/payments/{reference}/refund",
                         json={"reason": "produce rejected at delivery", "amount": 60_000.0},
                         headers=auth("admin"))
    assert refund.status_code == 200, refund.text
    body = refund.json()
    assert body["refund"]["amount"] == 60_000.0
    assert body["payment"]["status"] == "refunded"
    assert body["provider_dispatch"]["mode"] == "recorded_only"  # demo: no fabricated provider refund
    assert body["is_demo"] is True
    assert body["order"]["status"] == "refunded"

    db.expire_all()
    row = db.execute(select(Payment).where(Payment.reference == reference)).scalar_one()
    assert row.status == "refunded" and row.raw["refund"]["amount"] == 60_000.0
    audits = db.execute(select(AuditLog).where(AuditLog.action == "payment.refunded")).scalars().all()
    assert len(audits) == 1


def test_refund_requires_paid_payment(client, db, accounts, auth):
    order = make_order(db, accounts)
    reference = initiate(client, auth, order.id).json()["payment"]["reference"]

    response = client.post(f"{API}/payments/{reference}/refund", json={"reason": "not paid yet"},
                           headers=auth("admin"))
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "payment_not_refundable"


def test_payment_list_and_detail_are_role_scoped(client, db, accounts, auth):
    order = make_order(db, accounts)
    created = initiate(client, auth, order.id).json()["payment"]
    pay_demo(client, auth, created["reference"])

    mine = client.get(f"{API}/payments", params={"order_id": order.id}, headers=auth("buyer_a"))
    assert mine.status_code == 200, mine.text
    assert mine.json()["meta"]["total"] == 1
    assert mine.json()["items"][0]["reference"] == created["reference"]

    other = client.get(f"{API}/payments", params={"order_id": order.id}, headers=auth("buyer_b"))
    assert other.status_code == 200
    assert other.json()["meta"]["total"] == 0

    detail = client.get(f"{API}/payments/{created['id']}", headers=auth("buyer_a"))
    assert detail.status_code == 200, detail.text
    assert detail.json()["events"][0]["signature_valid"] is True

    forbidden = client.get(f"{API}/payments/{created['id']}", headers=auth("buyer_b"))
    assert forbidden.status_code == 403

    providers = client.get(f"{API}/payments/providers", headers=auth("buyer_a"))
    assert providers.status_code == 200
    assert providers.json()["is_demo"] is True
    assert providers.json()["configured"]["demo"] is True
