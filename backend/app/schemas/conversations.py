"""Pydantic schemas for the conversation inbox (web, WhatsApp, voice, SMS)."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ConversationChannel = Literal["web", "whatsapp", "voice", "sms", "email", "push", "in_app"]
ConversationStatus = Literal["open", "human_handover", "closed"]
MessageDirection = Literal["inbound", "outbound"]


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    conversation_id: str
    direction: str
    channel: str
    body: str | None = None
    media_url: str | None = None
    media_type: str | None = None
    transcription: str | None = None
    language: str | None = None
    intent: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    external_message_id: str | None = None
    created_at: datetime


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str | None = None
    channel: str
    external_id: str | None = None
    external_thread_id: str | None = None
    language: str
    status: str
    handover_reason: str | None = None
    last_message_at: datetime | None = None
    created_at: datetime
    state: dict[str, Any] = Field(default_factory=dict)


class ConversationDetail(ConversationOut):
    message_count: int = 0
    inbound_count: int = 0
    outbound_count: int = 0
    last_message: MessageOut | None = None
    owner: dict[str, Any] | None = None
    can_reply: bool = True


class ConversationCreate(BaseModel):
    channel: ConversationChannel = "web"
    user_id: str | None = Field(default=None, description="Staff may open a conversation for any user")
    external_id: str | None = Field(default=None, max_length=120)
    external_thread_id: str | None = Field(default=None, max_length=160)
    language: str = Field(default="en", max_length=12)
    status: ConversationStatus = "open"
    state: dict[str, Any] = Field(default_factory=dict)
    opening_message: str | None = Field(default=None, max_length=4096)


class MessageCreate(BaseModel):
    direction: MessageDirection = "inbound"
    body: str | None = Field(default=None, max_length=4096)
    media_url: str | None = Field(default=None, max_length=512)
    media_type: str | None = Field(default=None, max_length=60)
    transcription: str | None = Field(default=None, max_length=4096)
    language: str | None = Field(default=None, max_length=12)
    intent: str | None = Field(default=None, max_length=60)
    external_message_id: str | None = Field(default=None, max_length=160)
    payload: dict[str, Any] = Field(default_factory=dict)
    notify_owner: bool = False

    @model_validator(mode="after")
    def _has_content(self) -> "MessageCreate":
        if not (self.body or self.transcription or self.media_url):
            raise ValueError("`body`, `transcription` or `media_url` is required")
        return self


class MessageCreateResult(BaseModel):
    message: MessageOut
    intent: str | None = None
    classification: dict[str, Any] | None = None
    delivery: dict[str, Any] | None = None
    delivered: bool = False
    simulated: bool = True


class HandoverRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)
    note: str | None = Field(default=None, max_length=2000)
    assign_to: str | None = Field(default=None, description="Optional staff user id")
    notify_staff: bool = True


class HandoverResult(BaseModel):
    conversation: ConversationOut
    handover_reason: str
    notified_user_ids: list[str] = Field(default_factory=list)


class CloseRequest(BaseModel):
    summary: str | None = Field(default=None, max_length=2000)
    resolution: Literal["resolved", "unresolved", "duplicate", "abandoned"] = "resolved"


class CloseResult(BaseModel):
    conversation: ConversationOut
    closed_at: datetime
    summary: str | None = None
    resolution: str = "resolved"


class ConversationStateOut(BaseModel):
    """Payload the AI assistant UI renders for one conversation."""

    conversation: dict[str, Any]
    messages: list[dict[str, Any]] = Field(default_factory=list)
    assistant: dict[str, Any] = Field(default_factory=dict)
    generated_at: str
