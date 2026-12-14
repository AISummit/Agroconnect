"""Notification centre: inbox, unread badge, read state and channel preferences.

Scope rules
-----------
* A normal user only ever sees and mutates their **own** notifications
  (``Notification.user_id == user.id``).
* Staff (``admin`` / ``support_officer``) may pass ``user_id`` to inspect another
  account's inbox — useful for support, never for a normal user.
* Preferences are persisted as ``NotificationPreference`` rows; a missing row
  means "enabled", which is the same rule ``app.services.notifications`` applies
  when deciding whether to dispatch a channel.
* ``POST /test`` really creates and dispatches a notification through
  ``app.services.notifications.notify`` and reports the per-channel delivery
  result, clearly labelled when the channel fell back to a console simulator.
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.constants import STAFF_ROLES
from app.core.db import get_db
from app.core.deps import client_meta, require_permissions
from app.core.errors import NotFoundError, PermissionDenied
from app.core.pagination import PageParams, apply_sort, page_meta, paginate_query
from app.models import Notification, NotificationPreference, User, utcnow
from app.schemas.notifications import CHANNELS, PreferencesUpdate, TestNotification
from app.services import audit as audit_service
from app.services import notifications as notification_service

router = APIRouter()

#: Categories offered by the preferences UI. Any category string is accepted;
#: this list only drives the default matrix shown to clients.
CATEGORIES = ("general", "orders", "payments", "market", "alerts", "ai", "logistics", "support")

#: Delivery label per channel, so a client never presents a console fallback as
#: a real provider delivery.
CHANNEL_DELIVERY_LABEL = {
    "in_app": "persisted + realtime push",
    "whatsapp": "WhatsApp Cloud API (simulated when credentials are missing or dry-run is on)",
    "sms": "SMS gateway (console simulator when unconfigured)",
    "email": "SMTP (console simulator when unconfigured)",
    "push": "FCM (console simulator when unconfigured)",
}


def _is_staff(user: User) -> bool:
    return user.role in STAFF_ROLES


def _notification_view(row: Notification) -> dict:
    delivery = (row.payload or {}).get("delivery")
    return {
        "id": row.id,
        "user_id": row.user_id,
        "channel": row.channel,
        "category": row.category,
        "template": row.template,
        "title": row.title,
        "body": row.body,
        "payload": row.payload or {},
        "status": row.status,
        "delivery": delivery,
        "is_read": row.read_at is not None,
        "read_at": row.read_at.isoformat() if row.read_at else None,
        "sent_at": row.sent_at.isoformat() if row.sent_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _preference_view(row: NotificationPreference) -> dict:
    return {"id": row.id, "user_id": row.user_id, "channel": row.channel,
            "category": row.category, "enabled": bool(row.enabled)}


def _resolve_scope(db: Session, user: User, user_id: str | None) -> tuple[str, str]:
    """Return (target_user_id, scope_label) applying the role scoping rule."""
    if not user_id or user_id == user.id:
        return user.id, "self"
    if not _is_staff(user):
        raise PermissionDenied(
            "Only staff can read another user's notifications",
            code="notification_scope_forbidden",
            details={"user_id": user_id},
        )
    if db.get(User, user_id) is None:
        raise NotFoundError(f"User '{user_id}' not found")
    return user_id, "staff"


def _preferences_payload(db: Session, user_id: str) -> dict:
    rows = db.execute(
        select(NotificationPreference)
        .where(NotificationPreference.user_id == user_id)
        .order_by(NotificationPreference.channel, NotificationPreference.category)
    ).scalars().all()
    stored = {(row.channel, row.category): bool(row.enabled) for row in rows}
    matrix = [
        {"channel": channel, "category": category, "enabled": stored.get((channel, category), True),
         "stored": (channel, category) in stored}
        for channel in CHANNELS
        for category in CATEGORIES
    ]
    return {
        "user_id": user_id,
        "items": [_preference_view(row) for row in rows],
        "channels": list(CHANNELS),
        "categories": list(CATEGORIES),
        "default_enabled": True,
        "matrix": matrix,
        "updated_at": utcnow().isoformat(),
    }


# --------------------------------------------------------------------------- #
# Inbox
# --------------------------------------------------------------------------- #
@router.get("", summary="List my notifications (paged, filterable)")
def list_notifications(
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("notification:read")),
    params: PageParams = Depends(),
    channel: str | None = Query(default=None, description="in_app|whatsapp|sms|email|push"),
    category: str | None = Query(default=None),
    read: bool | None = Query(default=None, description="true = read only, false = unread only"),
    user_id: str | None = Query(default=None, description="staff only: another account's inbox"),
) -> dict:
    target, scope = _resolve_scope(db, user, user_id)
    stmt = select(Notification).where(Notification.user_id == target)
    if channel:
        stmt = stmt.where(Notification.channel == channel)
    if category:
        stmt = stmt.where(Notification.category == category)
    if read is True:
        stmt = stmt.where(Notification.read_at.is_not(None))
    elif read is False:
        stmt = stmt.where(Notification.read_at.is_(None))
    stmt = apply_sort(stmt, Notification, params,
                      {"created_at": Notification.created_at, "sent_at": Notification.sent_at},
                      default="created_at")
    rows, total = paginate_query(db, stmt, params)
    return {
        "items": [_notification_view(row) for row in rows],
        "meta": page_meta(total, params).model_dump(),
        "filters": {"channel": channel, "category": category, "read": read,
                    "user_id": target if scope == "staff" else None},
        "scope": scope,
    }


@router.get("/unread-count", summary="Unread badge, overall and per channel")
def unread_count(
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("notification:read")),
    user_id: str | None = Query(default=None, description="staff only"),
) -> dict:
    target, scope = _resolve_scope(db, user, user_id)
    rows = db.execute(
        select(Notification.channel, func.count())
        .where(Notification.user_id == target, Notification.read_at.is_(None))
        .group_by(Notification.channel)
    ).all()
    by_channel = {channel: int(count) for channel, count in rows}
    return {
        "user_id": target,
        "scope": scope,
        "unread": sum(by_channel.values()),
        "in_app": by_channel.get("in_app", 0),
        "by_channel": by_channel,
        "checked_at": utcnow().isoformat(),
    }


@router.post("/{notification_id}/read", summary="Mark one notification read")
def mark_read(notification_id: str, request: Request, db: Session = Depends(get_db),
              user: User = Depends(require_permissions("notification:read"))) -> dict:
    row = db.get(Notification, notification_id)
    if row is None:
        raise NotFoundError(f"Notification '{notification_id}' not found")
    if row.user_id != user.id and not _is_staff(user):
        raise PermissionDenied("You can only mark your own notifications read",
                               code="notification_scope_forbidden")

    already_read = row.read_at is not None
    if not already_read:
        row.read_at = utcnow()
        meta = client_meta(request)
        audit_service.record(
            db,
            action="notification.read",
            entity_type="notification",
            entity_id=row.id,
            actor=user,
            before={"read_at": None},
            after={"read_at": row.read_at.isoformat()},
            ip_address=meta.ip,
            request_id=meta.request_id,
        )
        db.commit()
        db.refresh(row)
    return {
        "notification": _notification_view(row),
        "already_read": already_read,
        "unread": notification_service.unread_count(db, row.user_id),
    }


@router.post("/read-all", summary="Mark every notification read")
def read_all(request: Request, db: Session = Depends(get_db),
             user: User = Depends(require_permissions("notification:read")),
             channel: str | None = Query(default=None)) -> dict:
    now = utcnow()
    filters = [Notification.user_id == user.id, Notification.read_at.is_(None)]
    if channel:
        filters.append(Notification.channel == channel)
    result = db.execute(update(Notification).where(*filters).values(read_at=now))
    updated = int(result.rowcount or 0)
    meta = client_meta(request)
    audit_service.record(
        db,
        action="notification.read_all",
        entity_type="notification",
        entity_id=user.id,
        actor=user,
        after={"updated": updated, "channel": channel, "read_at": now.isoformat()},
        ip_address=meta.ip,
        request_id=meta.request_id,
    )
    db.commit()
    return {
        "updated": updated,
        "channel": channel,
        "read_at": now.isoformat(),
        "unread": notification_service.unread_count(db, user.id),
    }


# --------------------------------------------------------------------------- #
# Preferences
# --------------------------------------------------------------------------- #
@router.get("/preferences", summary="Read notification channel preferences")
def get_preferences(db: Session = Depends(get_db),
                    user: User = Depends(require_permissions("notification:read")),
                    user_id: str | None = Query(default=None, description="staff only")) -> dict:
    target, scope = _resolve_scope(db, user, user_id)
    payload = _preferences_payload(db, target)
    payload["scope"] = scope
    payload["delivery_labels"] = CHANNEL_DELIVERY_LABEL
    return payload


@router.put("/preferences", summary="Update notification channel preferences")
def put_preferences(payload: PreferencesUpdate, request: Request, db: Session = Depends(get_db),
                    user: User = Depends(require_permissions("notification:read"))) -> dict:
    before = _preferences_payload(db, user.id)["items"]
    changed: list[dict] = []
    for item in payload.preferences:
        row = db.execute(
            select(NotificationPreference).where(
                NotificationPreference.user_id == user.id,
                NotificationPreference.channel == item.channel,
                NotificationPreference.category == item.category,
            )
        ).scalar_one_or_none()
        if row is None:
            row = NotificationPreference(user_id=user.id, channel=item.channel,
                                         category=item.category, enabled=item.enabled)
            db.add(row)
        else:
            row.enabled = item.enabled
        db.flush()
        changed.append(_preference_view(row))

    meta = client_meta(request)
    audit_service.record(
        db,
        action="notification.preferences_updated",
        entity_type="notification_preference",
        entity_id=user.id,
        actor=user,
        before={"items": before},
        after={"items": changed},
        ip_address=meta.ip,
        request_id=meta.request_id,
    )
    notification_service.notify(
        db,
        user=user,
        title="Notification preferences updated",
        body="Your notification channel preferences were saved. "
             "Channels you switched off will no longer be dispatched.",
        category="general",
        channels=("in_app",),
        template="notification.preferences_updated",
        payload={"changed": changed, "source": "api"},
    )
    db.commit()
    result = _preferences_payload(db, user.id)
    result["updated"] = changed
    result["scope"] = "self"
    return result


# --------------------------------------------------------------------------- #
# Test dispatch
# --------------------------------------------------------------------------- #
@router.post("/test", summary="Create and dispatch a real test notification")
def send_test_notification(payload: TestNotification, request: Request, db: Session = Depends(get_db),
                           user: User = Depends(require_permissions("notification:read"))) -> dict:
    channels = tuple(dict.fromkeys(payload.channels or [payload.channel]))
    created = notification_service.notify(
        db,
        user=user,
        title=payload.title,
        body=payload.body,
        category=payload.category,
        channels=channels,
        template="notification.test",
        payload={"test": True, "requested_channels": list(channels), "requested_at": utcnow().isoformat()},
    )
    db.flush()

    deliveries: list[dict] = []
    for row in created:
        delivery = dict((row.payload or {}).get("delivery") or {})
        provider = delivery.get("provider")
        status = delivery.get("status")
        simulated = bool(delivery.get("simulated")) or provider == "console" or status == "simulated"
        deliveries.append({
            "notification_id": row.id,
            "channel": row.channel,
            "provider": provider,
            "status": status,
            "notification_status": row.status,
            "simulated": simulated,
            "label": ("simulated/console" if simulated else "provider delivery"),
            "detail": delivery.get("detail") or "",
        })

    meta = client_meta(request)
    audit_service.record(
        db,
        action="notification.test_dispatched",
        entity_type="notification",
        entity_id=created[0].id if created else user.id,
        actor=user,
        after={"channels": list(channels), "delivery": deliveries},
        ip_address=meta.ip,
        request_id=meta.request_id,
    )
    db.commit()
    for row in created:
        db.refresh(row)

    return {
        "user_id": user.id,
        "requested_channels": list(channels),
        "dispatched": len(created),
        "deliveries": deliveries,
        "notifications": [_notification_view(row) for row in created],
        "channel_labels": {channel: CHANNEL_DELIVERY_LABEL.get(channel) for channel in channels},
        "unread": notification_service.unread_count(db, user.id),
        "is_test": True,
        "checked_at": utcnow().isoformat(),
    }
