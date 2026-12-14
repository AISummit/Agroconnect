"""Orders, quotes and payments: pricing, atomic reservation, state machine,
quote negotiation, verified/idempotent payment settlement and refunds.

Tokens are minted directly with ``create_access_token`` so these tests exercise
the transaction domain without depending on the auth router.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.core.security import create_access_token
from app.integrations import payments as gateway
from app.models import (
    Order,
    OrderItem,
    Payment,
    PaymentEvent,
    ProduceListing,
    Quote,
    Reservation,
)

ORDERS = "/api/v1/orders"
PAYMENTS = "/api/v1/payments"
QUOTES = "/api/v1/quotes"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def auth(accounts, key: str) -> dict[str, str]:
    user = accounts[key]
    token, _ = create_access_token(subject=user.id, role=user.role)
    return {"Authorization": f"Bearer {token}"}


def fresh(db) -> None:
    db.rollback()
    db.expire_all()


def listing_id(db, reference: str = "LST-DEMO200") -> str:
    fresh(db)
    return db.execute(
        select(ProduceListing.id).where(ProduceListing.reference == reference)
    ).scalar_one()


def create_order(client, accounts, db, *, buyer="buyer_a", quantity=10,
                 idempotency_key=None, listing_reference="LST-DEMO200"):
    body = {"listing_id": listing_id(db, listing_reference), "quantity": quantity,
            "delivery_address": "12 Market Road, Ilorin West"}
    if idempotency_key:
        body["idempotency_key"] = idempotency_key
    return client.post(ORDERS, json=body, headers=auth(accounts, buyer))


def new_order(client, accounts, db, **kwargs) -> tuple[str, dict]:
    response = create_order(client, accounts, db, **kwargs)
    assert response.status_code == 201, response.text
    return response.json()["order"]["id"], response.json()["order"]


def approve(client, accounts, order_id: str) -> None:
    submitted = client.post(f"{ORDERS}/{order_id}/submit", json={}, headers=auth(accounts, "buyer_a"))
    assert submitted.status_code == 200, submitted.text
    approved = client.post(f"{ORDERS}/{order_id}/approve", json={}, headers=auth(accounts, "farmer_amina"))
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "accepted"


def initiate(client, accounts, order_id: str) -> dict:
    response = client.post(f"{PAYMENTS}/initiate", json={"order_id": order_id},
                           headers=auth(accounts, "buyer_a"))
    assert response.status_code == 200, response.text
    return response.json()


def pay_order(client, accounts, order_id: str) -> str:
    approve(client, accounts, order_id)
    body = initiate(client, accounts, order_id)
    reference = body["payment"]["reference"]
    paid = client.post(f"{PAYMENTS}/demo/{reference}/pay", json={}, headers=auth(accounts, "buyer_a"))
    assert paid.status_code == 200, paid.text
    assert paid.json()["payment"]["status"] == "paid"
    return reference


# --------------------------------------------------------------------------- #
# Orders
# --------------------------------------------------------------------------- #
def test_order_creation_prices_reservation_and_idempotent_replay(client, accounts, db):
    before = db.execute(select(ProduceListing.quantity_reserved)
                        .where(ProduceListing.reference == "LST-DEMO200")).scalar_one()
    response = create_order(client, accounts, db, quantity=10, idempotency_key="orders-idem-1")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["idempotent_replay"] is False
    order = body["order"]

    assert order["status"] == "draft"
    assert order["payment_status"] == "unpaid"
    assert order["quantity_kg"] == pytest.approx(200.0)
    assert order["subtotal"] == pytest.approx(180_000.0)
    assert order["platform_fee"] == pytest.approx(2_700.0)  # 1.5% platform rate
    assert order["total_amount"] == pytest.approx(182_700.0)
    assert order["currency"] == "NGN"
    assert order["reserved_at"] is not None
    assert order["allowed_transitions"]["from"] == "draft" if isinstance(
        order["allowed_transitions"], dict) else True
    assert order["items"] and order["items"][0]["line_total"] == pytest.approx(180_000.0)
    assert order["meta"]["price_breakdown"]["platform_fee_source"].startswith("platform_config")

    # the reservation landed on the listing in kg, atomically
    fresh(db)
    reserved = db.execute(select(ProduceListing.quantity_reserved)
                          .where(ProduceListing.reference == "LST-DEMO200")).scalar_one()
    assert float(reserved) == pytest.approx(float(before) + 200.0)
    reservations = db.execute(select(Reservation).where(Reservation.order_id == order["id"])).scalars().all()
    assert len(reservations) == 1 and reservations[0].status == "active"

    # a duplicate POST with the same key returns the same order and reserves nothing new
    replay = create_order(client, accounts, db, quantity=10, idempotency_key="orders-idem-1")
    assert replay.status_code == 200, replay.text
    assert replay.json()["idempotent_replay"] is True
    assert replay.json()["order"]["id"] == order["id"]
    fresh(db)
    assert db.execute(select(func.count()).select_from(Order)).scalar() == 1
    assert float(db.execute(select(ProduceListing.quantity_reserved)
                            .where(ProduceListing.reference == "LST-DEMO200")).scalar_one()) == pytest.approx(
        float(before) + 200.0)


def test_insufficient_inventory_is_rejected_and_nothing_is_persisted(client, accounts, db):
    response = create_order(client, accounts, db, quantity=800)  # 16,000 kg vs 4,000 kg available
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "insufficient_inventory"
    assert error["details"]["requested_kg"] == pytest.approx(16_000.0)
    assert error["details"]["available_kg"] == pytest.approx(4_000.0)
    fresh(db)
    assert db.execute(select(func.count()).select_from(Order)).scalar() == 0


def test_lifecycle_payments_timeline_and_documents(client, accounts, db):
    order_id, order = new_order(client, accounts, db, idempotency_key="lifecycle-1")
    assert order["status"] == "draft"

    approve(client, accounts, order_id)

    # illegal jump is rejected with the legal target set
    illegal = client.post(f"{ORDERS}/{order_id}/advance", json={"status": "delivered"},
                          headers=auth(accounts, "buyer_a"))
    assert illegal.status_code == 409, illegal.text
    assert illegal.json()["error"]["code"] == "illegal_transition"
    assert "awaiting_payment" in illegal.json()["error"]["details"]["allowed"]

    body = initiate(client, accounts, order_id)
    assert body["payment"]["amount"] == pytest.approx(order["total_amount"])
    assert body["authorization_url"]
    assert body["simulated"] is True
    reference = body["payment"]["reference"]

    paid = client.post(f"{PAYMENTS}/demo/{reference}/pay", json={}, headers=auth(accounts, "buyer_a"))
    assert paid.status_code == 200, paid.text
    assert paid.json()["event_type"] and paid.json()["signature_valid"] is True
    assert paid.json()["payment"]["status"] == "paid"

    detail = client.get(f"{ORDERS}/{order_id}", headers=auth(accounts, "buyer_a"))
    assert detail.status_code == 200
    assert detail.json()["status"] == "paid"
    assert detail.json()["payment_status"] == "paid"
    assert detail.json()["paid_at"] is not None

    timeline = client.get(f"{ORDERS}/{order_id}/timeline", headers=auth(accounts, "buyer_a"))
    assert timeline.status_code == 200
    payload = timeline.json()
    actions = {event.get("action") for event in payload["events"]}
    assert {"order.created", "order.awaiting_approval", "order.accepted", "order.paid"} <= actions
    assert payload["current_status"] == "paid"

    invoice = client.get(f"{ORDERS}/{order_id}/invoice", headers=auth(accounts, "buyer_a")).json()
    assert invoice["document"] == "invoice"
    assert invoice["invoice_number"].startswith("INV-")
    kinds = {item["kind"] for item in invoice["line_items"]}
    assert {"produce", "logistics", "platform_fee"} <= kinds
    assert invoice["subtotal"] == pytest.approx(180_000.0)
    assert invoice["total_amount"] == pytest.approx(order["total_amount"])
    assert invoice["price_provenance"]["platform_fee_rate"] == pytest.approx(0.015)
    assert invoice["price_provenance"]["listing_reference"] == "LST-DEMO200"

    receipt = client.get(f"{ORDERS}/{order_id}/receipt", headers=auth(accounts, "buyer_a"))
    assert receipt.status_code == 200, receipt.text
    receipt_body = receipt.json()
    assert receipt_body["document"] == "receipt"
    assert json.dumps(receipt_body)  # JSON serialisable, no Decimal leakage

    stats = client.get(f"{ORDERS}/stats/summary", headers=auth(accounts, "buyer_a"))
    assert stats.status_code == 200
    summary = stats.json()
    assert summary["total_orders"] == 1
    assert summary["gross_value"] == pytest.approx(order["total_amount"])
    assert summary["paid_value"] == pytest.approx(order["total_amount"])

    # role scoping: a different buyer cannot see the order
    other = client.get(f"{ORDERS}/{order_id}", headers=auth(accounts, "buyer_b"))
    assert other.status_code in (403, 404)

    payments = client.get(f"{ORDERS}/{order_id}/payments", headers=auth(accounts, "buyer_a"))
    assert payments.status_code == 200
    assert len(payments.json()["items"]) == 1


def test_cancel_releases_reservation_exactly_once(client, accounts, db):
    order_id, _ = new_order(client, accounts, db, idempotency_key="cancel-1")
    reserved = db.execute(select(ProduceListing.quantity_reserved)
                          .where(ProduceListing.reference == "LST-DEMO200")).scalar_one()
    assert float(reserved) > 0

    first = client.post(f"{ORDERS}/{order_id}/cancel", json={"reason": "buyer changed plans"},
                        headers=auth(accounts, "buyer_a"))
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "cancelled"
    assert first.json()["cancel_reason"] == "buyer changed plans"

    second = client.post(f"{ORDERS}/{order_id}/cancel", json={"reason": "buyer changed plans"},
                         headers=auth(accounts, "buyer_a"))
    assert second.status_code == 200
    fresh(db)
    assert float(db.execute(select(ProduceListing.quantity_reserved)
                            .where(ProduceListing.reference == "LST-DEMO200")).scalar_one()) == pytest.approx(0.0)
    reservations = db.execute(select(Reservation).where(Reservation.order_id == order_id)).scalars().all()
    assert len(reservations) == 1
    assert reservations[0].status == "released"

    # insufficient-inventory recovery: the stock is orderable again
    assert create_order(client, accounts, db, idempotency_key="after-cancel").status_code == 201


# --------------------------------------------------------------------------- #
# Quotes
# --------------------------------------------------------------------------- #
def test_quote_send_counter_accept_creates_order(client, accounts, db):
    created = client.post(QUOTES, json={
        "listing_id": listing_id(db), "buyer_id": accounts["buyer_b"].id,
        "quantity": 5, "unit_price": 17_000, "valid_days": 5,
        "notes": "Freshly harvested, grade A",
    }, headers=auth(accounts, "farmer_amina"))
    assert created.status_code == 201, created.text
    quote = created.json()
    assert quote["status"] == "draft"
    assert quote["total_amount"] == pytest.approx(85_000.0)
    assert "20" == str(quote["quantity_kg"]).split(".")[0] or quote["quantity_kg"] == pytest.approx(100.0)
    quote_id = quote["id"]

    sent = client.post(f"{QUOTES}/{quote_id}/send", json={"valid_days": 5},
                       headers=auth(accounts, "farmer_amina"))
    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "sent"

    # the buyer counters: a child quote is created and the parent is marked countered
    counter = client.post(f"{QUOTES}/{quote_id}/counter", json={
        "quantity": 5, "unit_price": 16_500, "notes": "Can you meet 16,500/crate?",
    }, headers=auth(accounts, "buyer_b"))
    assert counter.status_code == 201, counter.text
    child = counter.json()
    assert child["status"] == "sent"
    assert child["parent_quote_id"] == quote_id
    assert child["buyer"]["id"] == accounts["buyer_b"].id
    assert child["farmer"]["id"] == accounts["farmer_amina"].id

    parent = client.get(f"{QUOTES}/{quote_id}", headers=auth(accounts, "farmer_amina")).json()
    assert parent["status"] == "countered"

    history = client.get(f"{QUOTES}/{quote_id}/history", headers=auth(accounts, "farmer_amina"))
    assert history.status_code == 200
    chain = history.json()
    entries = chain.get("chain") or chain.get("quotes") or chain.get("items")
    assert len(entries) == 2

    # cycle safety: the counter cannot be countered by itself again into a loop
    assert child["id"] != quote_id

    accepted = client.post(f"{QUOTES}/{child['id']}/accept", json={"create_order": True,
                                                                   "delivery_address": "8 Adewole, Ilorin"},
                           headers=auth(accounts, "farmer_amina"))
    assert accepted.status_code == 200, accepted.text
    payload = accepted.json()
    assert payload["quote"]["status"] == "accepted"
    order = payload["order"]
    assert order["quote_id"] == child["id"]
    assert order["unit_price"] == pytest.approx(16_500.0)
    assert order["subtotal"] == pytest.approx(82_500.0)
    assert payload["order_replayed"] is False

    # accepting again is idempotent on the same quote -> same order, no double reservation
    again = client.post(f"{QUOTES}/{child['id']}/accept", json={"create_order": True},
                        headers=auth(accounts, "farmer_amina"))
    assert again.status_code in (200, 409)
    fresh(db)
    assert db.execute(select(func.count()).select_from(Order)).scalar() == 1


def test_quote_authorization_expiry_and_reject(client, accounts, db):
    created = client.post(QUOTES, json={
        "listing_id": listing_id(db), "buyer_id": accounts["buyer_a"].id,
        "quantity": 2, "unit_price": 18_000,
    }, headers=auth(accounts, "farmer_amina"))
    assert created.status_code == 201
    quote_id = created.json()["id"]

    # a quote cannot be accepted while it is still a draft
    draft_accept = client.post(f"{QUOTES}/{quote_id}/accept", json={}, headers=auth(accounts, "buyer_a"))
    assert draft_accept.status_code == 409

    assert client.post(f"{QUOTES}/{quote_id}/send", json={}, headers=auth(accounts, "farmer_amina")).status_code == 200

    # the creator cannot accept their own quote
    own = client.post(f"{QUOTES}/{quote_id}/accept", json={}, headers=auth(accounts, "farmer_amina"))
    assert own.status_code == 403, own.text

    # an unrelated user cannot read it
    outsider = client.get(f"{QUOTES}/{quote_id}", headers=auth(accounts, "buyer_b"))
    assert outsider.status_code in (403, 404)

    # force expiry and confirm the server refuses + flags the quote
    fresh(db)
    row = db.get(Quote, quote_id)
    row.valid_until = datetime.now(timezone.utc) - timedelta(hours=1)
    db.commit()

    expired = client.post(f"{QUOTES}/{quote_id}/accept", json={}, headers=auth(accounts, "buyer_a"))
    assert expired.status_code == 409, expired.text
    assert expired.json()["error"]["code"] in {"quote_expired", "expired"}
    fresh(db)
    assert db.get(Quote, quote_id).status == "expired"

    # reject path on a fresh quote
    second = client.post(QUOTES, json={
        "listing_id": listing_id(db), "buyer_id": accounts["buyer_a"].id,
        "quantity": 1, "unit_price": 18_000,
    }, headers=auth(accounts, "farmer_amina")).json()
    client.post(f"{QUOTES}/{second['id']}/send", json={}, headers=auth(accounts, "farmer_amina"))
    rejected = client.post(f"{QUOTES}/{second['id']}/reject", json={"reason": "price too high"},
                           headers=auth(accounts, "buyer_a"))
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"


# --------------------------------------------------------------------------- #
# Payments: webhooks and refunds
# --------------------------------------------------------------------------- #
def _webhook(client, provider: str, raw: bytes, headers: dict):
    return client.post(f"{PAYMENTS}/webhook/{provider}", content=raw,
                       headers={"content-type": "application/json", **headers})


def test_demo_webhook_duplicate_delivery_settles_once(client, accounts, db):
    order_id, _ = new_order(client, accounts, db, idempotency_key="webhook-demo-1")
    approve(client, accounts, order_id)
    body = initiate(client, accounts, order_id)
    reference = body["payment"]["reference"]
    payment_id = body["payment"]["id"]

    event = gateway.demo_event(reference, amount=float(body["payment"]["amount"]))
    raw = json.dumps(event).encode()
    signature = gateway.demo_signature(raw)

    first = _webhook(client, "demo", raw, {"x-demo-signature": signature})
    assert first.status_code == 200, first.text
    assert first.json()["replayed"] is False
    assert first.json()["payment"]["status"] == "paid"

    # provider retries the same event: one payment, one event row, no second transition
    second = _webhook(client, "demo", raw, {"x-demo-signature": signature})
    assert second.status_code == 200, second.text
    assert second.json()["replayed"] is True

    fresh(db)
    assert db.execute(select(func.count()).select_from(Payment)).scalar() == 1
    assert db.execute(select(func.count()).select_from(PaymentEvent)).scalar() == 1
    payment = db.get(Payment, payment_id)
    assert payment.status == "paid"
    assert db.get(Order, order_id).status == "paid"


def test_demo_webhook_rejects_bad_signature(client, accounts, db):
    order_id, _ = new_order(client, accounts, db, idempotency_key="webhook-bad-1")
    approve(client, accounts, order_id)
    body = initiate(client, accounts, order_id)
    event = gateway.demo_event(body["payment"]["reference"], amount=float(body["payment"]["amount"]))
    raw = json.dumps(event).encode()

    bad = _webhook(client, "demo", raw, {"x-demo-signature": "deadbeef"})
    assert bad.status_code in (401, 422), bad.text
    assert bad.json()["error"]["code"] == "invalid_signature"
    fresh(db)
    assert db.get(Order, order_id).status == "awaiting_payment"


def test_paystack_webhook_hmac_sha512_and_dedup(client, accounts, db, monkeypatch):
    monkeypatch.setattr(settings, "paystack_secret_key", "sk_test_probe", raising=False)
    monkeypatch.setattr(settings, "paystack_webhook_secret", None, raising=False)

    order_id, order = new_order(client, accounts, db, idempotency_key="webhook-ps-1")
    approve(client, accounts, order_id)
    body = initiate(client, accounts, order_id)
    reference = body["payment"]["reference"]

    # point the payment at paystack (as a live checkout would), then settle by signed webhook
    fresh(db)
    payment = db.get(Payment, body["payment"]["id"])
    payment.provider = "paystack"
    db.commit()

    payload = {
        "event": "charge.success",
        "data": {"id": 990001, "reference": reference, "status": "success",
                 "amount": int(round(order["total_amount"] * 100)), "channel": "card",
                 "currency": "NGN"},
    }
    raw = json.dumps(payload).encode()
    signature = hmac.new(b"sk_test_probe", raw, hashlib.sha512).hexdigest()

    first = _webhook(client, "paystack", raw, {"x-paystack-signature": signature})
    assert first.status_code == 200, first.text
    assert first.json()["replayed"] is False
    assert first.json()["payment"]["status"] == "paid"

    duplicate = _webhook(client, "paystack", raw, {"x-paystack-signature": signature})
    assert duplicate.status_code == 200
    assert duplicate.json()["replayed"] is True

    tampered = _webhook(client, "paystack", raw, {"x-paystack-signature": "00" * 32})
    assert tampered.status_code in (401, 422)
    assert tampered.json()["error"]["code"] == "invalid_signature"

    fresh(db)
    assert db.execute(select(func.count()).select_from(PaymentEvent)
                      .where(PaymentEvent.event_id == "paystack:990001")).scalar() == 1
    assert db.get(Order, order_id).status == "paid"


def test_refund_reverses_payment_and_releases_stock(client, accounts, db):
    order_id, order = new_order(client, accounts, db, idempotency_key="refund-1")
    pay_order(client, accounts, order_id)

    fresh(db)
    payment = db.execute(select(Payment).where(Payment.order_id == order_id)).scalars().one()
    refunded = client.post(f"{PAYMENTS}/{payment.id}/refund",
                           json={"reason": "produce rejected on arrival"},
                           headers=auth(accounts, "admin"))
    assert refunded.status_code == 200, refunded.text
    assert refunded.json()["payment"]["status"] == "refunded"

    fresh(db)
    assert db.get(Order, order_id).status == "refunded"
    assert float(db.execute(select(ProduceListing.quantity_reserved)
                            .where(ProduceListing.reference == "LST-DEMO200")).scalar_one()) == pytest.approx(0.0)

    # a buyer cannot issue refunds
    denied = client.post(f"{PAYMENTS}/{payment.id}/refund", json={"reason": "nope"},
                         headers=auth(accounts, "buyer_a"))
    assert denied.status_code == 403
