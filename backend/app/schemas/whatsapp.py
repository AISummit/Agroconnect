"""Pydantic schemas for the WhatsApp Cloud API channel and voice capture."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Direction = Literal["inbound", "outbound"]


# --------------------------------------------------------------------------- #
# Inbound webhook payload (Meta Cloud API shape)
# --------------------------------------------------------------------------- #
class WhatsAppProfile(BaseModel):
    model_config = ConfigDict(extra="allow")
    name: str | None = None


class WhatsAppContact(BaseModel):
    model_config = ConfigDict(extra="allow")
    profile: WhatsAppProfile | None = None
    wa_id: str | None = None
    user_id: str | None = None


class WhatsAppText(BaseModel):
    model_config = ConfigDict(extra="allow")
    body: str | None = None


class WhatsAppMedia(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str | None = None
    mime_type: str | None = None
    caption: str | None = None
    filename: str | None = None
    voice: bool | None = None
    sha256: str | None = None


class WhatsAppInteractive(BaseModel):
    model_config = ConfigDict(extra="allow")
    type: str | None = None
    button_reply: dict[str, Any] | None = None
    list_reply: dict[str, Any] | None = None


class WhatsAppInboundMessage(BaseModel):
    """One ``messages[]`` entry. ``from`` is a Python keyword so it is aliased."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    id: str | None = None
    from_: str | None = Field(default=None, alias="from")
    timestamp: str | None = None
    type: str | None = None
    text: WhatsAppText | None = None
    audio: WhatsAppMedia | None = None
    voice: WhatsAppMedia | None = None
    image: WhatsAppMedia | None = None
    document: WhatsAppMedia | None = None
    button: dict[str, Any] | None = None
    interactive: WhatsAppInteractive | None = None
    context: dict[str, Any] | None = None
    errors: list[dict[str, Any]] | None = None

    @property
    def sender(self) -> str | None:
        return self.from_


class WhatsAppStatus(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str | None = None
    status: str | None = None
    recipient_id: str | None = None
    timestamp: str | None = None
    conversation: dict[str, Any] | None = None


class WhatsAppValue(BaseModel):
    model_config = ConfigDict(extra="allow")
    messaging_product: str | None = None
    metadata: dict[str, Any] | None = None
    contacts: list[WhatsAppContact] = Field(default_factory=list)
    messages: list[WhatsAppInboundMessage] = Field(default_factory=list)
    statuses: list[WhatsAppStatus] = Field(default_factory=list)


class WhatsAppChange(BaseModel):
    model_config = ConfigDict(extra="allow")
    field: str | None = None
    value: WhatsAppValue | None = None


class WhatsAppEntry(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str | None = None
    changes: list[WhatsAppChange] = Field(default_factory=list)


class WhatsAppWebhookPayload(BaseModel):
    """The whole webhook body. Extra keys are tolerated for API version drift."""

    model_config = ConfigDict(extra="allow")
    object: str | None = None
    entry: list[WhatsAppEntry] = Field(default_factory=list)

    def iter_messages(self):
        for entry in self.entry:
            for change in entry.changes:
                value = change.value
                if value is None:
                    continue
                contact_name = None
                if value.contacts and value.contacts[0].profile:
                    contact_name = value.contacts[0].profile.name
                for message in value.messages:
                    yield message, value, contact_name


# --------------------------------------------------------------------------- #
# Responses
# --------------------------------------------------------------------------- #
class DeliveryInfo(BaseModel):
    channel: str | None = None
    provider: str | None = None
    status: str | None = None
    detail: str | None = None
    simulated: bool = False


class ReplyInfo(BaseModel):
    text: str
    source: str
    is_ai: bool = False
    delivered: bool = False
    simulated: bool = True
    delivery: dict[str, Any] = Field(default_factory=dict)


class WebhookAck(BaseModel):
    """One entry per processed message plus the signature verdict."""

    received: bool = True
    object: str | None = None
    signature: dict[str, Any] = Field(default_factory=dict)
    processed: int = 0
    duplicates: int = 0
    rate_limited: int = 0
    results: list[dict[str, Any]] = Field(default_factory=list)
    simulated: bool = True
    provider_mode: str | None = None


# --------------------------------------------------------------------------- #
# Outbound / simulation
# --------------------------------------------------------------------------- #
class WhatsAppSendRequest(BaseModel):
    """Staff/agent outbound text or template message."""

    phone: str | None = Field(default=None, description="E.164 or Nigerian national number")
    conversation_id: str | None = None
    text: str | None = Field(default=None, max_length=4096)
    template_name: str | None = Field(default=None, max_length=120)
    language_code: str = "en"
    components: list[dict[str, Any]] | None = None

    @model_validator(mode="after")
    def _one_target_and_body(self) -> "WhatsAppSendRequest":
        if not self.phone and not self.conversation_id:
            raise ValueError("either `phone` or `conversation_id` is required")
        if not (self.text or self.template_name):
            raise ValueError("either `text` or `template_name` is required")
        return self


class WhatsAppSendResponse(BaseModel):
    message_id: str | None = None
    conversation_id: str | None = None
    phone: str | None = None
    text: str
    template: str | None = None
    delivery: dict[str, Any] = Field(default_factory=dict)
    delivered: bool = False
    simulated: bool = True


class WhatsAppSimulateRequest(BaseModel):
    """Dry-run inbound injection used by the demo and the test suite."""

    phone: str = Field(min_length=6, max_length=32)
    text: str | None = Field(default=None, max_length=4096)
    contact_name: str | None = Field(default=None, max_length=160)
    external_message_id: str | None = Field(default=None, max_length=160)
    transcript: str | None = Field(default=None, max_length=4096)
    language: Literal["en", "yo", "ha", "ig"] | None = None
    media_type: Literal["text", "audio", "voice", "image", "document"] | None = None

    @field_validator("phone")
    @classmethod
    def _phone_looks_real(cls, value: str) -> str:
        digits = [ch for ch in value if ch.isdigit()]
        if len(digits) < 7:
            raise ValueError("phone must contain at least 7 digits")
        return value

    @model_validator(mode="after")
    def _has_content(self) -> "WhatsAppSimulateRequest":
        if not (self.text or self.transcript):
            raise ValueError("either `text` or `transcript` is required")
        return self


# --------------------------------------------------------------------------- #
# Voice capture
# --------------------------------------------------------------------------- #
class VoiceExtraction(BaseModel):
    """Structured produce instruction extracted from a voice note.

    No value is applied to a listing/order: ``confirmed`` and ``applied`` stay
    false until the user confirms in a follow-up message.
    """

    text: str = ""
    crop: str | None = None
    crop_alias: str | None = None
    quantity: float | None = None
    unit: str | None = None
    quantity_kg: float | None = None
    kg_per_unit: float | None = None
    unit_price: float | None = None
    price_is_per_unit: bool = False
    total_price: float | None = None
    currency: str = "NGN"
    location: dict[str, Any] | None = None
    harvest_date: str | None = None
    language: str | None = None
    language_label: str | None = None
    language_confidence: float | None = None
    language_method: str | None = None
    confidence: float = 0.0
    financial_instruction: bool = False
    needs_confirmation: bool = True
    confirm_required: bool = False
    confirmed: bool = False
    applied: bool = False
    missing_fields: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    source: str = "rule_extraction"


class VoiceTranscription(BaseModel):
    text: str = ""
    provider: str = "transcript_fallback"
    model: str | None = None
    requested_language: str | None = None
    language: str | None = None
    language_confidence: float | None = None
    duration_seconds: float | None = None
    simulated: bool = True
    detail: str = ""


class VoiceResponse(BaseModel):
    transcription: VoiceTranscription
    extraction: VoiceExtraction | None = None
    language: str | None = None
    language_confidence: float | None = None
    needs_confirmation: bool = True
    confirm_required: bool = False
    intent: str | None = None
    speech_to_text_provider: str = "transcript_fallback"
    text_to_speech: dict[str, Any] = Field(default_factory=dict)
    simulated: bool = True
    applied: bool = False
    detail: str | None = None
    conversation_id: str | None = None


# --------------------------------------------------------------------------- #
# Webhook verification
# --------------------------------------------------------------------------- #
class WebhookVerification(BaseModel):
    mode: str | None = None
    verify_token: str | None = None
    challenge: str | None = None


class ChatMessageOut(BaseModel):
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
