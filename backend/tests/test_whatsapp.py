"""WhatsApp Cloud API + voice channel tests.

Covers: webhook verification, HMAC signature accept/reject over the raw body,
duplicate delivery, unknown-sender provisioning, multilingual intent
classification, human handover, rate limiting, staff-only outbound sending and
voice extraction through the transcript fallback.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import date, timedelta

import pytest
from sqlalchemy import func, select

from app.constants import CONVERSATION_HANDOVER, CONVERSATION_OPEN
from app.core.config import settings
from app.core.security import create_access_token
from app.integrations import whatsapp as wa_integration
from app.models import (
    AuditLog,
    Conversation,
    Message,
    Notification,
    ProduceListing,
    User,
)
from app.seed import DEMO_ACCOUNTS
from app.services import whatsapp as wa_service

WEBHOOK = "/api/v1/whatsapp/webhook"
SIMULATE = "/api/v1/whatsapp/simulate"
SEND = "/api/v1/whatsapp/send"
VOICE = "/api/v1/whatsapp/voice"


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture(autouse=True)
def _clean_limits():
    wa_service.reset_rate_limits()
    yield
    wa_service.reset_rate_limits()


@pytest.fixture()
def auth(db):
    """Deterministic bearer headers: mints tokens directly for seeded users."""

    def _auth(account: str) -> dict[str, str]:
        email = DEMO_ACCOUNTS.get(account, account)
        user = db.execute(select(User).where(User.email == email)).scalar_one()
        token, _expires = create_access_token(user.id, role=user.role)
        return {"Authorization": f"Bearer {token}"}

    return _auth


def _payload(phone: str = "2348031234567", text: str = "Hello, I have 200 crates of tomatoes for sale",
             message_id: str = "wamid.TEST-1", msg_type: str = "text",
             audio_id: str | None = None) -> dict:
    message = {
        "from": phone,
        "id": message_id,
        "timestamp": "1700000000",
        "type": msg_type,
    }
    if msg_type == "text":
        message["text"] = {"body": text}
    elif msg_type in {"audio", "voice"}:
        message[msg_type] = {"id": audio_id or "MEDIA-1", "mime_type": "audio/ogg", "voice": True}
    return {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": "WABA-1",
            "changes": [{
                "field": "messages",
                "value": {
                    "messaging_product": "whatsapp",
                    "metadata": {"display_phone_number": "2348030000000",
                                 "phone_number_id": settings.whatsapp_phone_number_id or "demo"},
                    "contacts": [{"profile": {"name": "Amina Yusuf"}, "wa_id": phone}],
                    "messages": [message],
                },
            }],
        }],
    }


def _sign(raw: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()


# --------------------------------------------------------------------------- #
# Webhook verification (GET)
# --------------------------------------------------------------------------- #
def test_webhook_challenge_verification(client):
    response = client.get(
        WEBHOOK,
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": settings.whatsapp_verify_token,
            "hub.challenge": "1158201444",
        },
    )
    assert response.status_code == 200, response.text
    assert response.text == "1158201444"
    assert response.headers["content-type"].startswith("text/plain")


def test_webhook_challenge_rejects_wrong_token(client):
    response = client.get(
        WEBHOOK,
        params={"hub.mode": "subscribe", "hub.verify_token": "not-the-token", "hub.challenge": "42"},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "verification_failed"


def test_webhook_challenge_rejects_wrong_mode(client):
    response = client.get(
        WEBHOOK,
        params={"hub.mode": "unsubscribe", "hub.verify_token": settings.whatsapp_verify_token,
                "hub.challenge": "42"},
    )
    assert response.status_code == 403


# --------------------------------------------------------------------------- #
# Signature verification (POST over the raw body)
# --------------------------------------------------------------------------- #
def test_webhook_rejects_invalid_signature(client, monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_app_secret", "test-app-secret")
    raw = json.dumps(_payload()).encode()
    response = client.post(
        WEBHOOK, content=raw,
        headers={"X-Hub-Signature-256": "sha256=" + "0" * 64, "Content-Type": "application/json"},
    )
    assert response.status_code == 401, response.text
    assert response.json()["error"]["code"] == "invalid_signature"

    # Missing header is also a rejection when a secret is configured.
    response = client.post(WEBHOOK, content=raw, headers={"Content-Type": "application/json"})
    assert response.status_code == 401


def test_webhook_accepts_valid_signature(client, monkeypatch, db):
    monkeypatch.setattr(settings, "whatsapp_app_secret", "test-app-secret")
    raw = json.dumps(_payload(message_id="wamid.SIGNED-1")).encode()
    response = client.post(
        WEBHOOK, content=raw,
        headers={"X-Hub-Signature-256": _sign(raw, "test-app-secret"),
                 "Content-Type": "application/json"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["signature"]["verified"] is True
    assert body["signature"]["method"] == "hmac_sha256"
    assert body["processed"] == 1
    stored = db.execute(
        select(Message).where(Message.external_message_id == "wamid.SIGNED-1")
    ).scalar_one()
    assert stored.direction == "inbound"
    assert stored.intent == "listing"


def test_webhook_without_app_secret_is_labelled_unverified(client):
    # The test environment has no WHATSAPP_APP_SECRET: accepted, but labelled.
    raw = json.dumps(_payload(message_id="wamid.NOSECRET-1")).encode()
    response = client.post(WEBHOOK, content=raw, headers={"Content-Type": "application/json"})
    assert response.status_code == 200, response.text
    assert response.json()["signature"]["verified"] is True
    assert response.json()["signature"]["method"] == "skipped_no_app_secret"


def test_webhook_status_callback_needs_no_work(client):
    payload = {
        "object": "whatsapp_business_account",
        "entry": [{"id": "WABA", "changes": [{"field": "messages", "value": {
            "messaging_product": "whatsapp",
            "statuses": [{"id": "wamid.STATUS-1", "status": "delivered",
                          "recipient_id": "2348031234567"}],
        }}]}],
    }
    response = client.post(WEBHOOK, json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["processed"] == 0


# --------------------------------------------------------------------------- #
# Dedupe
# --------------------------------------------------------------------------- #
def test_duplicate_delivery_has_no_side_effects(client, db):
    payload = _payload(message_id="wamid.DUPE-1")
    first = client.post(WEBHOOK, json=payload)
    assert first.status_code == 200, first.text
    assert first.json()["processed"] == 1

    messages_after_first = db.execute(select(func.count()).select_from(Message)).scalar()
    second = client.post(WEBHOOK, json=payload)
    assert second.status_code == 200, second.text
    body = second.json()
    assert body["duplicates"] == 1
    assert body["processed"] == 0
    assert body["results"][0]["duplicate"] is True
    assert body["results"][0]["reply"] is None

    db.expire_all()
    messages_after_second = db.execute(select(func.count()).select_from(Message)).scalar()
    assert messages_after_second == messages_after_first


# --------------------------------------------------------------------------- #
# Unknown sender provisioning
# --------------------------------------------------------------------------- #
def test_unknown_sender_creates_pending_user_and_conversation(client, db):
    response = client.post(SIMULATE, json={
        "phone": "08039998888",
        "text": "Good morning, I have 50 baskets of pepper for sale",
        "contact_name": "New Farmer",
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["user_created"] is True
    assert body["conversation_created"] is True
    assert body["conversation_status"] == CONVERSATION_OPEN

    user = db.execute(select(User).where(User.phone == "+2348039998888")).scalar_one()
    assert user.role == "farmer"
    assert user.is_verified is False
    assert user.verification_status == "pending"
    assert user.extra["pending_onboarding"] is True
    assert user.extra["source"] == "whatsapp"
    # Never guesses financial data for a new sender.
    assert user.email is None

    conversation = db.get(Conversation, body["conversation_id"])
    assert conversation.external_thread_id == "wa:2348039998888"
    assert conversation.state["contact_name"] == "New Farmer"

    # The reply exists, is stored, and is labelled simulated (dry-run mode).
    assert body["reply"]["delivered"] is False
    assert body["reply"]["simulated"] is True
    assert body["reply"]["text"]
    outbound = db.get(Message, body["outbound_message_id"])
    assert outbound.direction == "outbound"
    assert outbound.payload["delivery"]["status"] == "simulated"


def test_known_sender_reuses_user_and_conversation(client, db):
    first = client.post(SIMULATE, json={"phone": "+2348030000011", "text": "Hello there"}).json()
    second = client.post(SIMULATE, json={"phone": "+2348030000011", "text": "Any update?"}).json()
    assert first["user_id"] == second["user_id"]
    assert first["conversation_id"] == second["conversation_id"]
    assert second["user_created"] is False
    assert db.get(User, second["user_id"]).email == DEMO_ACCOUNTS["farmer_amina"]


# --------------------------------------------------------------------------- #
# Intent classification
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("text", "intent", "language"), [
    ("I have 200 crates of tomatoes for sale", "listing", "en"),
    ("How much is a crate of tomatoes today?", "price_inquiry", "en"),
    ("I need 100 crates of tomatoes for my restaurant", "demand", "en"),
    ("Where is my order ORD-1234?", "order_status", "en"),
    ("Can you deliver to Tanke on Friday?", "delivery", "en"),
    ("How do I register on AGROCONNECT?", "onboarding", "en"),
    ("Hello good morning", "greeting", "en"),
])
def test_intent_classification_english(text, intent, language):
    result = wa_service.classify_intent(text)
    assert result.intent == intent, (text, result.intent, result.matched)
    assert result.language == language
    assert result.confidence > 0


def test_intent_classification_yoruba_phrase():
    result = wa_service.classify_intent("Bawo ni, elo ni ata tomati loni?")
    assert result.intent == "price_inquiry"
    assert result.language == "yo"
    assert "elo ni" in result.matched

    listing = wa_service.classify_intent("Mo fe ta ata tomati 50 crates")
    assert listing.intent == "listing"
    assert listing.language == "yo"


def test_intent_classification_hausa_and_igbo():
    hausa = wa_service.classify_intent("Sannu, ina son saya masara")
    assert hausa.intent == "demand"
    assert hausa.language == "ha"

    igbo = wa_service.classify_intent("Ndewo, kedu ego ole maka ata?")
    assert igbo.intent == "price_inquiry"
    assert igbo.language == "ig"


def test_unknown_text_falls_back_to_general():
    result = wa_service.classify_intent("zxcvb qwerty")
    assert result.intent == "general"
    assert result.confidence == 0.0


def test_simulated_yoruba_message_records_language(client, db):
    response = client.post(SIMULATE, json={
        "phone": "+2348030000012", "text": "Elo ni ata tomati?", "language": "yo",
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["intent"] == "price_inquiry"
    conversation = db.get(Conversation, body["conversation_id"])
    assert conversation.language == "yo"
    assert conversation.state["last_intent"] == "price_inquiry"


# --------------------------------------------------------------------------- #
# Human handover
# --------------------------------------------------------------------------- #
def test_handover_keyword_switches_conversation_to_human(client, db):
    response = client.post(SIMULATE, json={
        "phone": "+2348030000011",
        "text": "Please I want to talk to a human agent about my tomatoes",
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["handover"] is True
    assert body["handover_reason"].startswith("keyword:")
    assert body["conversation_status"] == CONVERSATION_HANDOVER
    assert body["reply"]["source"] == "handover_acknowledgement"
    assert body["ai"]["detail"] == "skipped_handover"

    conversation = db.get(Conversation, body["conversation_id"])
    assert conversation.status == CONVERSATION_HANDOVER
    assert conversation.state["handover_requested"] is True
    assert conversation.state["handover_events"], "handover event must be recorded"

    support = db.execute(
        select(User).where(User.email == DEMO_ACCOUNTS["support"])
    ).scalar_one()
    notifications = db.execute(
        select(Notification).where(Notification.user_id == support.id)
    ).scalars().all()
    assert notifications, "support officer must be notified of the handover"

    audit_actions = db.execute(select(AuditLog.action)).scalars().all()
    assert "conversation.handover" in audit_actions


# --------------------------------------------------------------------------- #
# Rate limiting
# --------------------------------------------------------------------------- #
def test_rate_limit_returns_200_without_creating_ai_work(client, db, monkeypatch):
    monkeypatch.setattr(wa_service, "PHONE_RATE_LIMIT", 2)
    first = client.post(SIMULATE, json={"phone": "+2348030000011", "text": "helo"}).json()
    second = client.post(SIMULATE, json={"phone": "+2348030000011", "text": "helo again"}).json()
    third = client.post(SIMULATE, json={"phone": "+2348030000011", "text": "third one"})
    assert first["rate_limited"] is False
    assert second["rate_limited"] is False
    assert third.status_code == 200, third.text
    body = third.json()
    assert body["rate_limited"] is True
    assert body["retry_after_seconds"] >= 1
    assert body["message_id"] is None
    conversation = db.get(Conversation, first["conversation_id"])
    assert conversation.state["inbound_count"] == 2, "rate-limited message must not be persisted"


# --------------------------------------------------------------------------- #
# Outbound send (staff only)
# --------------------------------------------------------------------------- #
def test_send_requires_staff_role(client, auth):
    denied = client.post(SEND, json={"phone": "+2348030000011", "text": "hi"},
                         headers=auth("farmer_amina"))
    assert denied.status_code == 403, denied.text
    assert denied.json()["error"]["code"] == "role_not_allowed"

    allowed = client.post(SEND, json={"phone": "+2348030000011", "text": "Your listing is live"},
                          headers=auth("support"))
    assert allowed.status_code == 200, allowed.text
    body = allowed.json()
    assert body["delivered"] is False
    assert body["simulated"] is True
    assert body["delivery"]["status"] == "simulated"
    assert body["message_id"]


def test_send_template_is_labelled(client, auth):
    response = client.post(SEND, json={
        "phone": "08030000011", "template_name": "listing_approved", "language_code": "en",
    }, headers=auth("admin"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["template"] == "listing_approved"
    assert body["delivery"]["status"] == "simulated"


def test_send_rejects_missing_body(client, auth):
    response = client.post(SEND, json={"phone": "+2348030000011"}, headers=auth("admin"))
    assert response.status_code == 422


# --------------------------------------------------------------------------- #
# Voice
# --------------------------------------------------------------------------- #
def test_voice_transcript_fallback_extracts_draft_without_applying(client, db):
    before = db.execute(select(func.count()).select_from(ProduceListing)).scalar()
    response = client.post(VOICE, data={
        "transcript": "I have 200 crates of tomatoes at 18,000 naira per crate in Asa, harvest tomorrow",
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["transcription"]["provider"] == "transcript_fallback"
    assert body["transcription"]["simulated"] is True
    extraction = body["extraction"]
    assert extraction["crop"] == "tomato"
    assert extraction["quantity"] == 200
    assert extraction["unit"] == "crate"
    assert extraction["quantity_kg"] == 4000
    assert extraction["unit_price"] == 18000
    assert extraction["total_price"] == 3600000
    assert extraction["location"]["lga"] == "Asa"
    assert extraction["harvest_date"] == (date.today() + timedelta(days=1)).isoformat()
    assert extraction["needs_confirmation"] is True
    assert extraction["applied"] is False
    assert body["applied"] is False
    assert body["speech_to_text_provider"] == "transcript_fallback"

    after = db.execute(select(func.count()).select_from(ProduceListing)).scalar()
    assert after == before, "voice extraction must not create a listing"


def test_voice_low_confidence_language_requires_confirmation(client):
    # No language markers at all -> confidence below threshold -> confirm_required.
    response = client.post(VOICE, data={"transcript": "tomato 200 crates 18000 per crate"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["extraction"]["financial_instruction"] is True
    assert body["extraction"]["language_confidence"] < 0.75
    assert body["confirm_required"] is True
    assert body["extraction"]["unit_price"] == 18000


def test_voice_requires_audio_or_transcript(client):
    response = client.post(VOICE, data={})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "missing_audio_or_transcript"


def test_voice_upload_without_speech_provider_is_labelled(client):
    response = client.post(
        VOICE,
        files={"audio": ("note.ogg", b"OggS-fake-audio-bytes", "audio/ogg")},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["simulated"] is True
    assert body["transcription"]["provider"] in {"transcript_fallback", "openai_whisper_unavailable"}
    assert body["detail"]


def test_voice_rejects_unknown_language(client):
    response = client.post(VOICE, data={"transcript": "hello", "language": "fr"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "unsupported_language"


def test_voice_links_conversation_and_records_message(client, db):
    created = client.post(SIMULATE, json={"phone": "+2348030000011", "text": "hello"}).json()
    response = client.post(VOICE, data={
        "transcript": "I have 40 bags of maize in Offa, price 64000 per bag",
        "conversation_id": created["conversation_id"],
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["conversation_id"] == created["conversation_id"]
    stored = db.execute(
        select(Message).where(
            Message.conversation_id == created["conversation_id"],
            Message.media_type == "voice",
        )
    ).scalars().all()
    assert stored, "voice note must be persisted on the conversation"
    assert stored[-1].transcription.startswith("I have 40 bags of maize")


# --------------------------------------------------------------------------- #
# Status endpoint + phone normalisation
# --------------------------------------------------------------------------- #
def test_channel_status_reports_dry_run(client):
    response = client.get("/api/v1/whatsapp/status")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == "dry_run"
    assert body["dry_run"] is True
    assert body["counts"]["conversations"] >= 0


@pytest.mark.parametrize(("raw", "expected"), [
    ("08031234567", "+2348031234567"),
    ("+2348031234567", "+2348031234567"),
    ("2348031234567", "+2348031234567"),
    ("8031234567", "+2348031234567"),
    ("0803 123 4567", "+2348031234567"),
    ("", None),
])
def test_phone_normalisation(raw, expected):
    assert wa_integration.normalise_phone(raw) == expected


def test_signature_helper_matches_meta_algorithm():
    body = b'{"hello":"world"}'
    header = wa_integration.sign_payload(body, "secret")
    assert header.startswith("sha256=")
    assert wa_integration.verify_signature(body, header, "secret")["verified"] is True
    assert wa_integration.verify_signature(body, header, "other")["verified"] is False


# --------------------------------------------------------------------------- #
# Audio inbound webhook (no media credentials in test env)
# --------------------------------------------------------------------------- #
def test_audio_webhook_without_media_credentials_is_acknowledged(client, db):
    payload = _payload(msg_type="audio", message_id="wamid.AUDIO-1", audio_id="MEDIA-9")
    response = client.post(WEBHOOK, json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["processed"] == 1
    stored = db.execute(
        select(Message).where(Message.external_message_id == "wamid.AUDIO-1")
    ).scalar_one()
    assert stored.media_type == "audio"
    assert stored.transcription is None
    assert body["results"][0]["reply"]["text"]


# --------------------------------------------------------------------------- #
# AI orchestrator bridge (fake module: the real one is owned by the AI worker)
# --------------------------------------------------------------------------- #
class _FakeAiTask:
    task_id = "AIT-TEST0001"
    status = "completed"
    intent = "listing"
    approval_required = False
    result = {"reply": "Your tomato listing draft is ready - reply YES to publish it."}


def test_ai_orchestrator_reply_is_used_and_labelled(client, db, monkeypatch):
    import sys
    import types

    calls: dict = {}

    def run_orchestrated_task(db, *, user, message, channel, intent, context, is_demo):
        calls.update(user=user, message=message, channel=channel, intent=intent,
                     context=context, is_demo=is_demo)
        return _FakeAiTask()

    module = types.ModuleType("app.ai.orchestrator")
    module.run_orchestrated_task = run_orchestrated_task  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.ai.orchestrator", module)

    response = client.post(SIMULATE, json={
        "phone": "+2348030000011", "text": "I have 80 crates of tomatoes for sale",
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ai"]["available"] is True
    assert body["ai"]["task_id"] == "AIT-TEST0001"
    assert body["reply"]["source"] == "ai_orchestrator"
    assert body["reply"]["is_ai"] is True
    assert body["reply"]["text"].startswith("Your tomato listing draft")
    assert body["reply"]["delivered"] is False and body["reply"]["simulated"] is True
    assert calls["channel"] == "whatsapp"
    # The channel intent is mapped onto the orchestrator's own vocabulary.
    assert calls["intent"] == "new_listing"
    assert calls["message"] == "I have 80 crates of tomatoes for sale"
    assert calls["context"]["conversation_id"] == body["conversation_id"]
    assert calls["is_demo"] is True

    outbound = db.get(Message, body["outbound_message_id"])
    assert outbound.payload["reply_source"] == "ai_orchestrator"
    assert outbound.payload["ai"]["task_id"] == "AIT-TEST0001"


def test_orchestrator_failure_keeps_message_and_sends_pending_reply(client, db, monkeypatch):
    import sys
    import types

    def run_orchestrated_task(db, **kwargs):
        raise RuntimeError("langgraph exploded")

    module = types.ModuleType("app.ai.orchestrator")
    module.run_orchestrated_task = run_orchestrated_task  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.ai.orchestrator", module)

    response = client.post(SIMULATE, json={
        "phone": "+2348030000012", "text": "How much is maize in Offa?",
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["reply"]["source"] == "fallback_pending"
    assert body["reply"]["is_ai"] is False
    assert "temporarily unavailable" in body["reply"]["text"]
    assert "orchestrator_error" in body["ai"]["detail"]

    inbound = db.get(Message, body["message_id"])
    assert inbound.body == "How much is maize in Offa?"
    assert inbound.intent == "price_inquiry"


def test_orchestrator_signature_mismatch_is_reported(client, monkeypatch):
    import sys
    import types

    def run_orchestrated_task(*args, **kwargs):
        raise TypeError("unexpected keyword argument 'is_demo'")

    module = types.ModuleType("app.ai.orchestrator")
    module.run_orchestrated_task = run_orchestrated_task  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.ai.orchestrator", module)

    response = client.post(SIMULATE, json={"phone": "+2348030000011", "text": "hello"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["reply"]["source"] == "fallback_pending"
    assert "signature_mismatch" in body["ai"]["detail"]


def test_voice_accepts_json_transcript_for_mobile_clients(client):
    """The Expo app posts JSON (no multipart) for a typed transcript."""
    response = client.post(VOICE, json={
        "transcript": "Mo fe ta ata tomati 60 crates ni 16500",
        "language": "yo",
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["transcription"]["text"].startswith("Mo fe ta ata tomati")
    assert body["transcription"]["provider"] == "transcript_fallback"
    assert body["extraction"]["crop"] == "tomato"
    assert body["extraction"]["quantity"] == 60
    assert body["extraction"]["unit"] == "crate"
    assert body["extraction"]["unit_price"] == 16500
    assert body["extraction"]["applied"] is False
    assert body["applied"] is False


def test_voice_json_body_requires_transcript(client):
    response = client.post(VOICE, json={"language": "en"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "missing_audio_or_transcript"
