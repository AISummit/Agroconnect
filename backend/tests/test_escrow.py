"""Escrow lifecycle: payment holds funds, delivery confirmation releases,
dispute freezes, refunds return to the buyer; goods are held from order creation."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models import Escrow, Order, Payment, ProduceListing, Vehicle

API = "/api/v1"
ORDERS = f"{API}/orders"
PAYMENTS = f"{API}/payments"
ESCROW = f"{API}/escrow"
DISPUTES = f"{API}/disputes"
DELIVERIES = f"{API}/deliveries"


def _fresh(db) -> None:
    db.rollback()
    db.expire_all()


def _listing_id(db) -> str:
    _fresh(db)
    return db.execute(select(ProduceListing.id).where(ProduceListing.reference == "LST-DEMO200")).scalar_one()


def _create_order(client, db, auth, quantity=10) -> dict:
    response = client.post(
        ORDERS,
        json={"listing_id": _listing_id(db), "quantity": quantity, "delivery_address": "12 Market Road, Ilorin West"},
        headers=auth("buyer_a"),
    )
    assert response.status_code == 201, response.text
    return response.json()["order"]


def _approve(client, auth, order_id: str) -> None:
    submitted = client.post(f"{ORDERS}/{order_id}/submit", json={}, headers=auth("buyer_a"))
    assert submitted.status_code == 200, submitted.text
    approved = client.post(f"{ORDERS}/{order_id}/approve", json={}, headers=auth("farmer_amina"))
    assert approved.status_code == 200, approved.text


def _pay(client, auth, order_id: str) -> tuple[str, str]:
    _approve(client, auth, order_id)
    initiated = client.post(f"{PAYMENTS}/initiate", json={"order_id": order_id}, headers=auth("buyer_a"))
    assert initiated.status_code == 200, initiated.text
    payment = initiated.json()["payment"]
    paid = client.post(f"{PAYMENTS}/demo/{payment['reference']}/pay", json={}, headers=auth("buyer_a"))
    assert paid.status_code == 200, paid.text
    return payment["id"], payment["reference"]


def _deliver(client, db, auth, order_id: str) -> str:
    _fresh(db)
    vehicle = db.execute(select(Vehicle).where(Vehicle.plate_number == "KWG-482-XA")).scalar_one()
    assigned = client.post(
        f"{API}/logistics/assign", headers=auth("admin"),
        json={"order_id": order_id, "vehicle_id": vehicle.id, "eta_hours": 8},
    )
    assert assigned.status_code == 200, assigned.text
    delivery_id = assigned.json()["delivery"]["id"]
    for status in ("en_route", "picked_up", "in_transit", "delivered"):
        moved = client.post(f"{DELIVERIES}/{delivery_id}/status", headers=auth("transporter"), json={"status": status})
        assert moved.status_code == 200, (status, moved.text)
    return delivery_id


def test_verified_payment_holds_funds_and_goods(client, db, accounts, auth):
    order = _create_order(client, db, auth, quantity=10)
    assert order["quantity_kg"] == pytest.approx(200.0)
    payment_id, _ = _pay(client, auth, order["id"])

    escrow = client.get(f"{ESCROW}/order/{order['id']}", headers=auth("buyer_a"))
    assert escrow.status_code == 200, escrow.text
    body = escrow.json()
    assert body["status"] == "held"
    assert body["amount"] == pytest.approx(182700.0)
    assert body["currency"] == "NGN"
    assert body["payment_id"] == payment_id
    assert body["held_at"] is not None
    assert body["goods"]["held"] is True
    assert body["goods"]["quantity_kg"] == pytest.approx(200.0)
    assert "held" in body["next_step"].lower()

    _fresh(db)
    row = db.execute(select(Escrow).where(Escrow.order_id == order["id"])).scalar_one()
    assert row.status == "held"
    assert row.reference.startswith("ESC-")

    # parties and staff can read; unrelated buyer cannot
    assert client.get(f"{ESCROW}/{row.id}", headers=auth("farmer_amina")).status_code == 200
    assert client.get(f"{ESCROW}/{row.id}", headers=auth("admin")).status_code == 200
    outsider = client.get(f"{ESCROW}/{row.id}", headers=auth("buyer_b"))
    assert outsider.status_code == 403
    assert outsider.json()["error"]["code"] == "not_escrow_party"


def test_buyer_receipt_confirmation_releases_escrow_to_farmer(client, db, accounts, auth):
    order = _create_order(client, db, auth, quantity=10)
    _pay(client, auth, order["id"])
    delivery_id = _deliver(client, db, auth, order["id"])

    confirmed = client.post(
        f"{DELIVERIES}/{delivery_id}/confirm", headers=auth("buyer_a"),
        json={"received": True, "notes": "Received in good order"},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["order"]["status"] == "completed"

    escrow = client.get(f"{ESCROW}/order/{order['id']}", headers=auth("buyer_a"))
    assert escrow.status_code == 200, escrow.text
    body = escrow.json()
    assert body["status"] == "released"
    assert body["released_at"] is not None
    assert body["release_basis"] == "buyer_confirmed_receipt"
    assert body["amount"] == pytest.approx(182700.0)

    # idempotent: confirming again does not double-release or fail
    replay = client.post(f"{DELIVERIES}/{delivery_id}/confirm", headers=auth("buyer_a"), json={})
    assert replay.status_code == 200, replay.text
    _fresh(db)
    row = db.execute(select(Escrow).where(Escrow.order_id == order["id"])).scalar_one()
    assert row.status == "released"


def test_early_release_and_non_buyer_are_rejected(client, db, accounts, auth):
    order = _create_order(client, db, auth, quantity=10)
    _pay(client, auth, order["id"])
    escrow = client.get(f"{ESCROW}/order/{order['id']}", headers=auth("buyer_a")).json()

    early = client.post(f"{ESCROW}/{escrow['id']}/release", json={}, headers=auth("buyer_a"))
    assert early.status_code == 409
    assert early.json()["error"]["code"] == "delivery_not_confirmed"

    delivery_id = _deliver(client, db, auth, order["id"])

    farmer = client.post(f"{ESCROW}/{escrow['id']}/release", json={}, headers=auth("farmer_amina"))
    assert farmer.status_code == 403

    released = client.post(
        f"{ESCROW}/{escrow['id']}/release", json={"note": "buyer inspected and released"}, headers=auth("buyer_a")
    )
    assert released.status_code == 200, released.text
    assert released.json()["status"] == "released"
    assert released.json()["release_basis"] == "buyer inspected and released"


def test_dispute_freezes_escrow_and_staff_refund_returns_funds(client, db, accounts, auth):
    order = _create_order(client, db, auth, quantity=10)
    _pay(client, auth, order["id"])

    dispute = client.post(
        DISPUTES, headers=auth("buyer_a"),
        json={"order_id": order["id"], "reason": "quality issue", "description": "Crates arrived bruised"},
    )
    assert dispute.status_code in (200, 201), dispute.text

    escrow = client.get(f"{ESCROW}/order/{order['id']}", headers=auth("buyer_a"))
    assert escrow.status_code == 200, escrow.text
    assert escrow.json()["status"] == "disputed"

    farmer_refund = client.post(f"{ESCROW}/{escrow.json()['id']}/refund", json={"note": "x"}, headers=auth("farmer_amina"))
    assert farmer_refund.status_code == 403

    refunded = client.post(
        f"{ESCROW}/{escrow.json()['id']}/refund", json={"note": "dispute resolved in buyer favour"}, headers=auth("support")
    )
    assert refunded.status_code == 200, refunded.text
    assert refunded.json()["status"] == "refunded"
    assert refunded.json()["refunded_at"] is not None
    assert refunded.json()["notes"] == "dispute resolved in buyer favour"

    # second refund is a conflict, not a double refund
    again = client.post(f"{ESCROW}/{escrow.json()['id']}/refund", json={}, headers=auth("support"))
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "escrow_not_refundable"


def test_payment_refund_also_refunds_held_escrow(client, db, accounts, auth):
    order = _create_order(client, db, auth, quantity=10)
    payment_id, _ = _pay(client, auth, order["id"])

    refunded = client.post(
        f"{PAYMENTS}/{payment_id}/refund", headers=auth("admin"),
        json={"reason": "buyer cancelled before pickup", "amount": 182700.0},
    )
    assert refunded.status_code == 200, refunded.text

    escrow = client.get(f"{ESCROW}/order/{order['id']}", headers=auth("buyer_a"))
    assert escrow.status_code == 200, escrow.text
    assert escrow.json()["status"] == "refunded"
    assert escrow.json()["goods"]["held"] is False


def test_escrow_list_summary_and_scoping(client, db, accounts, auth):
    first = _create_order(client, db, auth, quantity=10)
    _pay(client, auth, first["id"])
    second = _create_order(client, db, auth, quantity=5)

    # unpaid order has no escrow until payment is verified
    assert client.get(f"{ESCROW}/order/{second['id']}", headers=auth("buyer_a")).status_code == 404

    listed = client.get(ESCROW, headers=auth("buyer_a"))
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert len(body["items"]) == 1
    assert body["meta"]["total"] == 1
    assert body["scope"] == "participant"

    other = client.get(ESCROW, headers=auth("buyer_b"))
    assert other.status_code == 200
    assert other.json()["items"] == []

    staff_list = client.get(ESCROW, headers=auth("admin"))
    assert staff_list.status_code == 200
    assert staff_list.json()["scope"] == "all"

    summary = client.get(f"{ESCROW}/summary", headers=auth("admin"))
    assert summary.status_code == 200, summary.text
    data = summary.json()
    assert data["held_amount"] == pytest.approx(182700.0)
    assert data["by_status"]["held"]["count"] == 1
    assert "released only after" in data["rule"].lower()

    own = client.get(f"{ESCROW}/summary", headers=auth("buyer_b"))
    assert own.status_code == 200
    assert own.json()["held_amount"] == pytest.approx(0.0)
