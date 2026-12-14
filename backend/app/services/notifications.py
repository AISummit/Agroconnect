"""Notification service: preferences, persistence, dispatch and retries."""
from __future__ import annotations

from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Notification, NotificationPreference, User
from app.services import messaging
from app.services.realtime import manager

CHANNELS = ("in_app", "whatsapp", "sms", "email", "push")


def _channel_allowed(db: Session, user_id: str, channel: str, category: str) -> bool:
    pref = db.execute(
        select(NotificationPreference).where(
            NotificationPreference.user_id == user_id,
            NotificationPreference.channel == channel,
            NotificationPreference.category == category,
        )
    ).scalar_one_or_none()
    return True if pref is None else bool(pref.enabled)


def _dispatch(user: User, notification: Notification) -> None:
    result = {"status": "sent", "provider": "in_app", "detail": ""}
    if notification.channel == "whatsapp":
        result = dict(messaging.send_whatsapp_text(user.phone, f"{notification.title}\n{notification.body}"))
    elif notification.channel == "sms":
        result = dict(messaging.send_sms(user.phone, f"{notification.title}: {notification.body}"))
    elif notification.channel == "email":
        result = dict(messaging.send_email(user.email, notification.title, notification.body))
    elif notification.channel == "push":
        token = (user.preferences or {}).get("fcm_token")
        result = dict(messaging.send_push(token, notification.title, notification.body, notification.payload))

    status = result.get("status", "queued")
    notification.status = "sent" if status in {"sent", "simulated"} else "failed"
    notification.error = None if notification.status == "sent" else result.get("detail")
    notification.payload = {**(notification.payload or {}), "delivery": result}
    if notification.status == "sent":
        from app.models import utcnow

        notification.sent_at = utcnow()


def notify(
    db: Session,
    *,
    user: User | str,
    title: str,
    body: str,
    category: str = "general",
    channels: Iterable[str] = ("in_app",),
    template: str | None = None,
    payload: dict | None = None,
    dedupe_key: str | None = None,
) -> list[Notification]:
    """Create and dispatch notifications for one or more channels."""
    if isinstance(user, str):
        user_obj = db.get(User, user)
        if user_obj is None:
            return []
    else:
        user_obj = user

    created: list[Notification] = []
    for channel in channels:
        if channel not in CHANNELS:
            continue
        if channel != "in_app" and not _channel_allowed(db, user_obj.id, channel, category):
            continue
        if dedupe_key:
            existing = db.execute(
                select(Notification).where(
                    Notification.user_id == user_obj.id,
                    Notification.channel == channel,
                    Notification.dedupe_key == f"{dedupe_key}:{channel}",
                )
            ).scalar_one_or_none()
            if existing:
                created.append(existing)
                continue
        notification = Notification(
            user_id=user_obj.id,
            channel=channel,
            category=category,
            template=template,
            title=title,
            body=body,
            payload=payload or {},
            status="queued",
            dedupe_key=f"{dedupe_key}:{channel}" if dedupe_key else None,
        )
        db.add(notification)
        db.flush()
        _dispatch(user_obj, notification)
        created.append(notification)

    in_app = [n for n in created if n.channel == "in_app"]
    for notification in in_app:
        manager.publish_user(
            user_obj.id,
            {"type": "notification", "notification": {
                "id": notification.id,
                "title": notification.title,
                "body": notification.body,
                "category": notification.category,
            }},
        )
    return created


def mark_read(db: Session, user_id: str, notification_id: str) -> Notification | None:
    from app.models import utcnow

    notification = db.get(Notification, notification_id)
    if notification is None or notification.user_id != user_id:
        return None
    notification.read_at = notification.read_at or utcnow()
    return notification


def unread_count(db: Session, user_id: str) -> int:
    from sqlalchemy import func

    return int(
        db.execute(
            select(func.count()).select_from(Notification).where(
                Notification.user_id == user_id,
                Notification.channel == "in_app",
                Notification.read_at.is_(None),
            )
        ).scalar()
        or 0
    )
