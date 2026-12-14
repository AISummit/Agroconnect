"""WhatsApp Cloud API router: webhook, outbound send, simulation and voice.

The webhook reads the **raw** request body because the Meta signature is an
HMAC over the exact bytes received; a JSON round-trip would break it.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.constants import (
    CHANNEL_WHATSAPP,
    ROLE_ADMIN,
    ROLE_COOPERATIVE_MANAGER,
    ROLE_SUPPORT,
)
from app.core.config import settings
from app.core.db import get_db
from app.core.deps import client_meta, get_optional_user, require_roles
from app.core.errors import (
    AuthenticationError,
    NotFoundError,
    PermissionDenied,
    ValidationFailed,
)
from app.integrations import whatsapp as wa_integration
from app.models import Conversation, User
from app.schemas.whatsapp import (
    VoiceResponse,
    WebhookAck,
    WhatsAppSendRequest,
    WhatsAppSendResponse,
    WhatsAppSimulateRequest,
    WhatsAppWebhookPayload,
)
from app.services import audit, voice
from app.services import whatsapp as wa_service

log = logging.getLogger("agroconnect.api.whatsapp")

router = APIRouter()

OUTBOUND_ROLES = (ROLE_ADMIN, ROLE_SUPPORT, ROLE_COOPERATIVE_MANAGER)


# --------------------------------------------------------------------------- #
# Webhook verification (Meta subscribes with GET)
# --------------------------------------------------------------------------- #
@router.get(
    "/webhook",
    summary="WhatsApp webhook verification challenge",
    response_class=PlainTextResponse,
    responses={200: {"content": {"text/plain": {"schema": {"type": "string"}}}}},
)
def verify_webhook(
    mode: str | None = Query(default=None, alias="hub.mode"),
    token: str | None = Query(default=None, alias="hub.verify_token"),
    challenge: str | None = Query(default=None, alias="hub.challenge"),
) -> PlainTextResponse:
    if mode != "subscribe":
        raise PermissionDenied(
            "hub.mode must be 'subscribe'", code="verification_failed",
            details={"mode": mode},
        )
    if not settings.whatsapp_verify_token or token != settings.whatsapp_verify_token:
        raise PermissionDenied(
            "hub.verify_token does not match WHATSAPP_VERIFY_TOKEN",
            code="verification_failed",
        )
    if challenge is None:
        raise ValidationFailed("hub.challenge is required", code="missing_challenge")
    return PlainTextResponse(content=str(challenge))


# --------------------------------------------------------------------------- #
# Inbound webhook (Meta POSTs here)
# --------------------------------------------------------------------------- #
@router.post(
    "/webhook",
    response_model=WebhookAck,
    summary="Receive WhatsApp Cloud API events (signature-verified, deduplicated)",
)
async def receive_webhook(request: Request, db: Session = Depends(get_db)) -> WebhookAck:
    raw_body = await request.body()
    signature = wa_integration.verify_signature(
        raw_body, request.headers.get("x-hub-signature-256")
    )
    if not signature["verified"]:
        raise AuthenticationError(
            "X-Hub-Signature-256 verification failed",
            code="invalid_signature",
            details=signature,
        )

    try:
        payload = WhatsAppWebhookPayload.model_validate_json(raw_body or b"{}")
    except Exception as exc:
        raise ValidationFailed(f"Malformed WhatsApp payload: {exc}", code="invalid_payload") from exc

    meta = client_meta(request)
    ack = WebhookAck(
        object=payload.object,
        signature=signature,
        simulated=wa_integration.mode() != "live",
        provider_mode=wa_integration.mode(),
    )

    for message, value, contact_name in payload.iter_messages():
        text, media_type, media_id = _message_content(message)
        message_payload: dict[str, Any] = {
            "source": "meta_cloud_api",
            "request_id": meta.request_id,
            "metadata": (value.metadata if value else None) or {},
            "message": message.model_dump(by_alias=True, exclude_none=True),
            "media_id": media_id,
        }
        result = wa_service.handle_inbound(
            db,
            phone=message.from_,
            text=text,
            external_message_id=message.id,
            contact_name=contact_name,
            media_type=media_type,
            transcript=None,
            transport="webhook",
            simulated=wa_integration.mode() != "live",
            payload=message_payload,
        )
        result["message_type"] = message.type
        ack.results.append(result)
        ack.processed += 0 if result.get("duplicate") else 1
        ack.duplicates += 1 if result.get("duplicate") else 0
        ack.rate_limited += 1 if result.get("rate_limited") else 0

    # Status-only callbacks (sent/delivered/read) need a 200 but no work.
    if not ack.results and payload.entry:
        ack.processed = 0
    return ack


def _message_content(message: Any) -> tuple[str | None, str | None, str | None]:
    """Map a Cloud API message to (text, media_type, media_id)."""
    msg_type = (message.type or "").lower()
    if msg_type == "text":
        return (message.text.body if message.text else None), "text", None
    if msg_type in {"audio", "voice"}:
        media = message.audio or message.voice
        return (media.caption if media else None), msg_type, (media.id if media else None)
    if msg_type == "image":
        return (message.image.caption if message.image else None), "image", (
            message.image.id if message.image else None
        )
    if msg_type == "document":
        return (message.document.caption if message.document else None), "document", (
            message.document.id if message.document else None
        )
    if msg_type == "button":
        button = message.button or {}
        return (button.get("text") or button.get("payload")), "button", None
    if msg_type == "interactive":
        interactive = message.interactive
        if interactive and interactive.button_reply:
            return interactive.button_reply.get("title"), "interactive", None
        if interactive and interactive.list_reply:
            return interactive.list_reply.get("title"), "interactive", None
        return None, "interactive", None
    return None, msg_type or None, None


# --------------------------------------------------------------------------- #
# Outbound
# --------------------------------------------------------------------------- #
@router.post(
    "/send",
    response_model=WhatsAppSendResponse,
    summary="Send an outbound WhatsApp text or template message (staff/agent)",
)
def send_message(
    body: WhatsAppSendRequest,
    request: Request,
    user: User = Depends(require_roles(*OUTBOUND_ROLES)),
    db: Session = Depends(get_db),
) -> WhatsAppSendResponse:
    conversation = _conversation_for_send(db, body)
    result = wa_service.send_outbound(
        db,
        conversation=conversation,
        body=body.text,
        template_name=body.template_name,
        language_code=body.language_code,
        components=body.components,
        actor=user,
    )
    meta = client_meta(request)
    audit.record(
        db, action="whatsapp.send_requested", entity_type="conversation",
        entity_id=conversation.id, actor=user,
        after={"template": body.template_name, "delivery": result["delivery"]},
        ip_address=meta.ip, user_agent=meta.user_agent, request_id=meta.request_id,
    )
    db.commit()
    return WhatsAppSendResponse(
        message_id=result["message_id"],
        conversation_id=conversation.id,
        phone=conversation.external_id,
        text=result["text"],
        template=result["template"],
        delivery=result["delivery"],
        delivered=result["delivered"],
        simulated=result["simulated"],
    )


def _conversation_for_send(db: Session, body: WhatsAppSendRequest) -> Conversation:
    if body.conversation_id:
        conversation = db.get(Conversation, body.conversation_id)
        if conversation is None:
            raise NotFoundError("Conversation not found", code="conversation_not_found")
        if not conversation.external_id and body.phone:
            conversation.external_id = wa_integration.normalise_phone(body.phone)
        if not conversation.external_id:
            raise ValidationFailed(
                "Conversation has no WhatsApp phone number", code="missing_phone"
            )
        return conversation
    phone = wa_integration.normalise_phone(body.phone)
    if not phone:
        raise ValidationFailed("A valid phone number is required", code="invalid_phone")
    conversation = db.execute(
        select(Conversation).where(
            Conversation.channel == CHANNEL_WHATSAPP,
            Conversation.external_thread_id == wa_service.thread_id(phone),
        )
    ).scalar_one_or_none()
    if conversation is None:
        owner, _created = wa_service.resolve_user(db, phone)
        conversation, _ = wa_service.resolve_conversation(db, owner, phone)
    return conversation


# --------------------------------------------------------------------------- #
# Dry-run inbound simulation
# --------------------------------------------------------------------------- #
@router.post(
    "/simulate",
    summary="Inject an inbound WhatsApp message without Meta credentials (labelled dry-run)",
)
def simulate_inbound(
    body: WhatsAppSimulateRequest,
    user: User | None = Depends(get_optional_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    result = wa_service.handle_inbound(
        db,
        phone=body.phone,
        text=body.text,
        external_message_id=body.external_message_id,
        contact_name=body.contact_name,
        transcript=body.transcript,
        media_type=body.media_type,
        language_hint=body.language,
        transport="simulate",
        simulated=True,
        payload={
            "source": "simulate_endpoint",
            "requested_by": user.id if user else None,
        },
    )
    result["simulated"] = True
    result["provider_mode"] = "dry_run"
    result["detail"] = (
        "Simulated inbound message. No WhatsApp Cloud API call was made and no delivery "
        "is claimed; the reply is stored and labelled simulated."
    )
    return result


# --------------------------------------------------------------------------- #
# Voice capture
# --------------------------------------------------------------------------- #
@router.post(
    "/voice",
    response_model=VoiceResponse,
    summary="Transcribe a voice note (or transcript) and extract a structured draft",
)
async def voice_capture(
    request: Request,
    audio: UploadFile | None = File(default=None),
    transcript: str | None = Form(default=None),
    language: str | None = Form(default=None),
    crop_hint: str | None = Form(default=None),
    conversation_id: str | None = Form(default=None),
    phone: str | None = Form(default=None),
    user: User | None = Depends(get_optional_user),
    db: Session = Depends(get_db),
) -> VoiceResponse:
    # Two content types are supported on purpose: multipart/form-data for a real
    # audio upload, and application/json for a supplied transcript (mobile clients
    # and IVR bridges send JSON).
    json_body: dict[str, Any] = {}
    if (request.headers.get("content-type") or "").split(";")[0].strip() == "application/json":
        try:
            parsed = await request.json()
            json_body = parsed if isinstance(parsed, dict) else {}
        except Exception as exc:
            raise ValidationFailed(f"Malformed JSON body: {exc}", code="invalid_payload") from exc
        transcript = transcript or (json_body.get("transcript") if isinstance(json_body.get("transcript"), str) else None)
        language = language or (json_body.get("language") if isinstance(json_body.get("language"), str) else None)
        crop_hint = crop_hint or (json_body.get("crop_hint") if isinstance(json_body.get("crop_hint"), str) else None)
        conversation_id = conversation_id or (
            json_body.get("conversation_id") if isinstance(json_body.get("conversation_id"), str) else None
        )
        phone = phone or (json_body.get("phone") if isinstance(json_body.get("phone"), str) else None)

    raw_audio: bytes | None = None
    content_type: str | None = None
    filename = "voice-note.m4a"
    if audio is not None:
        content_type = (audio.content_type or "").lower()
        if content_type and not content_type.startswith("audio/"):
            raise ValidationFailed(
                f"Unsupported audio type '{content_type}'", code="unsupported_audio_type"
            )
        raw_audio = await audio.read()
        if not raw_audio:
            raise ValidationFailed("Uploaded audio file is empty", code="empty_audio")
        if len(raw_audio) > settings.max_upload_bytes:
            raise ValidationFailed(
                f"Audio exceeds {settings.max_upload_bytes // (1024 * 1024)}MB limit",
                code="audio_too_large",
            )
        filename = audio.filename or filename
    if raw_audio is None and not (transcript or "").strip():
        raise ValidationFailed(
            "Provide an `audio` file or a `transcript` field", code="missing_audio_or_transcript"
        )
    if language and language not in voice.SUPPORTED_LANGUAGES:
        raise ValidationFailed(
            f"language must be one of {list(voice.SUPPORTED_LANGUAGES)}", code="unsupported_language"
        )

    transcription = voice.transcribe(
        raw_audio, transcript=transcript, filename=filename,
        content_type=content_type, language=language,
    )
    extraction = voice.extract_instruction(
        transcription.text, language=language or transcription.language, crop_hint=crop_hint
    )
    intent = wa_service.classify_intent(transcription.text, language_hint=language)

    linked_conversation: Conversation | None = None
    if conversation_id:
        linked_conversation = db.get(Conversation, conversation_id)
        if linked_conversation is None:
            raise NotFoundError("Conversation not found", code="conversation_not_found")
        if user is not None and not _can_access(user, linked_conversation):
            raise PermissionDenied("You cannot access this conversation", code="conversation_forbidden")
    elif phone:
        owner, _created = wa_service.resolve_user(db, phone)
        linked_conversation, _ = wa_service.resolve_conversation(db, owner, phone)

    if linked_conversation is not None:
        from app.models import Message, utcnow

        inbound = Message(
            conversation_id=linked_conversation.id,
            direction="inbound",
            channel=linked_conversation.channel,
            body=transcription.text or None,
            media_type="voice",
            transcription=transcription.text or None,
            language=extraction.get("language"),
            intent=intent.intent,
            payload={
                "transport": "voice_upload",
                "transcription": transcription.as_dict(),
                "extraction": extraction,
                "simulated": transcription.simulated,
            },
        )
        db.add(inbound)
        wa_service.bump_state(
            linked_conversation, direction="inbound", intent=intent.intent,
            language=extraction.get("language"),
            extra={"last_voice_extraction": {
                "crop": extraction.get("crop"),
                "quantity": extraction.get("quantity"),
                "unit": extraction.get("unit"),
                "unit_price": extraction.get("unit_price"),
                "confirm_required": extraction.get("confirm_required"),
            }},
        )
        linked_conversation.last_message_at = utcnow()
        db.flush()
        audit.record(
            db, action="whatsapp.voice_captured", entity_type="message", entity_id=inbound.id,
            actor=user,
            after={"conversation_id": linked_conversation.id,
                   "transcription_provider": transcription.provider,
                   "confirm_required": extraction.get("confirm_required")},
            request_id=getattr(request.state, "request_id", None),
        )
        db.commit()

    tts = voice.text_to_speech(
        extraction.get("text") or transcription.text, language=extraction.get("language")
    )
    return VoiceResponse(
        transcription=transcription.as_dict(),  # type: ignore[arg-type]
        extraction=extraction,  # type: ignore[arg-type]
        language=extraction.get("language"),
        language_confidence=extraction.get("language_confidence"),
        needs_confirmation=bool(extraction.get("needs_confirmation", True)),
        confirm_required=bool(extraction.get("confirm_required", False)),
        intent=intent.intent,
        speech_to_text_provider=transcription.provider,
        text_to_speech=tts,
        simulated=transcription.simulated,
        applied=False,
        detail=(
            "Extraction is a draft. Financial values are not applied until the user confirms."
            if extraction.get("financial_instruction")
            else "No financial value was stated."
        ),
        conversation_id=linked_conversation.id if linked_conversation else None,
    )


def _can_access(user: User, conversation: Conversation) -> bool:
    if user.role in {ROLE_ADMIN, ROLE_SUPPORT}:
        return True
    return conversation.user_id == user.id


# --------------------------------------------------------------------------- #
# Channel status (no secrets)
# --------------------------------------------------------------------------- #
@router.get("/status", summary="WhatsApp channel mode and capability labels")
def channel_status(db: Session = Depends(get_db)) -> dict[str, Any]:
    from sqlalchemy import func

    from app.models import Message as MessageModel

    counts = {
        "conversations": int(db.execute(
            select(func.count()).select_from(Conversation).where(Conversation.channel == CHANNEL_WHATSAPP)
        ).scalar() or 0),
        "messages": int(db.execute(
            select(func.count()).select_from(MessageModel).where(MessageModel.channel == CHANNEL_WHATSAPP)
        ).scalar() or 0),
    }
    return {
        "channel": CHANNEL_WHATSAPP,
        "mode": wa_integration.mode(),
        "configured": wa_integration.is_configured(),
        "dry_run": bool(settings.whatsapp_dry_run),
        "app_secret_configured": bool(settings.whatsapp_app_secret),
        "verify_token_configured": bool(settings.whatsapp_verify_token),
        "api_version": settings.whatsapp_api_version,
        "speech_provider": "openai_whisper" if settings.llm_api_key and settings.llm_provider != "heuristic"
        else "transcript_fallback",
        "delivery_labelling": "replies are `simulated` unless a live token+phone number id is configured",
        "counts": counts,
    }
