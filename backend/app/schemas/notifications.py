"""Notification request/response contracts."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

#: Channels the notification service can dispatch on (mirrors
#: ``app.services.notifications.CHANNELS``).
NotificationChannel = Literal["in_app", "whatsapp", "sms", "email", "push"]
CHANNELS: tuple[str, ...] = ("in_app", "whatsapp", "sms", "email", "push")


class PreferenceItem(BaseModel):
    channel: NotificationChannel = Field(description="Delivery channel")
    category: str = Field(min_length=2, max_length=40, description="Notification category, e.g. orders")
    enabled: bool = True


class PreferencesUpdate(BaseModel):
    preferences: list[PreferenceItem] = Field(min_length=1, max_length=100)

    @field_validator("preferences")
    @classmethod
    def _unique_targets(cls, value: list[PreferenceItem]) -> list[PreferenceItem]:
        seen: set[tuple[str, str]] = set()
        for item in value:
            key = (item.channel, item.category)
            if key in seen:
                raise ValueError(f"duplicate preference for channel '{key[0]}' and category '{key[1]}'")
            seen.add(key)
        return value


class TestNotification(BaseModel):
    title: str = Field(default="Test notification", max_length=200)
    body: str = Field(default="This is a test notification from AGROCONNECT AI.", max_length=2000)
    channel: NotificationChannel = Field(default="in_app", description="Single channel shortcut")
    channels: list[NotificationChannel] | None = Field(
        default=None,
        max_length=5,
        description="Dispatch to several channels at once; overrides `channel` when provided",
    )
    category: str = Field(default="general", min_length=2, max_length=40)
