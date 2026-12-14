"""Conversation inbox API: list, create, detail, messages, handover, close, state.

Authorization is enforced server-side: staff (admin/support) see every
conversation, everybody else only their own. Ownership is checked on every
read and write path, never trusted from the client.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.constants import (
    CHANNEL_WHATSAPP,
    CONVERSATION_CLOSED,
    CONVERSATION_HANDOVER,
    CONVERSATION_OPEN,
    ROLE_ADMIN,
    ROLE_SUPPORT,
)
from app.core.db import get_db
from app.core.deps import client_meta, get_current_user
from app.core.errors import ConflictError, NotFoundError, PermissionDenied, ValidationFailed
from app.core.pagination import Page, PageParams, page_meta, paginate_query
from app.models import Conversation, Message, User, utcnow
from app.schemas.conversations import (
    CloseRequest,
    CloseResult,
    ConversationCreate,
    ConversationDetail,
    ConversationOut,
    ConversationStateOut,
    HandoverRequest,
    HandoverResult,
    MessageCreate,
    MessageCreateResult,
    MessageOut,
)
from app.services import audit, messaging, whatsapp as wa_service
from app.services.notifications import notify

log = logging.getLogger("agroconnect.api.conversations")

router = APIRouter()

STAFF_ROLES = (ROLE_ADMIN, ROLE_SUPPORT)
# Roles allowed to speak *as the platform* on a conversation.
AGENT_ROLES = (ROLE_ADMIN, ROLE_SUPPORT)
CHANNELS = {"web", "whatsapp", "voice", "sms", "email", "push", "in_app"}
STATUSES = {CONVERSATION_OPEN, CONVERSATION_HANDOVER, CONVERSATION_CLOSED}


def _is_staff(user: User) -> bool:
    return user.role in STAFF_ROLES


def _get_conversation(db: Session, user: User, conversation_id: str) -> Conversation:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        raise NotFoundError("Conversation not found", code="conversation_not_found")
    if not _is_staff(user) and conversation.user_id != user.id:
        # Do not leak existence to non-owners.
        raise NotFoundError("Conversation not found", code="conversation_not_found")
    return conversation


def _owner_payload(db: Session, conversation: Conversation) -> dict[str, Any] | None:
    if not conversation.user_id:
        return None
    owner = db.get(User, conversation.user_id)
    if owner is None:
        return None
    return {
        "id": owner.id,
        "full_name": owner.full_name,
        "role": owner.role,
        "phone": owner.phone,
        "email": owner.email,
        "verification_status": owner.verification_status,
        "pending_onboarding": bool((owner.extra or {}).get("pending_onboarding")),
    }


def _message_counts(db: Session, conversation_id: str) -> tuple[int, int, int]:
    rows = db.execute(
        select(Message.direction, func.count())
        .where(Message.conversation_id == conversation_id)
        .group_by(Message.direction)
    ).all()
    counts = {direction: int(count) for direction, count in rows}
    inbound = counts.get("inbound", 0)
    outbound = counts.get("outbound", 0)
    return inbound + outbound, inbound, outbound


def _detail(db: Session, conversation: Conversation) -> ConversationDetail:
    total, inbound, outbound = _message_counts(db, conversation.id)
    last = db.execute(
        select(Message)
        .where(Message.conversation_id == conversation.id)
        .order_by(Message.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    return ConversationDetail(
        **ConversationOut.model_validate(conversation).model_dump(),
        message_count=total,
        inbound_count=inbound,
        outbound_count=outbound,
        last_message=MessageOut.model_validate(last) if last else None,
        owner=_owner_payload(db, conversation),
        can_reply=conversation.status != CONVERSATION_CLOSED,
    )


# --------------------------------------------------------------------------- #
# List / create
# --------------------------------------------------------------------------- #
@router.get("", response_model=Page[ConversationOut], summary="List conversations (role-scoped)")
def list_conversations(
    params: PageParams = Depends(),
    channel: str | None = Query(default=None),
    status: str | None = Query(default=None),
    user_id: str | None = Query(default=None, description="Staff only: filter by participant"),
    q: str | None = Query(default=None, max_length=120, description="Search phone/thread id"),
    needs_handover: bool | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[ConversationOut]:
    if channel and channel not in CHANNELS:
        raise ConflictError(f"Unknown channel '{channel}'", code="invalid_channel",
                            details={"allowed": sorted(CHANNELS)})
    if status and status not in STATUSES:
        raise ConflictError(f"Unknown status '{status}'", code="invalid_status",
                            details={"allowed": sorted(STATUSES)})

    stmt = select(Conversation)
    if not _is_staff(user):
        stmt = stmt.where(Conversation.user_id == user.id)
    elif user_id:
        stmt = stmt.where(Conversation.user_id == user_id)
    if channel:
        stmt = stmt.where(Conversation.channel == channel)
    if status:
        stmt = stmt.where(Conversation.status == status)
    if needs_handover:
        stmt = stmt.where(Conversation.status == CONVERSATION_HANDOVER)
    if q:
        pattern = f"%{q.strip()}%"
        stmt = stmt.where(or_(
            Conversation.external_id.ilike(pattern),
            Conversation.external_thread_id.ilike(pattern),
            Conversation.user_id.ilike(pattern),
        ))
    stmt = stmt.order_by(Conversation.last_message_at.desc().nullslast(), Conversation.created_at.desc())

    rows, total = paginate_query(db, stmt, params)
    return Page[ConversationOut](
        items=[ConversationOut.model_validate(row) for row in rows],
        meta=page_meta(total, params),
        filters={"channel": channel, "status": status, "q": q, "user_id": user_id},
    )


@router.post("", response_model=ConversationDetail, status_code=201,
             summary="Create a conversation (staff may open one for any user)")
def create_conversation(
    body: ConversationCreate,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversationDetail:
    owner_id = body.user_id or user.id
    if owner_id != user.id and not _is_staff(user):
        raise PermissionDenied("Only staff can open a conversation for another user",
                               code="staff_only")
    owner = db.get(User, owner_id)
    if owner is None:
        raise NotFoundError("User not found", code="user_not_found")

    if body.external_thread_id:
        existing = db.execute(
            select(Conversation).where(
                Conversation.channel == body.channel,
                Conversation.external_thread_id == body.external_thread_id,
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictError(
                "A conversation with this channel/thread already exists",
                code="conversation_exists",
                details={"conversation_id": existing.id},
            )

    conversation = Conversation(
        user_id=owner.id,
        channel=body.channel,
        external_id=body.external_id,
        external_thread_id=body.external_thread_id,
        language=body.language,
        status=body.status,
        state={**body.state, "opened_by": user.id},
        last_message_at=utcnow() if body.opening_message else None,
    )
    db.add(conversation)
    db.flush()

    if body.opening_message:
        db.add(Message(
            conversation_id=conversation.id,
            direction="inbound" if owner.id == user.id else "outbound",
            channel=body.channel,
            body=body.opening_message,
            payload={"source": "conversation_opening"},
        ))

    meta = client_meta(request)
    audit.record(
        db, action="conversation.created", entity_type="conversation", entity_id=conversation.id,
        actor=user, after=audit.snapshot(conversation), ip_address=meta.ip,
        user_agent=meta.user_agent, request_id=meta.request_id,
    )
    db.commit()
    db.refresh(conversation)
    return _detail(db, conversation)


# --------------------------------------------------------------------------- #
# Detail
# --------------------------------------------------------------------------- #
@router.get("/{conversation_id}", response_model=ConversationDetail,
            summary="Conversation detail with message counts")
def get_conversation(
    conversation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversationDetail:
    return _detail(db, _get_conversation(db, user, conversation_id))


@router.get("/{conversation_id}/messages", response_model=Page[MessageOut],
            summary="Paged messages in a conversation")
def list_messages(
    conversation_id: str,
    params: PageParams = Depends(),
    direction: str | None = Query(default=None, pattern="^(inbound|outbound)$"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[MessageOut]:
    conversation = _get_conversation(db, user, conversation_id)
    stmt = select(Message).where(Message.conversation_id == conversation.id)
    if direction:
        stmt = stmt.where(Message.direction == direction)
    stmt = stmt.order_by(Message.created_at.asc())
    rows, total = paginate_query(db, stmt, params)
    return Page[MessageOut](
        items=[MessageOut.model_validate(row) for row in rows],
        meta=page_meta(total, params),
        filters={"conversation_id": conversation.id, "direction": direction},
    )


# --------------------------------------------------------------------------- #
# Post a message
# --------------------------------------------------------------------------- #
@router.post("/{conversation_id}/messages", response_model=MessageCreateResult, status_code=201,
             summary="Append an inbound/outbound message (outbound WhatsApp is delivered)")
def post_message(
    conversation_id: str,
    body: MessageCreate,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MessageCreateResult:
    conversation = _get_conversation(db, user, conversation_id)
    if conversation.status == CONVERSATION_CLOSED and body.direction == "outbound":
        raise ConflictError("Conversation is closed", code="conversation_closed")

    text = body.body or body.transcription
    classification = None
    intent = body.intent
    language = body.language
    if body.direction == "inbound":
        result = wa_service.classify_intent(text, language_hint=body.language)
        classification = result.as_dict()
        intent = intent or result.intent
        language = language or result.language
        if not conversation.language:
            conversation.language = result.language
    else:
        # Only staff or the conversation owner may speak for the platform.
        if not _is_staff(user) and conversation.user_id != user.id:
            raise PermissionDenied("You cannot reply in this conversation", code="not_a_participant")

    message = Message(
        conversation_id=conversation.id,
        direction=body.direction,
        channel=conversation.channel,
        body=text,
        media_url=body.media_url,
        media_type=body.media_type,
        transcription=body.transcription,
        language=language,
        intent=intent,
        external_message_id=body.external_message_id,
        payload={
            **body.payload,
            "authored_by": user.id,
            "classification": classification,
        },
    )
    db.add(message)

    delivery: dict[str, Any] | None = None
    delivered = False
    if body.direction == "outbound" and conversation.channel == CHANNEL_WHATSAPP and text:
        if not (conversation.external_id or "").strip():
            # Derive the number from the thread id ("wa:<digits>") when the
            # conversation was opened without an explicit external_id.
            from app.integrations.whatsapp import normalise_phone

            derived = normalise_phone((conversation.external_thread_id or "").removeprefix("wa:"))
            if not derived:
                raise ValidationFailed(
                    "Conversation has no WhatsApp phone number to deliver to",
                    code="missing_phone",
                )
            conversation.external_id = derived
        delivery = dict(messaging.send_whatsapp_text(conversation.external_id, text))
        delivered = delivery.get("status") == "sent"
        message.payload = {**(message.payload or {}), "delivery": delivery, "delivered": delivered}

    wa_service.bump_state(
        conversation, direction=body.direction, intent=intent, language=language
    )
    conversation.last_message_at = utcnow()
    if conversation.status == CONVERSATION_CLOSED and body.direction == "inbound":
        conversation.status = CONVERSATION_OPEN

    meta = client_meta(request)
    audit.record(
        db, action="conversation.message_posted", entity_type="message", entity_id=message.id,
        actor=user,
        after={"conversation_id": conversation.id, "direction": body.direction,
               "intent": intent, "delivery": delivery},
        ip_address=meta.ip, user_agent=meta.user_agent, request_id=meta.request_id,
    )

    if body.direction == "outbound" and body.notify_owner and conversation.user_id \
            and conversation.user_id != user.id:
        notify(
            db, user=conversation.user_id,
            title="New message from AGROCONNECT",
            body=text[:280] if text else "You have a new message",
            category="support",
            channels=("in_app",),
            payload={"conversation_id": conversation.id, "message_id": message.id},
        )

    db.commit()
    db.refresh(message)
    return MessageCreateResult(
        message=MessageOut.model_validate(message),
        intent=intent,
        classification=classification,
        delivery=delivery,
        delivered=delivered,
        simulated=bool(delivery and delivery.get("status") == "simulated"),
    )


# --------------------------------------------------------------------------- #
# Handover / close
# --------------------------------------------------------------------------- #
@router.post("/{conversation_id}/handover", response_model=HandoverResult,
             summary="Escalate a conversation to a human agent")
def handover(
    conversation_id: str,
    body: HandoverRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> HandoverResult:
    conversation = _get_conversation(db, user, conversation_id)
    before = audit.snapshot(conversation, fields=["status", "handover_reason"])
    conversation.status = CONVERSATION_HANDOVER
    conversation.handover_reason = body.reason
    state = dict(conversation.state or {})
    state["handover_requested"] = True
    state["handover_events"] = list(state.get("handover_events") or []) + [{
        "at": utcnow().isoformat(),
        "reason": body.reason,
        "note": body.note,
        "requested_by": user.id,
        "assigned_to": body.assign_to,
    }]
    if body.assign_to:
        assignee = db.get(User, body.assign_to)
        if assignee is None:
            raise NotFoundError("Assignee not found", code="assignee_not_found")
        state["assigned_to"] = assignee.id
    conversation.state = state

    meta = client_meta(request)
    audit.record(
        db, action="conversation.handover", entity_type="conversation",
        entity_id=conversation.id, actor=user, before=before,
        after={"status": conversation.status, "handover_reason": body.reason,
               "assigned_to": body.assign_to},
        ip_address=meta.ip, user_agent=meta.user_agent, request_id=meta.request_id,
    )

    notified: list[str] = []
    if body.notify_staff:
        staff = db.execute(
            select(User).where(User.role.in_(STAFF_ROLES), User.is_active.is_(True))
        ).scalars().all()
        for member in staff:
            notify(
                db, user=member,
                title="Conversation handed over to support",
                body=f"{conversation.external_id or conversation.id}: {body.reason}"[:280],
                category="support",
                channels=("in_app",),
                template="conversation.handover",
                payload={"conversation_id": conversation.id, "reason": body.reason},
                dedupe_key=f"conv-handover:{conversation.id}:{member.id}:"
                           f"{len(state['handover_events'])}",
            )
            notified.append(member.id)

    db.commit()
    db.refresh(conversation)
    return HandoverResult(
        conversation=ConversationOut.model_validate(conversation),
        handover_reason=body.reason,
        notified_user_ids=notified,
    )


@router.post("/{conversation_id}/close", response_model=CloseResult,
             summary="Close a conversation")
def close_conversation(
    conversation_id: str,
    body: CloseRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CloseResult:
    conversation = _get_conversation(db, user, conversation_id)
    before = audit.snapshot(conversation, fields=["status"])
    conversation.status = CONVERSATION_CLOSED
    state = dict(conversation.state or {})
    state["closed"] = {
        "at": utcnow().isoformat(),
        "by": user.id,
        "summary": body.summary,
        "resolution": body.resolution,
    }
    conversation.state = state

    meta = client_meta(request)
    audit.record(
        db, action="conversation.closed", entity_type="conversation",
        entity_id=conversation.id, actor=user, before=before,
        after={"status": conversation.status, "resolution": body.resolution,
               "summary": body.summary},
        ip_address=meta.ip, user_agent=meta.user_agent, request_id=meta.request_id,
    )
    db.commit()
    db.refresh(conversation)
    return CloseResult(
        conversation=ConversationOut.model_validate(conversation),
        closed_at=utcnow(),
        summary=body.summary,
        resolution=body.resolution,
    )


# --------------------------------------------------------------------------- #
# AI assistant state payload
# --------------------------------------------------------------------------- #
@router.get("/{conversation_id}/state", response_model=ConversationStateOut,
            summary="Conversation state payload for the AI assistant UI")
def conversation_state(
    conversation_id: str,
    limit: int = Query(default=10, ge=1, le=50),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversationStateOut:
    conversation = _get_conversation(db, user, conversation_id)
    payload = wa_service.conversation_context(db, conversation, limit=limit)
    payload["conversation"]["owner"] = _owner_payload(db, conversation)
    payload["assistant"]["channel"] = conversation.channel
    payload["assistant"]["can_reply"] = conversation.status != CONVERSATION_CLOSED
    return ConversationStateOut(**payload)
