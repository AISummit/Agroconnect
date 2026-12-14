"""User account schemas: profile, avatar, password change and preferences."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.auth import UserPublic

Language = Literal["en", "yo", "ha", "ig"]


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class UserMeOut(UserPublic):
    preferences: dict[str, Any] = Field(default_factory=dict)
    extra: dict[str, Any] = Field(default_factory=dict)
    updated_at: Any = None
    suspended_at: Any = None
    suspension_reason: str | None = None


class UserUpdateIn(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=160)
    phone: str | None = Field(default=None, max_length=32)
    state: str | None = Field(default=None, max_length=60)
    lga: str | None = Field(default=None, max_length=80)
    locale: Language | None = None
    avatar_url: str | None = Field(default=None, max_length=512)


class AvatarOut(ORMModel):
    avatar_url: str
    size_bytes: int
    content_type: str
    storage: str


class PasswordChangeIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class PasswordChangeOut(BaseModel):
    changed: bool
    sessions_revoked: int


class NotificationFlags(BaseModel):
    """Per-category notification switches stored with the user preferences."""

    orders: bool = True
    matches: bool = True
    market: bool = True
    alerts: bool = True
    whatsapp: bool = True
    sms: Literal["none", "critical", "all"] = "critical"
    email: bool = True
    push: bool = False


class PreferencesIn(BaseModel):
    language: Language | None = None
    notification_flags: NotificationFlags | None = None
    low_data_mode: bool | None = None
    timezone: str | None = Field(default=None, max_length=64)
    extra: dict[str, Any] | None = None


class PreferencesOut(BaseModel):
    language: Language
    notification_flags: NotificationFlags
    low_data_mode: bool
    timezone: str | None = None
    supported_languages: list[str] = ["en", "yo", "ha", "ig"]
    extra: dict[str, Any] = Field(default_factory=dict)
