"""Disputes: open, role-scoped listing, staff review and resolution with audit/notifications."""
from __future__ import annotations

from datetime import date

from sqlalchemy import select

from app.models import AuditLog, Dispute, Notification, Order
from app.services.ids import business_reference

API = "/api/v1"


def _make_order(db, *, buyer, farmer, status="paid", quantity_kg=1000.0):
    order = Order(
        order_number=business_reference("order"),
        buyer_id=buyer.id,
        farmer_id=farmer.id,
        crop_name="tomato",
        quantity=quantity_kg,
        unit="kg",
        quantity_kg=quantity_kg,
        unit_price=500.0,
        subtotal=quantity_kg * 500.0,
        total_amount=quantity_kg * 500.0,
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


def _open(client, auth, order_id, *, reason="short_weight", evidence=None):
    return client.post(f"{API}/disputes", headers=auth("buyer_a"),
                       json={"order_id": order_id, "reason": reason,
                             "description": "Received 950kg against 1000kg ordered.",
                             "evidence": evidence or [{"type": "photo", "url": "/uploads/deliveries/x.png"}]})


def test_open_dispute_notifies_counterparty_and_audits(client, db, auth, accounts):
    order = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"])

    response = _open(client, auth, order.id)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "open"
    assert body["raised_by"] == accounts["buyer_a"].id
    assert body["against_id"] == accounts["farmer_amina"].id
    assert body["order_number"] == order.order_number
    assert body["order_status"] == "disputed"
    assert body["evidence"][0]["type"] == "photo"
    assert body["next_actions"] == ["review", "resolve"]

    db.expire_all()
    stored = db.get(Dispute, body["id"])
    assert stored.reason == "short_weight"
    assert db.get(Order, order.id).status == "disputed"

    audit = db.execute(select(AuditLog).where(
        AuditLog.action == "dispute.opened", AuditLog.entity_id == body["id"])).scalar_one()
    assert audit.actor_id == accounts["buyer_a"].id

    notified = db.execute(select(Notification).where(
        Notification.user_id == accounts["farmer_amina"].id,
        Notification.template == "dispute.opened")).scalars().all()
    assert len(notified) == 1
    assert notified[0].payload["dispute_id"] == body["id"]


def test_only_order_party_may_open_and_self_dispute_is_rejected(client, db, auth, accounts):
    order = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"])

    outsider = client.post(f"{API}/disputes", headers=auth("buyer_b"),
                           json={"order_id": order.id, "reason": "not mine"})
    assert outsider.status_code == 403
    assert outsider.json()["error"]["code"] == "not_order_party"

    self_dispute = client.post(f"{API}/disputes", headers=auth("buyer_a"),
                               json={"order_id": order.id, "reason": "self", "against_id": accounts["buyer_a"].id})
    assert self_dispute.status_code == 403
    assert self_dispute.json()["error"]["code"] == "invalid_counterparty"

    stranger = client.post(f"{API}/disputes", headers=auth("buyer_a"),
                           json={"order_id": order.id, "reason": "stranger", "against_id": accounts["buyer_b"].id})
    assert stranger.status_code == 403

    blank = client.post(f"{API}/disputes", headers=auth("buyer_a"),
                        json={"order_id": order.id, "reason": "x"})
    assert blank.status_code == 422


def test_duplicate_open_dispute_is_rejected(client, db, auth, accounts):
    order = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"])
    first = _open(client, auth, order.id)
    assert first.status_code == 201

    duplicate = _open(client, auth, order.id)
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "dispute_exists"
    assert duplicate.json()["error"]["details"]["dispute_id"] == first.json()["id"]


def test_dispute_list_and_detail_are_role_scoped(client, db, auth, accounts):
    order = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"])
    dispute_id = _open(client, auth, order.id).json()["id"]

    for account, expected in (("buyer_a", 1), ("farmer_amina", 1), ("admin", 1), ("support", 1), ("buyer_b", 0)):
        listed = client.get(f"{API}/disputes", headers=auth(account))
        assert listed.status_code == 200, (account, listed.text)
        assert listed.json()["meta"]["total"] == expected, account

    assert client.get(f"{API}/disputes/{dispute_id}", headers=auth("farmer_amina")).status_code == 200
    assert client.get(f"{API}/disputes/{dispute_id}", headers=auth("transporter")).status_code == 403
    assert client.get(f"{API}/disputes/{dispute_id}", headers=auth("buyer_b")).status_code == 403

    filtered = client.get(f"{API}/disputes", headers=auth("admin"), params={"status": "open",
                                                                          "order_id": order.id})
    assert [row["id"] for row in filtered.json()["items"]] == [dispute_id]

    resolved_only = client.get(f"{API}/disputes", headers=auth("admin"), params={"status": "resolved"})
    assert resolved_only.json()["items"] == []


def test_staff_review_and_resolve_lifecycle(client, db, auth, accounts):
    order = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"])
    dispute_id = _open(client, auth, order.id).json()["id"]

    member_review = client.post(f"{API}/disputes/{dispute_id}/review", headers=auth("farmer_amina"),
                               json={"note": "I disagree"})
    assert member_review.status_code == 403

    reviewed = client.post(f"{API}/disputes/{dispute_id}/review", headers=auth("support"),
                           json={"note": "Photographs received; verifying weights."})
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["status"] == "under_review"
    assert reviewed.json()["evidence"][-1]["type"] == "review_note"
    assert reviewed.json()["next_actions"] == ["resolve"]

    review_again = client.post(f"{API}/disputes/{dispute_id}/review", headers=auth("support"), json={})
    assert review_again.status_code == 409
    assert review_again.json()["error"]["code"] == "dispute_not_reviewable"

    too_short = client.post(f"{API}/disputes/{dispute_id}/resolve", headers=auth("admin"),
                            json={"outcome": "resolved", "resolution": "ok"})
    assert too_short.status_code == 422

    resolved = client.post(f"{API}/disputes/{dispute_id}/resolve", headers=auth("admin"),
                           json={"outcome": "resolved",
                                 "resolution": "50kg shortfall refunded to the buyer; farmer warned."})
    assert resolved.status_code == 200, resolved.text
    body = resolved.json()
    assert body["status"] == "resolved"
    assert body["resolution"].startswith("50kg shortfall")
    assert body["resolved_by"] == accounts["admin"].id
    assert body["resolved_at"] is not None
    assert body["outcome"] == "resolved"
    assert body["evidence"][-1]["type"] == "resolution"
    assert body["next_actions"] == []

    db.expire_all()
    stored = db.get(Dispute, dispute_id)
    assert stored.status == "resolved"
    assert stored.resolved_by == accounts["admin"].id
    assert stored.resolved_at is not None

    actions = set(db.execute(select(AuditLog.action).where(
        AuditLog.entity_id == dispute_id)).scalars().all())
    assert {"dispute.opened", "dispute.reviewed", "dispute.resolved"} <= actions

    recipients = set(db.execute(select(Notification.user_id).where(
        Notification.template == "dispute.resolved")).scalars().all())
    assert {accounts["buyer_a"].id, accounts["farmer_amina"].id} <= recipients

    again = client.post(f"{API}/disputes/{dispute_id}/resolve", headers=auth("admin"),
                        json={"outcome": "rejected", "resolution": "Already closed."})
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "dispute_not_resolvable"
