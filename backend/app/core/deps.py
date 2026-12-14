"""Authentication & authorization dependencies (server-side enforcement).

Permissions are resolved from ``app.constants.ROLE_PERMISSIONS`` and may be
extended by ``role_permissions`` rows so an administrator can grant a
permission at runtime without shipping code.
"""
from __future__ import annotations

from typing import Callable

import jwt
from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.constants import ROLE_ADMIN, ROLE_PERMISSIONS
from app.core.db import get_db
from app.core.errors import AuthenticationError, PermissionDenied
from app.core.security import decode_token
from app.models import RolePermission, User


def _extract_bearer(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise AuthenticationError("Missing or malformed Authorization header")
    return authorization.split(" ", 1)[1].strip()


def get_current_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    token = _extract_bearer(authorization)
    try:
        payload = decode_token(token)
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("Access token expired", code="token_expired") from exc
    except jwt.InvalidTokenError as exc:
        raise AuthenticationError("Invalid access token", code="invalid_token") from exc

    user = db.get(User, payload.get("sub"))
    if user is None:
        raise AuthenticationError("User no longer exists", code="invalid_token")
    if user.deleted_at is not None or not user.is_active or user.suspended_at is not None:
        raise PermissionDenied("Account is not active", code="account_inactive")
    return user


def get_optional_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User | None:
    if not authorization:
        return None
    try:
        return get_current_user(authorization=authorization, db=db)
    except (AuthenticationError, PermissionDenied):
        return None


def permissions_for(db: Session, role: str) -> set[str]:
    base = set(ROLE_PERMISSIONS.get(role, []))
    if role == ROLE_ADMIN:
        return base
    extra = db.execute(select(RolePermission.permission).where(RolePermission.role == role)).scalars().all()
    return base | set(extra)


def user_permissions(db: Session, user: User) -> set[str]:
    return permissions_for(db, user.role)


def require_permissions(*required: str) -> Callable[..., User]:
    """Dependency factory: every listed permission must be held."""

    def _dep(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> User:
        held = user_permissions(db, user)
        missing = [p for p in required if p not in held]
        if missing:
            raise PermissionDenied(
                f"Missing permission(s): {', '.join(missing)}",
                code="missing_permission",
                details={"required": list(required), "missing": missing},
            )
        return user

    return _dep


def require_roles(*roles: str) -> Callable[..., User]:
    def _dep(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles and user.role != ROLE_ADMIN:
            raise PermissionDenied(
                f"Role '{user.role}' is not allowed here",
                code="role_not_allowed",
                details={"allowed": list(roles)},
            )
        return user

    return _dep


class ClientMeta:
    """Request metadata captured for audit logs."""

    def __init__(self, request: Request):
        self.ip = request.client.host if request.client else None
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            self.ip = forwarded.split(",")[0].strip()
        self.user_agent = request.headers.get("user-agent", "")[:255]
        self.request_id = getattr(request.state, "request_id", None)


def client_meta(request: Request) -> ClientMeta:
    return ClientMeta(request)
