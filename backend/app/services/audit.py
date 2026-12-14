"""Audit trail writer. Every mutating service calls ``record`` before commit."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.models import AuditLog, User


def serialize(value: Any) -> Any:
    """JSON-safe projection used for audit before/after snapshots."""
    if isinstance(value, dict):
        return {k: serialize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [serialize(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def snapshot(obj: Any, fields: list[str] | None = None) -> dict[str, Any]:
    if obj is None:
        return {}
    if fields is None:
        fields = [c.key for c in obj.__table__.columns]  # type: ignore[attr-defined]
    return {f: serialize(getattr(obj, f, None)) for f in fields}


def record(
    db: Session,
    *,
    action: str,
    entity_type: str,
    entity_id: str | None = None,
    actor: User | None = None,
    before: dict | None = None,
    after: dict | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
    request_id: str | None = None,
) -> AuditLog:
    entry = AuditLog(
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        actor_id=actor.id if actor else None,
        actor_role=actor.role if actor else None,
        before=serialize(before) if before is not None else None,
        after=serialize(after) if after is not None else None,
        ip_address=ip_address,
        user_agent=user_agent[:255] if user_agent else None,
        request_id=request_id,
    )
    db.add(entry)
    return entry
