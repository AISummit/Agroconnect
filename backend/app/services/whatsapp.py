"""WhatsApp conversation service: identity, intent, AI hand-off and replies.

Responsibilities
----------------
* map a phone number to a platform user (creating a lightweight, *pending* user
  when the sender is unknown - never inventing financial or profile data),
* deduplicate provider deliveries on ``Message.external_message_id``,
* classify intent with a deterministic rule engine (English, Yoruba, Hausa,
  Igbo) so the pipeline works with no LLM configured,
* call the LangGraph orchestrator when it is importable, and degrade to a
  clearly labelled "acknowledged, pending" reply when it is not,
* switch the conversation to ``human_handover`` on handover language,
* apply a per-phone sliding-window rate limit so provider retry storms get a fast
  ``200`` instead of a queue of AI tasks.

Nothing here presents a simulated WhatsApp delivery as a real one: the delivery
result from :mod:`app.services.messaging` is stored on the outbound message and
returned to the caller.
"""
from __future__ import annotations

import logging
import secrets
import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.constants import (
    CHANNEL_WHATSAPP,
    CONVERSATION_CLOSED,
    CONVERSATION_HANDOVER,
    CONVERSATION_OPEN,
    ROLE_ADMIN,
    ROLE_FARMER,
    ROLE_SUPPORT,
)
from app.core.config import settings
from app.core.errors import ValidationFailed
from app.core.ratelimit import SlidingWindow
from app.core.security import hash_password
from app.integrations import whatsapp as wa_integration
from app.models import Conversation, Message, User, utcnow
from app.services import audit, messaging, voice
from app.services.notifications import notify

log = logging.getLogger("agroconnect.whatsapp")

# --------------------------------------------------------------------------- #
# Intent vocabulary
# --------------------------------------------------------------------------- #
INTENT_ONBOARDING = "onboarding"
INTENT_LISTING = "listing"
INTENT_DEMAND = "demand"
INTENT_PRICE = "price_inquiry"
INTENT_ORDER_STATUS = "order_status"
INTENT_DELIVERY = "delivery"
INTENT_GREETING = "greeting"
INTENT_HANDOVER = "handover"
INTENT_GENERAL = "general"

INTENT_LABELS = {
    INTENT_ONBOARDING: "onboarding",
    INTENT_LISTING: "produce listing",
    INTENT_DEMAND: "buyer demand",
    INTENT_PRICE: "price enquiry",
    INTENT_ORDER_STATUS: "order status",
    INTENT_DELIVERY: "delivery/logistics",
    INTENT_GREETING: "greeting",
    INTENT_HANDOVER: "human handover",
    INTENT_GENERAL: "general question",
}

# Ordered by disambiguation priority: the first intent wins a score tie so
# "delivery status of my order" resolves to order_status, not delivery.
INTENT_PRIORITY = (
    INTENT_HANDOVER,
    INTENT_ONBOARDING,
    INTENT_ORDER_STATUS,
    INTENT_LISTING,
    INTENT_DEMAND,
    INTENT_PRICE,
    INTENT_DELIVERY,
    INTENT_GREETING,
)

# keyword -> language for each intent. Phrases are matched as substrings,
# single tokens on word boundaries.
INTENT_KEYWORDS: dict[str, dict[str, tuple[str, ...]]] = {
    INTENT_HANDOVER: {
        "en": ("talk to a human", "talk to someone", "speak to someone", "speak to an agent",
               "real person", "customer care", "customer service", "support agent", "call me",
               "human agent", "manager", "complain", "complaint"),
        "yo": ("soro pelu eniyan", "soro pelu enikan", "pe mi", "oluranlowo", "oluko",
               "eni gidi", "bawon", "e pe mi"),
        "ha": ("magana da mutum", "magana da wakili", "kai min waya", "wakili",
               "mutum na gaske", "kuka", "korafi"),
        "ig": ("gwa mmadu", "kpoo m", "onye oru", "onye nnoo", "mmadu", "akpo m"),
    },
    INTENT_ONBOARDING: {
        "en": ("register", "sign up", "signup", "join", "new here", "how do i start",
               "get started", "create account", "onboard"),
        "yo": ("forukosile", "darapo", "bere", "mo fe darapo", "se akanti"),
        "ha": ("rijista", "shiga", "fara", "yin rijista", "asusu"),
        "ig": ("debanye aha", "banye", "malite", "ime akwukwo", "akauntu"),
    },
    INTENT_ORDER_STATUS: {
        "en": ("order status", "my order", "where is my order", "track my order", "tracking",
               "order number", "reference", "status of", "delivery status", "has it shipped"),
        "yo": ("ipa ti oda mi", "oda mi", "ibo ni oda", "nomba oda", "oda"),
        "ha": ("matsayin oda", "oda na", "ina oda", "lambar oda", "oda"),
        "ig": ("odu m", "ebee ka odu", "nọmba odu", "odu"),
    },
    INTENT_LISTING: {
        "en": ("i have", "i want to sell", "selling", "sell my", "for sale", "listing",
               "i harvested", "harvest ready", "available for sale", "supply"),
        "yo": ("mo fe ta", "mo ni", "n ta", "ta ata", "fun sale", "mo gbe"),
        "ha": ("ina son sayar", "sayar da", "nada", "na da", "sayarwa"),
        "ig": ("achoro ire", "ree", "na ere", "m nwere", "ire ahia"),
    },
    INTENT_DEMAND: {
        "en": ("i need", "i want to buy", "looking for", "buying", "demand", "i am buying",
               "need supply", "procure", "purchase"),
        "yo": ("mo fe ra", "fe ra", "n wa", "nilo", "ra ata"),
        "ha": ("ina son saya", "saya", "neman", "bukata"),
        "ig": ("achoro izu", "choro izu", "zuta", "achoro"),
    },
    INTENT_PRICE: {
        "en": ("price", "how much", "cost", "market price", "rate", "what is the price",
               "current price", "going rate"),
        "yo": ("elo ni", "elomi", "iye", "owo melo", "kini iye"),
        "ha": ("nawa", "farashi", "nawa ne", "kudin"),
        "ig": ("ego ole", "ole", "ego", "kedu ego"),
    },
    INTENT_DELIVERY: {
        "en": ("deliver", "delivery", "transport", "pickup", "pick up", "drop off",
               "truck", "logistics", "haulage", "bring it"),
        "yo": ("gbe wa", "gbe", "oko", "gbe de"),
        "ha": ("kai", "dauko", "jigila", "mota"),
        "ig": ("bu", "butere", "nga", "ugbo ala"),
    },
    INTENT_GREETING: {
        "en": ("hello", "hi", "hey", "good morning", "good afternoon", "good evening",
               "how are you", "greetings"),
        "yo": ("bawo", "eku", "e ku", "pele", "se daada", "mo ki"),
        "ha": ("sannu", "ina kwana", "ina wuni", "yaya", "salam"),
        "ig": ("ndewo", "kedu", "nnoo", "daalu"),
    },
}

_WORD_RE = re.compile(r"[a-z']+")


# --------------------------------------------------------------------------- #
# Rate limiting
# --------------------------------------------------------------------------- #
PHONE_RATE_LIMIT = 20          # inbound messages
PHONE_RATE_WINDOW_SECONDS = 60.0
_phone_limiter = SlidingWindow()


def check_rate_limit(phone: str | None, *, limit: int | None = None,
                     window: float | None = None) -> tuple[bool, int]:
    """Sliding-window limit per phone number (module defaults, overridable)."""
    key = f"whatsapp:{wa_integration.wa_id(phone) or 'unknown'}"
    return _phone_limiter.allow(
        key,
        PHONE_RATE_LIMIT if limit is None else int(limit),
        PHONE_RATE_WINDOW_SECONDS if window is None else float(window),
    )


def reset_rate_limits() -> None:
    """Test helper: clear the in-process sliding window."""
    _phone_limiter._hits.clear()  # noqa: SLF001 - intentional test hook


# --------------------------------------------------------------------------- #
# Intent classification
# --------------------------------------------------------------------------- #
@dataclass
class IntentResult:
    intent: str
    confidence: float
    language: str
    language_confidence: float
    language_method: str = "keyword_rules"
    matched: list[str] = field(default_factory=list)
    scores: dict[str, float] = field(default_factory=dict)

    @property
    def is_handover(self) -> bool:
        return self.intent == INTENT_HANDOVER

    def as_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent,
            "intent_label": INTENT_LABELS.get(self.intent, self.intent),
            "confidence": round(self.confidence, 3),
            "matched_keywords": self.matched[:6],
            "language": self.language,
            "language_confidence": round(self.language_confidence, 3),
            "language_method": self.language_method,
            "classifier": "rule_keywords",
        }


def _match_keywords(folded: str, keywords: tuple[str, ...]) -> list[str]:
    tokens = set(_WORD_RE.findall(folded))
    hits: list[str] = []
    for keyword in keywords:
        if " " in keyword:
            if keyword in folded:
                hits.append(keyword)
        elif keyword in tokens:
            hits.append(keyword)
    return hits


def classify_intent(text: str | None, *, language_hint: str | None = None) -> IntentResult:
    """Deterministic multilingual intent classification (no model required)."""
    raw = (text or "").strip()
    folded = voice.fold_text(raw)  # shared diacritic-insensitive normaliser
    scores: dict[str, float] = {}
    matches: dict[str, list[tuple[str, str]]] = {}
    for intent, per_language in INTENT_KEYWORDS.items():
        hits: list[tuple[str, str]] = []
        for language, keywords in per_language.items():
            hits.extend((language, keyword) for keyword in _match_keywords(folded, keywords))
        score = sum(len(keyword) for _, keyword in hits)
        scores[intent] = float(score)
        matches[intent] = hits

    best_intent = INTENT_GENERAL
    best_score = 0.0
    for intent in INTENT_PRIORITY:
        if scores.get(intent, 0.0) > best_score:
            best_intent, best_score = intent, scores[intent]

    total = sum(scores.values())
    if best_score <= 0:
        guess = voice.detect_language(raw, hint=language_hint)
        return IntentResult(
            intent=INTENT_GENERAL, confidence=0.0, language=guess.language,
            language_confidence=guess.confidence, language_method=guess.method,
            matched=[], scores=scores,
        )

    hits = matches[best_intent]
    per_language: dict[str, int] = {}
    for language, _ in hits:
        per_language[language] = per_language.get(language, 0) + 1
    best_language = max(per_language, key=lambda lang: per_language[lang])
    if len(per_language) > 1 or language_hint in voice.SUPPORTED_LANGUAGES:
        guess = voice.detect_language(raw, hint=language_hint)
        if guess.method == "keyword_rules" and guess.confidence >= 0.5:
            best_language = guess.language
            language_confidence = guess.confidence
            method = guess.method
        else:
            language_confidence = round(per_language[best_language] / max(len(hits), 1), 3)
            method = "keyword_rules"
    else:
        language_confidence = round(per_language[best_language] / max(len(hits), 1), 3)
        method = "keyword_rules"

    return IntentResult(
        intent=best_intent,
        confidence=round(min(1.0, best_score / max(total, 1.0)), 3),
        language=best_language,
        language_confidence=language_confidence,
        language_method=method,
        matched=[keyword for _, keyword in hits],
        scores=scores,
    )


# --------------------------------------------------------------------------- #
# Identity / conversation resolution
# --------------------------------------------------------------------------- #
def thread_id(phone: str) -> str:
    return f"wa:{wa_integration.wa_id(phone) or phone}"


def resolve_user(db: Session, phone: str | None, *, contact_name: str | None = None,
                 create: bool = True) -> tuple[User | None, bool]:
    """Map a WhatsApp number to a user; create a lightweight pending user if new."""
    normalised = wa_integration.normalise_phone(phone)
    if not normalised:
        raise ValidationFailed("A valid phone number is required", code="invalid_phone")
    user = db.execute(select(User).where(User.phone == normalised)).scalar_one_or_none()
    if user is not None:
        return user, False
    if not create:
        return None, False
    user = User(
        phone=normalised,
        email=None,
        # A random password: the account exists for messaging, not for login.
        password_hash=hash_password(secrets.token_urlsafe(24)),
        full_name=(contact_name or f"WhatsApp {normalised}")[:160],
        role=ROLE_FARMER,
        is_verified=False,
        verification_status="pending",
        locale="en",
        preferences={"low_data_mode": False},
        extra={
            "source": "whatsapp",
            "pending_onboarding": True,
            "role_is_placeholder": True,
            "phone_normalised": normalised,
        },
    )
    try:
        with db.begin_nested():
            db.add(user)
            db.flush()
        return user, True
    except IntegrityError:
        # another delivery created the same phone first - use that row
        user = db.execute(select(User).where(User.phone == normalised)).scalar_one_or_none()
        return user, False


def resolve_conversation(db: Session, user: User, phone: str, *,
                         contact_name: str | None = None) -> tuple[Conversation, bool]:
    external_thread = thread_id(phone)
    conversation = db.execute(
        select(Conversation).where(
            Conversation.channel == CHANNEL_WHATSAPP,
            Conversation.external_thread_id == external_thread,
        )
    ).scalar_one_or_none()
    if conversation is not None:
        if conversation.user_id != user.id:
            conversation.user_id = user.id
        return conversation, False
    conversation = Conversation(
        user_id=user.id,
        channel=CHANNEL_WHATSAPP,
        external_id=wa_integration.normalise_phone(phone),
        external_thread_id=external_thread,
        language="en",
        status=CONVERSATION_OPEN,
        state={
            "phone": wa_integration.normalise_phone(phone),
            "contact_name": contact_name,
            "message_count": 0,
            "inbound_count": 0,
            "outbound_count": 0,
            "last_intent": None,
            "handover_requested": False,
            "simulated": wa_integration.mode() != "live",
        },
    )
    try:
        with db.begin_nested():
            db.add(conversation)
            db.flush()
    except IntegrityError:
        conversation = db.execute(
            select(Conversation).where(
                Conversation.channel == CHANNEL_WHATSAPP,
                Conversation.external_thread_id == external_thread,
            )
        ).scalar_one()
    return conversation, True


# --------------------------------------------------------------------------- #
# AI orchestration bridge
# --------------------------------------------------------------------------- #
# The orchestrator owns its own intent vocabulary (app.ai._state.INTENTS); map
# the channel's conversational intents onto it instead of forcing it to change.
AI_INTENT_MAP = {
    INTENT_LISTING: "new_listing",
    INTENT_DEMAND: "match_request",
    INTENT_PRICE: "price_inquiry",
    INTENT_ORDER_STATUS: "general",
    INTENT_DELIVERY: "general",
    INTENT_ONBOARDING: "general",
    INTENT_GREETING: "general",
    INTENT_HANDOVER: "general",
    INTENT_GENERAL: "general",
}


def ai_intent(intent: str | None) -> str:
    return AI_INTENT_MAP.get(intent or INTENT_GENERAL, "general")


def _reply_from_task(task: Any) -> tuple[str | None, dict[str, Any]]:
    """Pull a human-readable reply out of an orchestrator result, if present."""
    result = getattr(task, "result", None)
    meta = {
        "task_id": getattr(task, "task_id", None),
        "status": getattr(task, "status", None),
        "intent": getattr(task, "intent", None),
        "approval_required": getattr(task, "approval_required", None),
    }
    keys = ("reply", "reply_text", "response", "answer", "summary",
            "assistant_message", "message", "text")
    containers: list[dict[str, Any]] = []
    if isinstance(result, dict):
        containers.append(result)
        for nested_key in ("output", "final", "data", "answer"):
            nested = result.get(nested_key)
            if isinstance(nested, dict):
                containers.append(nested)
    for container in containers:
        for key in keys:
            value = container.get(key)
            if isinstance(value, str) and value.strip():
                meta["source_key"] = key
                return value.strip(), meta
    return None, meta


def orchestrate(
    db: Session,
    *,
    user: User,
    message: Message,
    intent: str,
    conversation: Conversation,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Call the LangGraph orchestrator if it is available.

    The import lives inside the function on purpose: the messaging channel must
    keep working (and keep persisting messages) while the AI module is deployed
    independently.
    """
    try:
        from app.ai.orchestrator import run_orchestrated_task  # noqa: PLC0415 - lazy bridge
    except Exception as exc:  # ImportError or a partially deployed module
        return {"available": False, "reply": None, "detail": f"orchestrator_unavailable: {exc}",
                "task_id": None, "status": "unavailable"}

    payload = {
        "user": user,
        "channel": CHANNEL_WHATSAPP,
        "intent": ai_intent(intent),
        "context": {
            "conversation_id": conversation.id,
            "message_id": message.id,
            "phone": conversation.external_id,
            "language": conversation.language,
            "channel": CHANNEL_WHATSAPP,
            **(context or {}),
        },
        "is_demo": bool((conversation.state or {}).get("simulated")) or bool(settings.whatsapp_dry_run),
    }

    last_error: Exception | None = None
    # The orchestrator contract is `message: str`; the persisted Message row is
    # tried second so a future signature that wants the row still works.
    for message_arg in (message.body or "", message):
        try:
            task = run_orchestrated_task(db, message=message_arg, **payload)
        except TypeError as exc:  # signature mismatch - try the text form
            last_error = exc
            continue
        except Exception as exc:  # noqa: BLE001 - degrade, never fail the webhook
            try:
                db.rollback()
            except Exception:  # pragma: no cover - defensive
                pass
            return {"available": False, "reply": None, "detail": f"orchestrator_error: {exc}",
                    "task_id": None, "status": "error"}
        reply, meta = _reply_from_task(task)
        return {"available": True, "reply": reply, "detail": "orchestrator_completed",
                **meta, "error": None}
    return {"available": False, "reply": None,
            "detail": f"orchestrator_signature_mismatch: {last_error}",
            "task_id": None, "status": "unavailable"}


# --------------------------------------------------------------------------- #
# Message handling
# --------------------------------------------------------------------------- #
def _handover_reason(result: IntentResult, text: str | None) -> str:
    matched = ", ".join(result.matched[:3]) or "handover language"
    return f"keyword:{matched}"


def _notify_staff_handover(db: Session, conversation: Conversation, reason: str,
                           actor: User | None = None) -> None:
    staff = db.execute(
        select(User).where(User.role.in_([ROLE_ADMIN, ROLE_SUPPORT]), User.is_active.is_(True))
    ).scalars().all()
    for member in staff:
        notify(
            db,
            user=member,
            title="WhatsApp conversation needs a human",
            body=f"{conversation.external_id or 'Unknown'} asked for a person: {reason}",
            category="support",
            channels=("in_app",),
            template="conversation.handover",
            payload={"conversation_id": conversation.id, "reason": reason},
            dedupe_key=(
                f"handover:{conversation.id}:{member.id}:"
                f"{len((conversation.state or {}).get('handover_events') or [])}"
            ),
        )


def _bump_state(conversation: Conversation, *, direction: str, intent: str | None,
                language: str | None, extra: dict[str, Any] | None = None) -> None:
    state = dict(conversation.state or {})
    state["message_count"] = int(state.get("message_count", 0)) + 1
    key = "inbound_count" if direction == "inbound" else "outbound_count"
    state[key] = int(state.get(key, 0)) + 1
    if intent:
        state["last_intent"] = intent
        state["last_intent_at"] = utcnow().isoformat()
    if language:
        state["last_language"] = language
    if extra:
        state.update(extra)
    state["updated_at"] = utcnow().isoformat()
    conversation.state = state


# Public alias: conversation bookkeeping is shared with the inbox routers.
bump_state = _bump_state


def _compose_fallback_reply(*, user: User, intent: str, language: str, reason: str) -> str:
    name = (user.full_name or "").split(" ")[0] or "there"
    label = INTENT_LABELS.get(intent, intent)
    if reason == "handover":
        return (
            f"Thank you {name}. A member of the AGROCONNECT team will reply to you here shortly."
        )
    lang_note = voice.LANGUAGE_LABELS.get(language, language)
    return (
        f"Thank you {name}. We have saved your {label} message (detected language: {lang_note}). "
        "Our AI assistant is temporarily unavailable, so a member of the team will follow up shortly. "
        "This reply was generated by the platform, not by the AI assistant."
    )


def handle_inbound(
    db: Session,
    *,
    phone: str | None,
    text: str | None = None,
    external_message_id: str | None = None,
    contact_name: str | None = None,
    media_url: str | None = None,
    media_type: str | None = None,
    transcript: str | None = None,
    language_hint: str | None = None,
    transport: str = "webhook",
    simulated: bool = False,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Persist an inbound WhatsApp message, classify it, reply and audit."""
    started = utcnow()
    normalised = wa_integration.normalise_phone(phone)
    if not normalised:
        raise ValidationFailed("A valid WhatsApp phone number is required", code="invalid_phone")

    base: dict[str, Any] = {
        "received": True,
        "duplicate": False,
        "rate_limited": False,
        "simulated": bool(simulated) or wa_integration.mode() != "live",
        "transport": transport,
        "provider_mode": wa_integration.mode(),
        "phone": normalised,
        "external_message_id": external_message_id,
    }

    # 1) dedupe before anything else so a provider retry has no side effects.
    if external_message_id:
        existing = db.execute(
            select(Message).where(Message.external_message_id == external_message_id)
        ).scalar_one_or_none()
        if existing is not None:
            conversation = db.get(Conversation, existing.conversation_id)
            return {
                **base,
                "duplicate": True,
                "conversation_id": existing.conversation_id,
                "message_id": existing.id,
                "conversation_status": conversation.status if conversation else None,
                "reply": None,
                "ai": {"available": None, "detail": "skipped_duplicate"},
            }

    # 2) per-phone rate limit: acknowledge quickly, do not create AI work.
    allowed, retry_after = check_rate_limit(normalised)
    if not allowed:
        return {
            **base,
            "rate_limited": True,
            "retry_after_seconds": retry_after,
            "conversation_id": None,
            "message_id": None,
            "reply": None,
            "ai": {"available": None, "detail": "skipped_rate_limited"},
        }

    # 3) resolve identity + conversation, creating a pending user when unknown.
    user, user_created = resolve_user(db, normalised, contact_name=contact_name)
    assert user is not None  # create=True guarantees a row
    conversation, conversation_created = resolve_conversation(
        db, user, normalised, contact_name=contact_name
    )

    # 4) audio/voice notes: transcribe (or accept a supplied transcript), labelled.
    transcription: str | None = None
    transcription_meta: dict[str, Any] | None = None
    if transcript is None and media_type in {"audio", "voice"} and payload_media_id(payload):
        audio, _info = wa_integration.download_media(payload_media_id(payload))
        if audio:
            result = voice.transcribe(audio, filename="whatsapp-voice.ogg", content_type="audio/ogg",
                                      language=language_hint)
            transcription_meta = result.as_dict()
            transcript = result.text or None
            transcription = result.text or None
    elif transcript is not None:
        result = voice.transcribe(transcript=transcript, language=language_hint)
        transcription_meta = result.as_dict()
        transcription = result.text

    effective_text = (text or transcript or "").strip()

    # 5) classify
    classification = classify_intent(effective_text, language_hint=language_hint)
    if conversation.language != classification.language and classification.confidence > 0:
        conversation.language = classification.language

    # 6) persist the inbound message
    inbound = Message(
        conversation_id=conversation.id,
        direction="inbound",
        channel=CHANNEL_WHATSAPP,
        body=effective_text or None,
        media_url=media_url,
        media_type=media_type,
        transcription=transcription,
        language=classification.language,
        intent=classification.intent,
        external_message_id=external_message_id,
        payload={
            "transport": transport,
            "simulated": base["simulated"],
            "classification": classification.as_dict(),
            "transcription": transcription_meta,
            "source": (payload or {}).get("source", "meta_cloud_api"),
            "raw": payload or {},
        },
    )
    db.add(inbound)
    try:
        db.flush()
    except IntegrityError:
        # concurrent duplicate delivery: the unique index on external_message_id won
        db.rollback()
        existing = db.execute(
            select(Message).where(Message.external_message_id == external_message_id)
        ).scalar_one_or_none()
        return {
            **base,
            "duplicate": True,
            "conversation_id": existing.conversation_id if existing else None,
            "message_id": existing.id if existing else None,
            "reply": None,
            "ai": {"available": None, "detail": "skipped_duplicate_race"},
        }

    handover = classification.is_handover
    handover_reason = _handover_reason(classification, effective_text) if handover else None
    state_extra: dict[str, Any] = {}
    if user_created:
        state_extra["user_created_via"] = "whatsapp"
    if handover:
        state_extra["handover_requested"] = True
        state_extra["handover_events"] = list((conversation.state or {}).get("handover_events", [])) + [{
            "at": utcnow().isoformat(),
            "reason": handover_reason,
            "message_id": inbound.id,
        }]
    _bump_state(conversation, direction="inbound", intent=classification.intent,
                language=classification.language, extra=state_extra)
    conversation.last_message_at = inbound.created_at or utcnow()
    if handover:
        conversation.status = CONVERSATION_HANDOVER
        conversation.handover_reason = handover_reason

    audit.record(
        db,
        action="conversation.handover" if handover else "whatsapp.message_received",
        entity_type="message",
        entity_id=inbound.id,
        actor=None,
        after={
            "conversation_id": conversation.id,
            "phone": normalised,
            "intent": classification.intent,
            "language": classification.language,
            "external_message_id": external_message_id,
            "user_created": user_created,
            "simulated": base["simulated"],
        },
        request_id=(payload or {}).get("request_id"),
    )
    if handover:
        _notify_staff_handover(db, conversation, handover_reason or "handover", actor=user)

    # commit the inbound side first: an AI failure must never lose the message.
    db.commit()

    # 7) AI orchestration (skipped for handover: a human owns the thread now)
    ai_meta: dict[str, Any]
    if handover:
        ai_meta = {"available": True, "detail": "skipped_handover", "reply": None,
                   "task_id": None, "status": "handover"}
        reply_text = _compose_fallback_reply(
            user=user, intent=classification.intent,
            language=classification.language, reason="handover",
        )
        reply_source = "handover_acknowledgement"
    elif not (inbound.body or "").strip():
        ai_meta = {"available": True, "detail": "skipped_empty_message", "reply": None,
                   "task_id": None, "status": "empty"}
        reply_text = _compose_fallback_reply(
            user=user, intent=classification.intent,
            language=classification.language, reason="ai_unavailable",
        )
        reply_source = "fallback_pending"
    else:
        context = {
            "recent_messages": recent_messages(db, conversation.id, limit=6),
            "conversation_state": conversation.state,
            "user": {"id": user.id, "role": user.role, "full_name": user.full_name,
                     "state": user.state, "lga": user.lga, "pending_onboarding": user_created},
            "voice": transcription_meta,
        }
        ai_meta = orchestrate(
            db, user=user, message=inbound, intent=classification.intent,
            conversation=conversation, context=context,
        )
        if ai_meta.get("reply"):
            reply_text = str(ai_meta["reply"])
            reply_source = "ai_orchestrator"
        else:
            reply_text = _compose_fallback_reply(
                user=user, intent=classification.intent,
                language=classification.language, reason="ai_unavailable",
            )
            reply_source = "fallback_pending"

    # 8) deliver through the messaging adapter (dry-run is labelled `simulated`)
    delivery = dict(messaging.send_whatsapp_text(conversation.external_id, reply_text))
    delivered = delivery.get("status") == "sent"

    # 9) persist the outbound message + conversation bookkeeping
    conversation = db.get(Conversation, conversation.id)
    outbound = Message(
        conversation_id=conversation.id,
        direction="outbound",
        channel=CHANNEL_WHATSAPP,
        body=reply_text,
        language=classification.language,
        intent=classification.intent,
        payload={
            "reply_source": reply_source,
            "ai": ai_meta,
            "delivery": delivery,
            "delivered": delivered,
            "simulated": bool(delivery.get("status") == "simulated"),
            "transport": transport,
            "in_reply_to": inbound.id,
        },
    )
    db.add(outbound)
    _bump_state(conversation, direction="outbound", intent=None, language=None)
    conversation.last_message_at = utcnow()
    if conversation.status == CONVERSATION_CLOSED:
        conversation.status = CONVERSATION_OPEN
    db.commit()

    return {
        **base,
        "conversation_id": conversation.id,
        "conversation_status": conversation.status,
        "message_id": inbound.id,
        "outbound_message_id": outbound.id,
        "user_id": user.id,
        "user_created": user_created,
        "conversation_created": conversation_created,
        "classification": classification.as_dict(),
        "intent": classification.intent,
        "language": classification.language,
        "handover": handover,
        "handover_reason": handover_reason,
        "transcription": transcription_meta,
        "ai": {
            "available": ai_meta.get("available"),
            "task_id": ai_meta.get("task_id"),
            "status": ai_meta.get("status"),
            "detail": ai_meta.get("detail"),
            "source_key": ai_meta.get("source_key"),
        },
        "reply": {
            "text": reply_text,
            "source": reply_source,
            "is_ai": reply_source == "ai_orchestrator",
            "delivery": delivery,
            "delivered": delivered,
            "simulated": bool(delivery.get("status") == "simulated"),
        },
        "elapsed_ms": int((utcnow() - started).total_seconds() * 1000),
    }


def payload_media_id(payload: dict[str, Any] | None) -> str | None:
    """Extract a media id from a raw webhook payload (audio/voice notes)."""
    if not payload:
        return None
    candidates = [
        ((payload.get("message") or {}).get("audio") or {}).get("id"),
        ((payload.get("message") or {}).get("voice") or {}).get("id"),
        (payload.get("audio") or {}).get("id") if isinstance(payload.get("audio"), dict) else None,
        payload.get("media_id"),
    ]
    return next((value for value in candidates if value), None)


def recent_messages(db: Session, conversation_id: str, *, limit: int = 10) -> list[dict[str, Any]]:
    rows = db.execute(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc())
        .limit(limit)
    ).scalars().all()
    return [
        {
            "id": row.id,
            "direction": row.direction,
            "body": row.body,
            "intent": row.intent,
            "language": row.language,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in reversed(rows)
    ]


# --------------------------------------------------------------------------- #
# Outbound helpers used by the API layer
# --------------------------------------------------------------------------- #
def send_outbound(
    db: Session,
    *,
    conversation: Conversation,
    body: str | None = None,
    template_name: str | None = None,
    language_code: str = "en",
    components: list[dict[str, Any]] | None = None,
    actor: User | None = None,
) -> dict[str, Any]:
    """Send a staff/agent reply (text or template) and persist it."""
    phone = conversation.external_id
    if template_name:
        delivery = dict(wa_integration.send_template(
            phone, template_name, language_code=language_code, components=components
        ))
        text = body or f"[template:{template_name}]"
    else:
        if not (body or "").strip():
            raise ValidationFailed("Either `body` or `template_name` is required", code="empty_message")
        text = body.strip()
        delivery = dict(messaging.send_whatsapp_text(phone, text))

    message = Message(
        conversation_id=conversation.id,
        direction="outbound",
        channel=conversation.channel,
        body=text,
        payload={
            "reply_source": "staff" if actor else "system",
            "actor_id": actor.id if actor else None,
            "delivery": delivery,
            "delivered": delivery.get("status") == "sent",
            "simulated": bool(delivery.get("status") == "simulated"),
            "template": template_name,
        },
    )
    db.add(message)
    _bump_state(conversation, direction="outbound", intent=None, language=None)
    conversation.last_message_at = utcnow()
    db.flush()
    audit.record(
        db, action="whatsapp.message_sent", entity_type="message", entity_id=message.id,
        actor=actor, after={"conversation_id": conversation.id, "template": template_name,
                            "delivery_status": delivery.get("status")},
    )
    db.commit()
    return {
        "message_id": message.id,
        "conversation_id": conversation.id,
        "text": text,
        "template": template_name,
        "delivery": delivery,
        "delivered": delivery.get("status") == "sent",
        "simulated": bool(delivery.get("status") == "simulated"),
    }


def conversation_context(db: Session, conversation: Conversation, *, limit: int = 10) -> dict[str, Any]:
    """The conversation payload the AI assistant UI renders."""
    messages = recent_messages(db, conversation.id, limit=limit)
    open_handover = conversation.status == CONVERSATION_HANDOVER
    return {
        "conversation": {
            "id": conversation.id,
            "channel": conversation.channel,
            "user_id": conversation.user_id,
            "external_id": conversation.external_id,
            "status": conversation.status,
            "language": conversation.language,
            "handover_reason": conversation.handover_reason,
            "last_message_at": conversation.last_message_at.isoformat() if conversation.last_message_at else None,
            "state": conversation.state or {},
        },
        "messages": messages,
        "assistant": {
            "open_handover": open_handover,
            "last_intent": (conversation.state or {}).get("last_intent"),
            "suggested_actions": _suggested_actions(conversation),
            "provider_mode": wa_integration.mode(),
            "simulated": wa_integration.mode() != "live",
        },
        "generated_at": utcnow().isoformat(),
    }


def _suggested_actions(conversation: Conversation) -> list[str]:
    intent = (conversation.state or {}).get("last_intent")
    if conversation.status == CONVERSATION_HANDOVER:
        return ["reply_as_agent", "close_conversation"]
    if intent in {INTENT_LISTING, INTENT_DEMAND}:
        return ["create_listing_draft", "view_matches", "ask_for_missing_fields"]
    if intent == INTENT_PRICE:
        return ["share_market_price", "view_market_trend"]
    if intent == INTENT_ORDER_STATUS:
        return ["lookup_order", "share_tracking"]
    if intent == INTENT_ONBOARDING:
        return ["send_registration_link", "create_pending_profile"]
    return ["continue_conversation", "handover_to_human"]
