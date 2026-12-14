"""Deliveries: role-scoped access, tracking progression, proof of delivery, buyer confirmation."""
from __future__ import annotations

from datetime import date

from sqlalchemy import select

from app.models import AuditLog, Delivery, Order, User, utcnow
from app.services.ids import business_reference

API = "/api/v1"


def _make_order(db, *, buyer, farmer, status="paid", quantity_kg=1000.0, unit_price=500.0):
    order = Order(
        order_number=business_reference("order"),
        buyer_id=buyer.id,
        farmer_id=farmer.id,
        crop_name="tomato",
        quantity=quantity_kg,
        unit="kg",
        quantity_kg=quantity_kg,
        unit_price=unit_price,
        subtotal=quantity_kg * unit_price,
        total_amount=quantity_kg * unit_price,
        status=status,
        delivery_address="Mandate Market, Ilorin",
        delivery_latitude=8.4966,
        delivery_longitude=4.5421,
        required_by=date.today(),
    )
    db.add(order)
    db.commit()
    db.refresh(order)
    return order


def _assign(client, db, auth, order_id, vehicle_id=None):
    if vehicle_id is None:
        from app.models import Vehicle

        vehicle_id = db.execute(select(Vehicle).where(Vehicle.plate_number == "KWG-482-XA")).scalar_one().id
    response = client.post(f"{API}/logistics/assign", headers=auth("admin"),
                           json={"order_id": order_id, "vehicle_id": vehicle_id, "eta_hours": 8})
    assert response.status_code == 200, response.text
    return response.json()["delivery"]["id"]


def _advance(client, auth, delivery_id, status, note=None):
    payload = {"status": status}
    if note:
        payload["note"] = note
    response = client.post(f"{API}/deliveries/{delivery_id}/status", headers=auth("transporter"), json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def _in_transit(client, db, auth, accounts):
    order = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"], quantity_kg=1000)
    delivery_id = _assign(client, db, auth, order.id)
    for status in ("en_route", "picked_up", "in_transit"):
        _advance(client, auth, delivery_id, status)
    return order, delivery_id


def test_delivery_list_is_role_scoped(client, db, auth, accounts):
    order = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"])
    delivery_id = _assign(client, db, auth, order.id)

    for account in ("transporter", "farmer_amina", "buyer_a", "admin", "support"):
        listed = client.get(f"{API}/deliveries", headers=auth(account))
        assert listed.status_code == 200, (account, listed.text)
        ids = [row["id"] for row in listed.json()["items"]]
        assert delivery_id in ids, account

    outsider = client.get(f"{API}/deliveries", headers=auth("buyer_b"))
    assert outsider.status_code == 200
    assert outsider.json()["items"] == []
    assert outsider.json()["meta"]["total"] == 0

    filtered = client.get(f"{API}/deliveries", headers=auth("admin"), params={"order_id": order.id})
    assert [row["id"] for row in filtered.json()["items"]] == [delivery_id]


def test_delivery_detail_visibility(client, db, auth, accounts):
    order = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"])
    delivery_id = _assign(client, db, auth, order.id)

    detail = client.get(f"{API}/deliveries/{delivery_id}", headers=auth("buyer_a"))
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["order"]["order_number"] == order.order_number
    assert body["tracking_code"] == body["tracking_code"].upper()
    assert body["tracking"][0]["status"] == "assigned"
    assert body["allowed_transitions"] == ["en_route", "picked_up", "failed", "cancelled"]

    assert client.get(f"{API}/deliveries/{delivery_id}", headers=auth("farmer_amina")).status_code == 200
    assert client.get(f"{API}/deliveries/{delivery_id}", headers=auth("transporter")).status_code == 200

    outsider = client.get(f"{API}/deliveries/{delivery_id}", headers=auth("buyer_b"))
    assert outsider.status_code == 403
    assert outsider.json()["error"]["code"] == "delivery_not_visible"

    assert client.get(f"{API}/deliveries/does-not-exist", headers=auth("admin")).status_code == 404


def test_status_progression_records_ordered_tracking(client, db, auth, accounts):
    order = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"])
    delivery_id = _assign(client, db, auth, order.id)

    progression = ["en_route", "picked_up", "in_transit", "delivered"]
    for status in progression:
        body = _advance(client, auth, delivery_id, status, note=f"moved to {status}")
        assert body["delivery"]["status"] == status
        assert body["tracking_event"]["status"] == status

    tracking = client.get(f"{API}/deliveries/{delivery_id}/tracking", headers=auth("buyer_a"))
    assert tracking.status_code == 200, tracking.text
    payload = tracking.json()
    assert [event["status"] for event in payload["events"]] == ["assigned", *progression]
    assert [event["sequence"] for event in payload["events"]] == list(range(5))
    timestamps = [event["at"] for event in payload["events"]]
    assert timestamps == sorted(timestamps)
    assert payload["event_count"] == 5
    assert payload["ordered"] is True

    db.expire_all()
    stored = db.get(Delivery, delivery_id)
    assert [event["status"] for event in stored.tracking] == ["assigned", *progression]
    assert stored.picked_up_at is not None and stored.delivered_at is not None

    # The order mirrors only legal order transitions.
    refreshed = db.get(Order, order.id)
    assert refreshed.status == "delivered"
    assert refreshed.delivered_at is not None


def test_illegal_status_transition_is_rejected(client, db, auth, accounts):
    order = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"])
    delivery_id = _assign(client, db, auth, order.id)

    jumped = client.post(f"{API}/deliveries/{delivery_id}/status", headers=auth("transporter"),
                         json={"status": "delivered"})
    assert jumped.status_code == 409
    assert jumped.json()["error"]["code"] == "illegal_delivery_transition"
    assert jumped.json()["error"]["details"]["from"] == "assigned"

    unknown = client.post(f"{API}/deliveries/{delivery_id}/status", headers=auth("transporter"),
                          json={"status": "teleported"})
    assert unknown.status_code == 422

    outsider = client.post(f"{API}/deliveries/{delivery_id}/status", headers=auth("farmer_amina"),
                           json={"status": "en_route"})
    assert outsider.status_code == 403  # farmers do not hold delivery:update


def test_proof_of_delivery_photo_signature_and_received_quantity(client, db, auth, accounts):
    order, delivery_id = _in_transit(client, db, auth, accounts)

    early_order = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"])
    early_delivery = _assign(client, db, auth, early_order.id)
    too_early = client.post(
        f"{API}/deliveries/{early_delivery}/proof", headers=auth("transporter"),
        files={"photo": ("proof.png", b"\x89PNG\r\n\x1a\n" + b"0" * 64, "image/png")},
        data={"signature_name": "Grace Nnamdi", "received_quantity_kg": "900"},
    )
    assert too_early.status_code == 409
    assert too_early.json()["error"]["code"] == "delivery_not_ready_for_proof"

    proof = client.post(
        f"{API}/deliveries/{delivery_id}/proof", headers=auth("transporter"),
        files={"photo": ("proof.png", b"\x89PNG\r\n\x1a\n" + b"0" * 64, "image/png")},
        data={"signature_name": "Grace Nnamdi", "received_quantity_kg": "950",
              "notes": "Three crates damaged in transit"},
    )
    assert proof.status_code == 200, proof.text
    body = proof.json()
    assert body["signature_name"] == "Grace Nnamdi"
    assert body["proof_url"].startswith("/uploads/deliveries/")
    assert body["proof_image"]["content_type"] == "image/png"
    assert body["received_quantity_kg"] == 950.0
    assert body["quantity_shortfall_kg"] == 50.0
    assert body["quantity_mismatch"] is True

    db.expire_all()
    stored = db.get(Delivery, delivery_id)
    assert stored.proof_url == body["proof_url"]
    assert stored.cost_breakdown["proof"]["received_quantity_kg"] == 950.0
    assert stored.cost_breakdown["proof"]["shortfall_kg"] == 50.0
    assert stored.tracking[-1]["status"] == "proof_of_delivery"

    bad_type = client.post(
        f"{API}/deliveries/{delivery_id}/proof", headers=auth("transporter"),
        files={"photo": ("notes.txt", b"not an image", "text/plain")},
        data={"signature_name": "Grace Nnamdi"},
    )
    assert bad_type.status_code == 422
    assert "Unsupported image type" in bad_type.json()["error"]["message"]


def test_only_the_buyer_can_confirm_receipt(client, db, auth, accounts):
    order, delivery_id = _in_transit(client, db, auth, accounts)

    premature = client.post(f"{API}/deliveries/{delivery_id}/confirm", headers=auth("buyer_a"), json={})
    assert premature.status_code == 409
    assert premature.json()["error"]["code"] == "delivery_not_delivered"

    _advance(client, auth, delivery_id, "delivered")

    for account in ("farmer_amina", "transporter", "buyer_b"):
        denied = client.post(f"{API}/deliveries/{delivery_id}/confirm", headers=auth(account), json={})
        assert denied.status_code == 403, (account, denied.text)
        assert denied.json()["error"]["code"] == "not_buyer"

    confirmed = client.post(f"{API}/deliveries/{delivery_id}/confirm", headers=auth("buyer_a"),
                            json={"received": True, "notes": "Received in good order"})
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["order"]["status"] == "completed"
    assert body["order"]["completed_at"] is not None
    assert body["tracking_code"].startswith("TRK-")

    db.expire_all()
    refreshed = db.get(Order, order.id)
    assert refreshed.status == "completed"
    assert refreshed.completed_at is not None
    assert refreshed.delivered_at is not None

    delivery = db.get(Delivery, delivery_id)
    assert delivery.tracking[-1]["status"] == "buyer_confirmed"

    actions = set(db.execute(select(AuditLog.action).where(
        AuditLog.entity_id == delivery_id)).scalars().all())
    assert {"delivery.confirmed", "delivery.buyer_confirmed"} <= actions

    replay = client.post(f"{API}/deliveries/{delivery_id}/confirm", headers=auth("buyer_a"), json={})
    assert replay.status_code == 200  # idempotent when the order is already completed
