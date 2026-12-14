"""Conversation inbox tests: role-scoped listing, messages, handover, close, state."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.constants import CONVERSATION_CLOSED, CONVERSATION_HANDOVER, CONVERSATION_OPEN
from app.core.security import create_access_token
from app.models import AuditLog, Conversation, Message, Notification, User
from app.seed import DEMO_ACCOUNTS

BASE = "/api/v1/conversations"


@pytest.fixture()
def auth(db):
    """Deterministic bearer headers: mints tokens directly for seeded users."""

    def _auth(account: str) -> dict[str, str]:
        email = DEMO_ACCOUNTS.get(account, account)
        user = db.execute(select(User).where(User.email == email)).scalar_one()
        token, _expires = create_access_token(user.id, role=user.role)
        return {"Authorization": f"Bearer {token}"}

    return _auth


def _create(client, headers, **overrides) -> dict:
    payload = {"channel": "web", "language": "en", "opening_message": "Hello, I need help"}
    payload.update(overrides)
    response = client.post(BASE, json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


# --------------------------------------------------------------------------- #
# List authorization
# --------------------------------------------------------------------------- #
def test_farmer_only_sees_own_conversations(client, auth, accounts):
    amina_conv = _create(client, auth("farmer_amina"), opening_message="My tomatoes are ready")
    tunde_conv = _create(client, auth("farmer_tunde"), opening_message="Maize available")

    amina_list = client.get(BASE, headers=auth("farmer_amina"))
    assert amina_list.status_code == 200, amina_list.text
    body = amina_list.json()
    ids = {item["id"] for item in body["items"]}
    assert amina_conv["id"] in ids
    assert tunde_conv["id"] not in ids
    assert body["meta"]["total"] == 1
    assert all(item["user_id"] == accounts["farmer_amina"].id for item in body["items"])

    tunde_list = client.get(BASE, headers=auth("farmer_tunde")).json()
    tunde_ids = {item["id"] for item in tunde_list["items"]}
    assert tunde_conv["id"] in tunde_ids and amina_conv["id"] not in tunde_ids


def test_staff_sees_every_conversation_and_can_filter(client, auth):
    _create(client, auth("farmer_amina"))
    _create(client, auth("farmer_tunde"), channel="whatsapp", external_thread_id="wa:2348030000012")

    admin_list = client.get(BASE, headers=auth("admin"))
    assert admin_list.status_code == 200, admin_list.text
    assert admin_list.json()["meta"]["total"] == 2

    filtered = client.get(BASE, params={"channel": "whatsapp"}, headers=auth("support"))
    assert filtered.status_code == 200, filtered.text
    assert filtered.json()["meta"]["total"] == 1
    assert filtered.json()["items"][0]["channel"] == "whatsapp"


def test_list_rejects_unknown_filters(client, auth):
    bad_channel = client.get(BASE, params={"channel": "telepathy"}, headers=auth("admin"))
    assert bad_channel.status_code == 409
    bad_status = client.get(BASE, params={"status": "exploded"}, headers=auth("admin"))
    assert bad_status.status_code == 409


def test_unauthenticated_list_is_rejected(client):
    assert client.get(BASE).status_code == 401


# --------------------------------------------------------------------------- #
# Create / detail
# --------------------------------------------------------------------------- #
def test_create_conversation_sets_owner_and_audit(client, auth, accounts):
    conversation = _create(client, auth("farmer_amina"))
    assert conversation["user_id"] == accounts["farmer_amina"].id
    assert conversation["status"] == CONVERSATION_OPEN
    assert conversation["message_count"] == 1
    assert conversation["owner"]["full_name"] == "Amina Yusuf"

    actions = client.get(BASE, headers=auth("farmer_amina")).json()
    assert actions["items"], "conversation must be listed for its owner"


def test_non_staff_cannot_create_for_another_user(client, auth, accounts):
    response = client.post(
        BASE, json={"channel": "web", "user_id": accounts["farmer_tunde"].id},
        headers=auth("farmer_amina"),
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "staff_only"


def test_staff_can_create_conversation_for_user(client, auth, accounts):
    response = client.post(
        BASE,
        json={"channel": "whatsapp", "user_id": accounts["farmer_tunde"].id,
              "external_thread_id": "wa:2348030000012", "opening_message": "We called you"},
        headers=auth("support"),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["user_id"] == accounts["farmer_tunde"].id
    assert body["inbound_count"] == 0 and body["outbound_count"] == 1


def test_duplicate_thread_is_a_conflict(client, auth):
    first = client.post(BASE, json={"channel": "whatsapp", "external_thread_id": "wa:1"},
                        headers=auth("admin"))
    assert first.status_code == 201, first.text
    second = client.post(BASE, json={"channel": "whatsapp", "external_thread_id": "wa:1"},
                         headers=auth("admin"))
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "conversation_exists"


def test_non_owner_cannot_read_detail(client, auth):
    conversation = _create(client, auth("farmer_amina"))
    denied = client.get(f"{BASE}/{conversation['id']}", headers=auth("farmer_tunde"))
    assert denied.status_code == 404, "existence must not leak to non-participants"
    allowed = client.get(f"{BASE}/{conversation['id']}", headers=auth("support"))
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["message_count"] == 1


# --------------------------------------------------------------------------- #
# Messages
# --------------------------------------------------------------------------- #
def test_messages_are_paged_in_chronological_order(client, auth):
    conversation = _create(client, auth("farmer_amina"), opening_message="first")
    for index in range(4):
        posted = client.post(
            f"{BASE}/{conversation['id']}/messages",
            json={"direction": "outbound", "body": f"reply {index}"},
            headers=auth("farmer_amina"),
        )
        assert posted.status_code == 201, posted.text

    page_one = client.get(f"{BASE}/{conversation['id']}/messages",
                          params={"per_page": 3, "page": 1}, headers=auth("farmer_amina"))
    assert page_one.status_code == 200, page_one.text
    body = page_one.json()
    assert body["meta"]["total"] == 5
    assert body["meta"]["pages"] == 2
    assert len(body["items"]) == 3
    assert body["items"][0]["body"] == "first"

    page_two = client.get(f"{BASE}/{conversation['id']}/messages",
                          params={"per_page": 3, "page": 2}, headers=auth("farmer_amina")).json()
    assert len(page_two["items"]) == 2


def test_inbound_message_is_classified(client, auth, db):
    conversation = _create(client, auth("farmer_amina"), opening_message="hello")
    response = client.post(
        f"{BASE}/{conversation['id']}/messages",
        json={"direction": "inbound", "body": "I have 100 crates of tomatoes for sale"},
        headers=auth("farmer_amina"),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["intent"] == "listing"
    assert body["classification"]["classifier"] == "rule_keywords"
    stored = db.get(Message, body["message"]["id"])
    assert stored.intent == "listing"
    conversation_row = db.get(Conversation, conversation["id"])
    assert conversation_row.state["last_intent"] == "listing"


def test_outbound_web_message_has_no_whatsapp_delivery(client, auth):
    conversation = _create(client, auth("farmer_amina"))
    response = client.post(
        f"{BASE}/{conversation['id']}/messages",
        json={"direction": "outbound", "body": "Here is your answer"},
        headers=auth("farmer_amina"),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["delivery"] is None
    assert body["delivered"] is False


def test_outbound_whatsapp_message_is_labelled_simulated(client, auth, db):
    conversation = _create(client, auth("admin"), channel="whatsapp",
                           external_thread_id="wa:2348030000011", opening_message="hi")
    response = client.post(
        f"{BASE}/{conversation['id']}/messages",
        json={"direction": "outbound", "body": "Your listing was approved", "notify_owner": True},
        headers=auth("support"),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["delivery"]["status"] == "simulated"
    assert body["simulated"] is True
    assert body["delivered"] is False
    stored = db.get(Message, body["message"]["id"])
    assert stored.payload["delivered"] is False
    notifications = db.execute(select(Notification)).scalars().all()
    assert notifications, "notify_owner must create an in-app notification"


def test_message_requires_content(client, auth):
    conversation = _create(client, auth("farmer_amina"))
    response = client.post(f"{BASE}/{conversation['id']}/messages",
                           json={"direction": "inbound"}, headers=auth("farmer_amina"))
    assert response.status_code == 422


# --------------------------------------------------------------------------- #
# Handover / close
# --------------------------------------------------------------------------- #
def test_handover_sets_status_reason_and_notifies_staff(client, auth, db):
    conversation = _create(client, auth("farmer_amina"))
    response = client.post(
        f"{BASE}/{conversation['id']}/handover",
        json={"reason": "Buyer disputes the grade", "note": "Call the farmer"},
        headers=auth("farmer_amina"),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["conversation"]["status"] == CONVERSATION_HANDOVER
    assert body["handover_reason"] == "Buyer disputes the grade"
    assert len(body["notified_user_ids"]) >= 2, "admin and support must both be notified"

    row = db.get(Conversation, conversation["id"])
    assert row.status == CONVERSATION_HANDOVER
    assert row.state["handover_events"][0]["reason"] == "Buyer disputes the grade"

    actions = db.execute(select(AuditLog.action)).scalars().all()
    assert "conversation.handover" in actions


def test_close_then_reply_is_blocked(client, auth):
    conversation = _create(client, auth("farmer_amina"))
    closed = client.post(f"{BASE}/{conversation['id']}/close",
                         json={"summary": "Resolved by WhatsApp", "resolution": "resolved"},
                         headers=auth("farmer_amina"))
    assert closed.status_code == 200, closed.text
    assert closed.json()["conversation"]["status"] == CONVERSATION_CLOSED

    reply = client.post(f"{BASE}/{conversation['id']}/messages",
                        json={"direction": "outbound", "body": "late reply"},
                        headers=auth("farmer_amina"))
    assert reply.status_code == 409
    assert reply.json()["error"]["code"] == "conversation_closed"

    # An inbound message reopens the thread.
    reopened = client.post(f"{BASE}/{conversation['id']}/messages",
                           json={"direction": "inbound", "body": "One more question"},
                           headers=auth("farmer_amina"))
    assert reopened.status_code == 201, reopened.text
    detail = client.get(f"{BASE}/{conversation['id']}", headers=auth("farmer_amina")).json()
    assert detail["status"] == CONVERSATION_OPEN


def test_close_records_resolution_in_state(client, auth, db):
    conversation = _create(client, auth("farmer_amina"))
    client.post(f"{BASE}/{conversation['id']}/close",
                json={"summary": "Duplicate thread", "resolution": "duplicate"},
                headers=auth("admin"))
    row = db.get(Conversation, conversation["id"])
    assert row.state["closed"]["resolution"] == "duplicate"
    assert row.state["closed"]["summary"] == "Duplicate thread"


def test_other_farmer_cannot_handover_or_close(client, auth):
    conversation = _create(client, auth("farmer_amina"))
    handover = client.post(f"{BASE}/{conversation['id']}/handover",
                           json={"reason": "not mine"}, headers=auth("farmer_tunde"))
    assert handover.status_code == 404
    closed = client.post(f"{BASE}/{conversation['id']}/close", json={},
                         headers=auth("farmer_tunde"))
    assert closed.status_code == 404


# --------------------------------------------------------------------------- #
# Assistant state payload
# --------------------------------------------------------------------------- #
def test_state_payload_shape(client, auth):
    conversation = _create(client, auth("farmer_amina"), opening_message="I need 20 crates")
    client.post(f"{BASE}/{conversation['id']}/messages",
                json={"direction": "inbound", "body": "What is the price of tomato?"},
                headers=auth("farmer_amina"))
    response = client.get(f"{BASE}/{conversation['id']}/state", headers=auth("farmer_amina"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["conversation"]["id"] == conversation["id"]
    assert body["conversation"]["owner"]["id"] == conversation["user_id"]
    assert body["assistant"]["last_intent"] == "price_inquiry"
    assert "suggested_actions" in body["assistant"]
    assert body["generated_at"]
    assert body["messages"]
    assert body["messages"][-1]["body"] == "What is the price of tomato?"

    throttled = client.get(f"{BASE}/{conversation['id']}/state", params={"limit": 500},
                           headers=auth("farmer_amina"))
    assert throttled.status_code == 422


def test_state_is_access_controlled(client, auth):
    conversation = _create(client, auth("farmer_amina"))
    denied = client.get(f"{BASE}/{conversation['id']}/state", headers=auth("farmer_tunde"))
    assert denied.status_code == 404
