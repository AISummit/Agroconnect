"""Notification centre tests: inbox scoping, unread, read state, preferences, dispatch."""
from __future__ import annotations

from uuid import uuid4

from sqlalchemy import func, select

from app.models import AuditLog, Notification, NotificationPreference, utcnow

API = "/api/v1"


def make_notification(db, user_id: str, *, channel: str = "in_app", category: str = "orders",
                      title: str = "Order update", read: bool = False, body: str = "Something happened.",
                      payload: dict | None = None) -> Notification:
    row = Notification(
        user_id=user_id,
        channel=channel,
        category=category,
        template="test.template",
        title=title,
        body=body,
        payload=payload or {},
        status="sent",
        sent_at=utcnow(),
        read_at=utcnow() if read else None,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


# --------------------------------------------------------------------------- #
# Inbox listing & scoping
# --------------------------------------------------------------------------- #
def test_notification_list_is_role_scoped_and_filterable(client, db, accounts, auth):
    mine_unread = make_notification(db, accounts["buyer_a"].id, channel="in_app", category="orders")
    mine_read = make_notification(db, accounts["buyer_a"].id, channel="whatsapp", category="market",
                                  title="Price alert", read=True)
    other = make_notification(db, accounts["buyer_b"].id, channel="in_app", category="orders")

    everything = client.get(f"{API}/notifications", headers=auth("buyer_a"))
    assert everything.status_code == 200, everything.text
    body = everything.json()
    assert body["meta"]["total"] == 2
    assert body["scope"] == "self"
    assert {row["id"] for row in body["items"]} == {mine_unread.id, mine_read.id}
    assert other.id not in {row["id"] for row in body["items"]}
    # Page[T] envelope
    assert set(body["meta"]) >= {"page", "per_page", "total", "pages", "has_next", "has_prev"}

    by_channel = client.get(f"{API}/notifications", params={"channel": "whatsapp"}, headers=auth("buyer_a"))
    assert by_channel.status_code == 200
    assert by_channel.json()["meta"]["total"] == 1
    assert by_channel.json()["items"][0]["id"] == mine_read.id

    by_category = client.get(f"{API}/notifications", params={"category": "orders"}, headers=auth("buyer_a"))
    assert by_category.json()["meta"]["total"] == 1
    assert by_category.json()["items"][0]["id"] == mine_unread.id

    unread_only = client.get(f"{API}/notifications", params={"read": "false"}, headers=auth("buyer_a"))
    assert unread_only.json()["meta"]["total"] == 1
    assert unread_only.json()["items"][0]["is_read"] is False

    read_only = client.get(f"{API}/notifications", params={"read": "true"}, headers=auth("buyer_a"))
    assert read_only.json()["meta"]["total"] == 1
    assert read_only.json()["items"][0]["id"] == mine_read.id

    theirs = client.get(f"{API}/notifications", headers=auth("buyer_b"))
    assert theirs.json()["meta"]["total"] == 1
    assert theirs.json()["items"][0]["id"] == other.id

    # Staff may inspect another account's inbox; a normal user may not.
    staff_view = client.get(f"{API}/notifications", params={"user_id": accounts["buyer_a"].id},
                            headers=auth("admin"))
    assert staff_view.status_code == 200, staff_view.text
    assert staff_view.json()["meta"]["total"] == 2
    assert staff_view.json()["scope"] == "staff"

    forbidden = client.get(f"{API}/notifications", params={"user_id": accounts["buyer_a"].id},
                           headers=auth("buyer_b"))
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "notification_scope_forbidden"


def test_unread_count_overall_and_per_channel(client, db, accounts, auth):
    make_notification(db, accounts["buyer_a"].id, channel="in_app", category="orders")
    make_notification(db, accounts["buyer_a"].id, channel="in_app", category="market")
    make_notification(db, accounts["buyer_a"].id, channel="whatsapp", category="orders")
    make_notification(db, accounts["buyer_a"].id, channel="in_app", category="orders", read=True)

    response = client.get(f"{API}/notifications/unread-count", headers=auth("buyer_a"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["unread"] == 3
    assert body["in_app"] == 2
    assert body["by_channel"] == {"in_app": 2, "whatsapp": 1}

    other = client.get(f"{API}/notifications/unread-count", headers=auth("buyer_b"))
    assert other.json()["unread"] == 0


def test_mark_read_is_idempotent_and_scoped(client, db, accounts, auth):
    row = make_notification(db, accounts["buyer_a"].id)
    others_row = make_notification(db, accounts["buyer_b"].id)

    first = client.post(f"{API}/notifications/{row.id}/read", headers=auth("buyer_a"))
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["notification"]["is_read"] is True
    assert body["read_at"] if "read_at" in body else True
    assert body["unread"] == 0
    assert body["already_read"] is False

    second = client.post(f"{API}/notifications/{row.id}/read", headers=auth("buyer_a"))
    assert second.status_code == 200
    assert second.json()["already_read"] is True

    missing = client.post(f"{API}/notifications/{uuid4()}/read", headers=auth("buyer_a"))
    assert missing.status_code == 404

    forbidden = client.post(f"{API}/notifications/{others_row.id}/read", headers=auth("buyer_a"))
    assert forbidden.status_code == 403

    db.expire_all()
    stored = db.execute(select(Notification).where(Notification.id == row.id)).scalar_one()
    assert stored.read_at is not None
    audits = db.execute(select(AuditLog).where(AuditLog.action == "notification.read")).scalars().all()
    assert len(audits) == 1  # the re-read did not duplicate the audit entry


def test_read_all_marks_every_unread_notification(client, db, accounts, auth):
    make_notification(db, accounts["buyer_a"].id, channel="in_app")
    make_notification(db, accounts["buyer_a"].id, channel="whatsapp")
    make_notification(db, accounts["buyer_a"].id, channel="email", category="alerts")
    other = make_notification(db, accounts["buyer_b"].id)

    response = client.post(f"{API}/notifications/read-all", headers=auth("buyer_a"))
    assert response.status_code == 200, response.text
    assert response.json()["updated"] == 3
    assert response.json()["unread"] == 0

    unread = client.get(f"{API}/notifications/unread-count", headers=auth("buyer_a")).json()
    assert unread["unread"] == 0

    db.expire_all()
    assert db.execute(select(Notification).where(Notification.id == other.id)).scalar_one().read_at is None
    audits = db.execute(select(AuditLog).where(AuditLog.action == "notification.read_all")).scalars().all()
    assert len(audits) == 1


# --------------------------------------------------------------------------- #
# Preferences
# --------------------------------------------------------------------------- #
def test_preferences_round_trip_persists_rows(client, db, accounts, auth):
    initial = client.get(f"{API}/notifications/preferences", headers=auth("buyer_a"))
    assert initial.status_code == 200, initial.text
    body = initial.json()
    stored = {(item["channel"], item["category"]): item["enabled"] for item in body["items"]}
    assert stored[("in_app", "orders")] is True  # seeded preference
    assert body["default_enabled"] is True
    assert "whatsapp" in body["channels"]
    assert any(entry["channel"] == "email" for entry in body["matrix"])

    update = client.put(
        f"{API}/notifications/preferences",
        json={"preferences": [
            {"channel": "whatsapp", "category": "orders", "enabled": False},
            {"channel": "sms", "category": "alerts", "enabled": True},
        ]},
        headers=auth("buyer_a"),
    )
    assert update.status_code == 200, update.text
    updated = {(item["channel"], item["category"]): item["enabled"] for item in update.json()["items"]}
    assert updated[("whatsapp", "orders")] is False
    assert updated[("sms", "alerts")] is True

    db.expire_all()
    row = db.execute(
        select(NotificationPreference).where(
            NotificationPreference.user_id == accounts["buyer_a"].id,
            NotificationPreference.channel == "whatsapp",
            NotificationPreference.category == "orders",
        )
    ).scalar_one()
    assert row.enabled is False
    sms_row = db.execute(
        select(NotificationPreference).where(
            NotificationPreference.user_id == accounts["buyer_a"].id,
            NotificationPreference.channel == "sms",
            NotificationPreference.category == "alerts",
        )
    ).scalar_one()
    assert sms_row.enabled is True

    reread = client.get(f"{API}/notifications/preferences", headers=auth("buyer_a")).json()
    assert {(item["channel"], item["category"]): item["enabled"] for item in reread["items"]}[
        ("whatsapp", "orders")] is False

    audits = db.execute(
        select(AuditLog).where(AuditLog.action == "notification.preferences_updated")
    ).scalars().all()
    assert len(audits) == 1


def test_preferences_validation_rejects_bad_input(client, db, accounts, auth):
    bad_channel = client.put(
        f"{API}/notifications/preferences",
        json={"preferences": [{"channel": "telepathy", "category": "orders", "enabled": True}]},
        headers=auth("buyer_a"),
    )
    assert bad_channel.status_code == 422, bad_channel.text

    duplicate = client.put(
        f"{API}/notifications/preferences",
        json={"preferences": [
            {"channel": "email", "category": "orders", "enabled": True},
            {"channel": "email", "category": "orders", "enabled": False},
        ]},
        headers=auth("buyer_a"),
    )
    assert duplicate.status_code == 422, duplicate.text


def test_disabled_preference_blocks_channel_dispatch(client, db, accounts, auth):
    client.put(
        f"{API}/notifications/preferences",
        json={"preferences": [{"channel": "whatsapp", "category": "orders", "enabled": False}]},
        headers=auth("buyer_a"),
    )

    blocked = client.post(f"{API}/notifications/test",
                          json={"channel": "whatsapp", "category": "orders", "title": "Blocked"},
                          headers=auth("buyer_a"))
    assert blocked.status_code == 200, blocked.text
    assert blocked.json()["requested_channels"] == ["whatsapp"]
    assert blocked.json()["dispatched"] == 0
    assert blocked.json()["deliveries"] == []

    client.put(
        f"{API}/notifications/preferences",
        json={"preferences": [{"channel": "whatsapp", "category": "orders", "enabled": True}]},
        headers=auth("buyer_a"),
    )
    allowed = client.post(f"{API}/notifications/test",
                          json={"channel": "whatsapp", "category": "orders", "title": "Allowed"},
                          headers=auth("buyer_a"))
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["dispatched"] == 1
    assert allowed.json()["deliveries"][0]["channel"] == "whatsapp"


# --------------------------------------------------------------------------- #
# Test dispatch
# --------------------------------------------------------------------------- #
def test_test_dispatch_creates_and_labels_console_delivery(client, db, accounts, auth):
    response = client.post(f"{API}/notifications/test",
                           json={"channel": "email", "category": "general",
                                 "title": "Dispatch probe", "body": "Checking the email pipe."},
                           headers=auth("buyer_a"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["dispatched"] == 1
    assert body["is_test"] is True
    delivery = body["deliveries"][0]
    assert delivery["channel"] == "email"
    assert delivery["provider"] == "console"  # no SMTP in this environment
    assert delivery["simulated"] is True
    assert delivery["label"] == "simulated/console"
    assert delivery["notification_status"] == "sent"

    db.expire_all()
    row = db.execute(select(Notification).where(Notification.id == delivery["notification_id"])).scalar_one()
    assert row.user_id == accounts["buyer_a"].id
    assert row.category == "general" and row.template == "notification.test"
    assert row.payload["delivery"]["provider"] == "console"
    assert row.read_at is None

    inbox = client.get(f"{API}/notifications", params={"category": "general"}, headers=auth("buyer_a")).json()
    assert any(item["id"] == row.id for item in inbox["items"])

    audits = db.execute(
        select(AuditLog).where(AuditLog.action == "notification.test_dispatched")
    ).scalars().all()
    assert len(audits) == 1


def test_test_dispatch_multi_channel_per_channel_status(client, db, accounts, auth):
    response = client.post(f"{API}/notifications/test",
                           json={"channels": ["in_app", "whatsapp", "sms"], "category": "general",
                                 "title": "Multi channel probe"},
                           headers=auth("buyer_a"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["dispatched"] == 3
    by_channel = {delivery["channel"]: delivery for delivery in body["deliveries"]}

    assert by_channel["in_app"]["provider"] == "in_app"
    assert by_channel["in_app"]["simulated"] is False
    assert by_channel["whatsapp"]["simulated"] is True  # dry-run / no credentials
    assert by_channel["sms"]["simulated"] is True       # console adapter
    assert set(body["channel_labels"]) == {"in_app", "whatsapp", "sms"}

    db.expire_all()
    created = db.execute(
        select(func.count()).select_from(Notification).where(
            Notification.user_id == accounts["buyer_a"].id,
            Notification.template == "notification.test",
        )
    ).scalar()
    assert created == 3


def test_notification_endpoints_require_authentication(client):
    assert client.get(f"{API}/notifications").status_code == 401
    assert client.get(f"{API}/notifications/unread-count").status_code == 401
    assert client.get(f"{API}/notifications/preferences").status_code == 401
    assert client.post(f"{API}/notifications/read-all").status_code == 401
    assert client.post(f"{API}/notifications/test", json={}).status_code == 401
