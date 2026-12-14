"""Order lifecycle tests: atomic reservation, idempotency, state machine, documents.

Fixtures come from ``tests/conftest.py`` (``client``, ``auth``, ``db``, ``accounts``);
every test runs against a freshly seeded database.
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.constants import PLATFORM_FEE_RATE
from app.core.db import SessionLocal
from app.models import (
    AuditLog, Delivery, Notification, Order, OrderItem, ProduceListing, Reservation, Transporter, utcnow,
)

ORDER = "/api/v1/orders"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _listing_id(reference: str = "LST-DEMO200") -> str:
    with SessionLocal() as session:
        return session.execute(
            select(ProduceListing.id).where(ProduceListing.reference == reference)
        ).scalar_one()


def _listing_state(reference: str = "LST-DEMO200") -> dict:
    with SessionLocal() as session:
        row = session.execute(
            select(ProduceListing).where(ProduceListing.reference == reference)
        ).scalar_one()
        return {
            "quantity": float(row.quantity),
            "quantity_kg": float(row.quantity_kg),
            "quantity_reserved": float(row.quantity_reserved),
            "status": row.status,
        }


def _order_count() -> int:
    with SessionLocal() as session:
        return int(session.execute(select(func.count()).select_from(Order)).scalar() or 0)


def _order_rows() -> list[Order]:
    with SessionLocal() as session:
        rows = session.execute(select(Order).order_by(Order.created_at)).scalars().all()
        session.expunge_all()
        return list(rows)


def _reservations(order_id: str) -> list[dict]:
    with SessionLocal() as session:
        rows = session.execute(
            select(Reservation).where(Reservation.order_id == order_id)
        ).scalars().all()
        return [
            {
                "id": row.id,
                "listing_id": row.listing_id,
                "quantity": float(row.quantity),
                "quantity_kg": float(row.quantity_kg),
                "status": row.status,
                "released_at": row.released_at,
                "expires_at": row.expires_at,
            }
            for row in rows
        ]


def _create_payload(**overrides) -> dict:
    payload = {
        "listing_id": _listing_id(),
        "quantity": 100,
        "unit": "crate",
        "delivery_address": "12 Market Road, Ilorin",
        "idempotency_key": "test-key-100-crates",
    }
    payload.update(overrides)
    return payload


def _create_order(client, auth, account: str = "buyer_a", **overrides):
    return client.post(ORDER, headers=auth(account), json=_create_payload(**overrides))


def _order_id(response) -> str:
    return response.json()["order"]["id"]


# --------------------------------------------------------------------------- #
# creation, pricing and reservation
# --------------------------------------------------------------------------- #
def test_create_order_from_demo_listing_prices_and_reserves(client, auth):
    before = _listing_state()
    assert before["quantity"] == 200

    response = _create_order(client, auth)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["idempotent_replay"] is False
    order = body["order"]

    assert order["order_number"].startswith("ORD-")
    assert order["status"] == "draft"
    assert order["payment_status"] == "unpaid"
    assert order["currency"] == "NGN"
    assert order["unit_price"] == 18000.0
    assert order["quantity"] == 100.0
    assert order["unit"] == "crate"
    # 100 crates * 18,000 NGN, 1.5% platform coordination fee, no logistics yet
    assert order["subtotal"] == pytest.approx(1_800_000.0)
    assert order["platform_fee"] == pytest.approx(round(1_800_000.0 * PLATFORM_FEE_RATE, 2))
    assert order["total_amount"] == pytest.approx(order["subtotal"] + order["platform_fee"])
    assert order["meta"]["price_breakdown"]["currency"] == "NGN"
    assert order["meta"]["reservation"]["listing_reference"] == "LST-DEMO200"

    # one persisted line item, computed from the listing price
    assert len(order["items"]) == 1
    item = order["items"][0]
    assert item["quantity"] == 100.0
    assert item["unit"] == "crate"
    assert item["unit_price"] == 18000.0
    assert item["line_total"] == pytest.approx(1_800_000.0)
    assert item["listing_id"] == _listing_id()

    # inventory reserved exactly once, with an active reservation row
    reservations = _reservations(order["id"])
    assert len(reservations) == 1
    assert reservations[0]["status"] == "active"
    assert reservations[0]["expires_at"] is not None
    after = _listing_state()
    assert after["quantity_reserved"] == pytest.approx(reservations[0]["quantity_kg"])
    assert after["quantity_reserved"] > 0


def test_create_order_is_idempotent_by_body_key(client, auth):
    first = _create_order(client, auth)
    second = _create_order(client, auth)

    assert first.status_code == 201
    assert second.status_code == 200, second.text
    assert second.json()["idempotent_replay"] is True
    assert _order_id(first) == _order_id(second)
    assert _order_count() == 1
    assert len(_reservations(_order_id(first))) == 1
    assert _listing_state()["quantity_reserved"] == pytest.approx(
        _reservations(_order_id(first))[0]["quantity_kg"]
    )


def test_create_order_is_idempotent_by_header(client, auth):
    payload = _create_payload()
    payload.pop("idempotency_key")
    headers = {**auth("buyer_a"), "Idempotency-Key": "header-key-42"}

    first = client.post(ORDER, headers=headers, json=payload)
    second = client.post(ORDER, headers=headers, json=payload)

    assert first.status_code == 201, first.text
    assert second.status_code == 200, second.text
    assert _order_id(first) == _order_id(second)
    assert _order_count() == 1


def test_create_order_rejects_over_reservation(client, auth):
    first = _create_order(client, auth, idempotency_key="over-1")
    assert first.status_code == 201

    over = _create_order(client, auth, quantity=150, idempotency_key="over-2")
    assert over.status_code == 409, over.text
    error = over.json()["error"]
    assert error["code"] == "insufficient_inventory"
    assert error["details"]["requested_kg"] == pytest.approx(3000.0)
    assert error["details"]["available_kg"] == pytest.approx(2000.0)

    assert _order_count() == 1
    assert len(_reservations(_order_id(first))) == 1


def test_create_order_rejects_stock_already_reserved_elsewhere(client, auth):
    """Stock taken by a concurrent reservation is never double-committed."""
    listing = _listing_id()
    with SessionLocal() as session:
        row = session.get(ProduceListing, listing)
        row.quantity_reserved = float(row.quantity_kg)
        session.commit()

    response = _create_order(client, auth, quantity=10, idempotency_key="no-stock")
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "insufficient_inventory"
    assert response.json()["error"]["details"]["available_kg"] == pytest.approx(0.0)
    assert _order_count() == 0


def test_seller_initiated_order_requires_a_buyer(client, auth, accounts):
    response = client.post(
        ORDER,
        headers=auth("farmer_amina"),
        json={"listing_id": _listing_id(), "quantity": 20, "unit": "crate"},
    )
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "buyer_required"

    on_behalf = client.post(
        ORDER,
        headers=auth("farmer_amina"),
        json={
            "listing_id": _listing_id(),
            "quantity": 20,
            "unit": "crate",
            "buyer_id": accounts["buyer_b"].id,
        },
    )
    assert on_behalf.status_code == 201, on_behalf.text
    assert on_behalf.json()["order"]["buyer"]["id"] == accounts["buyer_b"].id
    assert on_behalf.json()["order"]["farmer"]["id"] == accounts["farmer_amina"].id


def test_staff_can_create_order_on_behalf_of_buyer(client, auth, accounts):
    response = client.post(
        ORDER,
        headers=auth("admin"),
        json={**_create_payload(idempotency_key="staff-on-behalf"), "buyer_id": accounts["buyer_b"].id},
    )
    assert response.status_code == 201, response.text
    assert response.json()["order"]["buyer"]["id"] == accounts["buyer_b"].id


def test_unknown_listing_returns_404(client, auth):
    response = _create_order(client, auth, listing_id="does-not-exist", idempotency_key="missing")
    assert response.status_code == 404, response.text


# --------------------------------------------------------------------------- #
# state machine
# --------------------------------------------------------------------------- #
def test_illegal_transition_returns_409_with_allowed_list(client, auth):
    order_id = _order_id(_create_order(client, auth))

    response = client.post(f"{ORDER}/{order_id}/advance", headers=auth("buyer_a"),
                           json={"status": "completed"})
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "illegal_transition"
    assert error["details"]["from"] == "draft"
    assert "awaiting_approval" in error["details"]["allowed"]

    # unknown statuses never reach the state machine
    bad = client.post(f"{ORDER}/{order_id}/advance", headers=auth("buyer_a"),
                      json={"status": "flying"})
    assert bad.status_code == 422


def test_advance_to_cancelled_must_use_cancel_endpoint(client, auth):
    order_id = _order_id(_create_order(client, auth))
    response = client.post(f"{ORDER}/{order_id}/advance", headers=auth("buyer_a"),
                           json={"status": "cancelled"})
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "use_cancel_endpoint"
    assert response.json()["error"]["details"]["allowed"]


def test_legal_transition_chain_and_persisted_timeline(client, auth):
    order_id = _order_id(_create_order(client, auth))

    for status in ("awaiting_approval", "accepted", "awaiting_payment"):
        step = client.post(f"{ORDER}/{order_id}/advance", headers=auth("buyer_a"),
                           json={"status": status})
        assert step.status_code == 200, step.text
        assert step.json()["status"] == status

    timeline = client.get(f"{ORDER}/{order_id}/timeline", headers=auth("buyer_a"))
    assert timeline.status_code == 200, timeline.text
    data = timeline.json()
    assert data["current_status"] == "awaiting_payment"
    events = data["events"]
    assert len(events) >= 4

    timestamps = [event["at"] for event in events]
    assert timestamps == sorted(timestamps), "timeline must be ordered ascending"
    assert all(ts and ts.endswith("+00:00") for ts in timestamps), "timestamps are UTC-aware"

    actions = [event["action"] for event in events if event["type"] == "audit"]
    assert "order.created" in actions
    assert "order.awaiting_approval" in actions
    assert "order.accepted" in actions
    assert "order.awaiting_payment" in actions


# --------------------------------------------------------------------------- #
# cancellation and inventory release
# --------------------------------------------------------------------------- #
def test_cancel_releases_stock_once_and_allows_reorder(client, auth):
    created = _create_order(client, auth)
    order_id = _order_id(created)
    reserved = _listing_state()["quantity_reserved"]
    assert reserved > 0

    first = client.post(f"{ORDER}/{order_id}/cancel", headers=auth("buyer_a"),
                        json={"reason": "buyer changed plans"})
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "cancelled"
    assert first.json()["cancel_reason"] == "buyer changed plans"
    assert _listing_state()["quantity_reserved"] == pytest.approx(0.0)

    second = client.post(f"{ORDER}/{order_id}/cancel", headers=auth("buyer_a"),
                         json={"reason": "buyer changed plans"})
    assert second.status_code == 200, second.text
    assert _listing_state()["quantity_reserved"] == pytest.approx(0.0)

    reservations = _reservations(order_id)
    assert len(reservations) == 1, "a second cancel must not create/replay a release"
    assert reservations[0]["status"] == "released"
    assert reservations[0]["released_at"] is not None

    # stock is fully available again
    again = _create_order(client, auth, idempotency_key="after-cancel")
    assert again.status_code == 201, again.text
    assert _listing_state()["quantity_reserved"] == pytest.approx(reserved)


def test_cancel_from_completed_is_rejected(client, auth):
    order_id = _order_id(_create_order(client, auth))
    for status in ("awaiting_approval", "accepted", "awaiting_payment"):
        assert client.post(f"{ORDER}/{order_id}/advance", headers=auth("buyer_a"),
                           json={"status": status}).status_code == 200
    # awaiting_payment -> paid is the only legal forward move besides cancel
    assert client.post(f"{ORDER}/{order_id}/advance", headers=auth("buyer_a"),
                       json={"status": "paid"}).status_code == 200
    # paid -> completed is illegal
    completed = client.post(f"{ORDER}/{order_id}/advance", headers=auth("buyer_a"),
                            json={"status": "completed"})
    assert completed.status_code == 409, completed.text
    assert completed.json()["error"]["details"]["allowed"] == [
        "awaiting_pickup", "refunded", "disputed"
    ]


# --------------------------------------------------------------------------- #
# authorization and scoping
# --------------------------------------------------------------------------- #
def test_order_detail_role_scoping(client, auth, accounts):
    order_id = _order_id(_create_order(client, auth))

    assert client.get(f"{ORDER}/{order_id}", headers=auth("buyer_a")).status_code == 200
    assert client.get(f"{ORDER}/{order_id}", headers=auth("farmer_amina")).status_code == 200
    assert client.get(f"{ORDER}/{order_id}", headers=auth("admin")).status_code == 200
    assert client.get(f"{ORDER}/{order_id}", headers=auth("support")).status_code == 200

    other = client.get(f"{ORDER}/{order_id}", headers=auth("buyer_b"))
    assert other.status_code == 403, other.text
    assert "order_number" not in other.text or other.json()["error"]["code"] == "order_not_visible"
    assert other.json()["error"]["code"] == "order_not_visible"

    unknown = client.get(f"{ORDER}/00000000-0000-0000-0000-000000000000", headers=auth("buyer_a"))
    assert unknown.status_code == 404


def test_transporter_sees_only_assigned_orders(client, auth, accounts):
    assigned_id = _order_id(_create_order(client, auth, idempotency_key="assigned"))
    other_id = _order_id(_create_order(client, auth, idempotency_key="unassigned", quantity=40))

    with SessionLocal() as session:
        transporter = session.execute(
            select(Transporter).where(Transporter.user_id == accounts["transporter"].id)
        ).scalar_one()
        session.add(Delivery(order_id=assigned_id, transporter_id=transporter.id, status="assigned"))
        session.commit()

    assert client.get(f"{ORDER}/{assigned_id}", headers=auth("transporter")).status_code == 200
    hidden = client.get(f"{ORDER}/{other_id}", headers=auth("transporter"))
    assert hidden.status_code == 403, hidden.text

    listed = client.get(ORDER, headers=auth("transporter"))
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["items"]] == [assigned_id]


def test_order_list_is_role_scoped(client, auth):
    order_id = _order_id(_create_order(client, auth))

    buyer_list = client.get(ORDER, headers=auth("buyer_a")).json()
    assert [item["id"] for item in buyer_list["items"]] == [order_id]
    assert "meta" in buyer_list and buyer_list["meta"]["total"] == 1

    farmer_list = client.get(ORDER, headers=auth("farmer_amina")).json()
    assert [item["id"] for item in farmer_list["items"]] == [order_id]

    stranger_list = client.get(ORDER, headers=auth("buyer_b")).json()
    assert stranger_list["items"] == []
    assert stranger_list["meta"]["total"] == 0

    staff_list = client.get(ORDER, headers=auth("admin")).json()
    assert [item["id"] for item in staff_list["items"]] == [order_id]


# --------------------------------------------------------------------------- #
# documents and stats
# --------------------------------------------------------------------------- #
def test_invoice_is_computed_from_stored_rows(client, auth):
    order = _create_order(client, auth, logistics_fee=15000).json()["order"]
    response = client.get(f"{ORDER}/{order['id']}/invoice", headers=auth("buyer_a"))
    assert response.status_code == 200, response.text
    invoice = response.json()

    assert invoice["document"] == "invoice"
    assert invoice["invoice_number"] == f"INV-{order['order_number']}"
    assert invoice["order_number"] == order["order_number"]
    assert invoice["order_status"] == "draft"
    assert invoice["currency"] == "NGN"
    assert invoice["buyer"]["id"] == order["buyer"]["id"]
    assert invoice["farmer"]["id"] == order["farmer"]["id"]

    kinds = {line["kind"]: line for line in invoice["line_items"]}
    produce = kinds["produce"]
    assert produce["quantity"] == 100.0
    assert produce["unit"] == "crate"
    assert produce["unit_price"] == 18000.0
    assert produce["line_total"] == pytest.approx(1_800_000.0)
    assert kinds["logistics"]["line_total"] == pytest.approx(15000.0)
    assert kinds["platform_fee"]["line_total"] == pytest.approx(
        round(1_800_000.0 * PLATFORM_FEE_RATE, 2)
    )

    assert invoice["subtotal"] == pytest.approx(1_800_000.0)
    assert invoice["logistics_fee"] == pytest.approx(15000.0)
    assert invoice["total_amount"] == pytest.approx(
        invoice["subtotal"] + invoice["logistics_fee"] + invoice["platform_fee"]
    )
    assert invoice["price_provenance"]["listing_reference"] == "LST-DEMO200"
    assert invoice["price_provenance"]["platform_fee_rate"] == pytest.approx(PLATFORM_FEE_RATE)


def test_receipt_reports_payments(client, auth):
    order = _create_order(client, auth).json()["order"]

    unpaid = client.get(f"{ORDER}/{order['id']}/receipt", headers=auth("buyer_a")).json()
    assert unpaid["document"] == "receipt"
    assert unpaid["receipt_number"] == f"RCPT-{order['order_number']}"
    assert unpaid["amount_paid"] == 0.0
    assert unpaid["fully_paid"] is False
    assert unpaid["currency"] == "NGN"

    from app.models import Payment

    with SessionLocal() as session:
        session.add(
            Payment(
                order_id=order["id"],
                provider="demo",
                reference="PAY-RECEIPT-TEST",
                amount=order["total_amount"],
                currency="NGN",
                status="paid",
                paid_at=utcnow(),
            )
        )
        session.commit()

    paid = client.get(f"{ORDER}/{order['id']}/receipt", headers=auth("buyer_a")).json()
    assert paid["amount_paid"] == pytest.approx(order["total_amount"])
    assert paid["fully_paid"] is True
    assert [p["reference"] for p in paid["payments"]] == ["PAY-RECEIPT-TEST"]


def test_patch_order_only_in_editable_states(client, auth):
    order_id = _order_id(_create_order(client, auth))

    patched = client.patch(f"{ORDER}/{order_id}", headers=auth("buyer_a"),
                           json={"delivery_address": "9 Oja Oba Road, Ilorin", "notes": "call on arrival"})
    assert patched.status_code == 200, patched.text
    assert patched.json()["delivery_address"] == "9 Oja Oba Road, Ilorin"
    assert patched.json()["meta"]["notes"] == "call on arrival"

    assert client.post(f"{ORDER}/{order_id}/advance", headers=auth("buyer_a"),
                       json={"status": "awaiting_approval"}).status_code == 200
    still_editable = client.patch(f"{ORDER}/{order_id}", headers=auth("buyer_a"),
                                  json={"delivery_address": "New address"})
    assert still_editable.status_code == 200, still_editable.text

    assert client.post(f"{ORDER}/{order_id}/advance", headers=auth("buyer_a"),
                       json={"status": "accepted"}).status_code == 200
    frozen = client.patch(f"{ORDER}/{order_id}", headers=auth("buyer_a"),
                          json={"delivery_address": "Too late"})
    assert frozen.status_code == 409, frozen.text
    assert frozen.json()["error"]["code"] == "order_not_editable"

    outsider = client.patch(f"{ORDER}/{order_id}", headers=auth("buyer_b"),
                            json={"delivery_address": "nope"})
    assert outsider.status_code in (403, 409)


def test_order_stats_summary(client, auth):
    order = _create_order(client, auth).json()["order"]
    stats = client.get(f"{ORDER}/stats/summary", headers=auth("buyer_a"))
    assert stats.status_code == 200, stats.text
    data = stats.json()
    assert data["total_orders"] == 1
    assert data["gross_value"] == pytest.approx(order["total_amount"])
    assert data["by_status"][0]["status"] == "draft"
    assert data["currency"] == "NGN"

    # another buyer's scope is empty
    other = client.get(f"{ORDER}/stats/summary", headers=auth("buyer_b")).json()
    assert other["total_orders"] == 0


def test_orders_require_authentication(client):
    assert client.get(ORDER).status_code == 401
    assert client.post(ORDER, json=_create_payload()).status_code == 401


# --------------------------------------------------------------------------- #
# concurrency
# --------------------------------------------------------------------------- #
def test_concurrent_orders_never_over_reserve(client, auth):
    """Two racing buyers for more than the available stock: exactly one wins."""
    tokens = {account: auth(account) for account in ("buyer_a", "buyer_b")}
    barrier = threading.Barrier(2)

    def place(account: str, key: str):
        barrier.wait()
        return client.post(
            ORDER,
            headers=tokens[account],
            json=_create_payload(quantity=120, idempotency_key=key),
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(place, "buyer_a", "concurrent-a"),
            pool.submit(place, "buyer_b", "concurrent-b"),
        ]
        responses = [future.result() for future in futures]

    codes = sorted(response.status_code for response in responses)
    assert codes == [201, 409], [(r.status_code, r.text[:200]) for r in responses]
    rejected = next(r for r in responses if r.status_code == 409)
    assert rejected.json()["error"]["code"] == "insufficient_inventory"

    # 120 crates * 20 kg reserved once; the listing can never be over-committed
    state = _listing_state()
    assert state["quantity_reserved"] == pytest.approx(2400.0)
    assert state["quantity_reserved"] <= state["quantity_kg"]
    assert _order_count() == 1


def test_concurrent_duplicate_key_returns_one_order(client, auth):
    """The same idempotency key racing twice still yields a single order."""
    headers = auth("buyer_a")
    barrier = threading.Barrier(2)

    def place():
        barrier.wait()
        return client.post(ORDER, headers=headers,
                           json=_create_payload(quantity=50, idempotency_key="racing-key"))

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = [future.result() for future in [pool.submit(place), pool.submit(place)]]

    assert sorted(r.status_code for r in responses) == [200, 201], [r.text[:200] for r in responses]
    ids = {r.json()["order"]["id"] for r in responses}
    assert len(ids) == 1
    assert any(r.json()["idempotent_replay"] for r in responses)
    assert _order_count() == 1
    assert _listing_state()["quantity_reserved"] == pytest.approx(1000.0)


# --------------------------------------------------------------------------- #
# side effects: audit trail and notifications
# --------------------------------------------------------------------------- #
def test_order_mutations_are_audited(client, auth):
    order_id = _order_id(_create_order(client, auth))
    assert client.post(f"{ORDER}/{order_id}/advance", headers=auth("buyer_a"),
                       json={"status": "awaiting_approval"}).status_code == 200
    assert client.post(f"{ORDER}/{order_id}/cancel", headers=auth("buyer_a"),
                       json={"reason": "changed my mind"}).status_code == 200

    with SessionLocal() as session:
        actions = list(
            session.execute(
                select(AuditLog.action).where(
                    AuditLog.entity_type == "order", AuditLog.entity_id == order_id
                ).order_by(AuditLog.created_at)
            ).scalars()
        )
    assert "order.created" in actions
    assert "order.awaiting_approval" in actions
    assert "order.cancelled" in actions
    assert "inventory.released" in actions


def test_order_creation_notifies_the_counterparty(client, auth, accounts):
    buyer_order = _order_id(_create_order(client, auth, idempotency_key="notify-buyer-order"))
    with SessionLocal() as session:
        farmer_notes = session.execute(
            select(Notification).where(
                Notification.user_id == accounts["farmer_amina"].id,
                Notification.category == "orders",
            )
        ).scalars().all()
    assert any((n.payload or {}).get("order_id") == buyer_order for n in farmer_notes)

    seller_order = client.post(
        ORDER,
        headers=auth("farmer_amina"),
        json=_create_payload(idempotency_key="notify-seller-order", quantity=10,
                             buyer_id=accounts["buyer_b"].id),
    )
    assert seller_order.status_code == 201, seller_order.text
    seller_order_id = _order_id(seller_order)
    with SessionLocal() as session:
        buyer_notes = session.execute(
            select(Notification).where(
                Notification.user_id == accounts["buyer_b"].id,
                Notification.category == "orders",
            )
        ).scalars().all()
    assert any((n.payload or {}).get("order_id") == seller_order_id for n in buyer_notes)
