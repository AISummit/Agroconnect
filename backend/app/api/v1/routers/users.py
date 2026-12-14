"""User account endpoints: profile, avatar, password change, notification preferences."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, UploadFile
from sqlalchemy.orm import Session

from app.constants import ROLE_ADMIN, ROLE_SUPPORT
from app.core.db import get_db
from app.core.deps import ClientMeta, client_meta, get_current_user
from app.core.errors import AuthenticationError, PermissionDenied, ValidationFailed
from app.core.security import hash_password, verify_password
from app.models import RefreshToken, User, utcnow
from app.schemas.auth import UserPublic
from app.schemas.users import (
    AvatarOut,
    NotificationFlags,
    PasswordChangeIn,
    PasswordChangeOut,
    PreferencesIn,
    PreferencesOut,
    UserMeOut,
    UserUpdateIn,
)
from app.services import audit, storage

router = APIRouter()

STAFF_ROLES = (ROLE_ADMIN, ROLE_SUPPORT)
DEFAULT_FLAGS = NotificationFlags()


def _preferences(user: User) -> PreferencesOut:
    prefs: dict[str, Any] = user.preferences or {}
    raw_flags = prefs.get("notification_flags") or {}
    try:
        flags = NotificationFlags(**raw_flags)
    except Exception:
        flags = DEFAULT_FLAGS.model_copy()
    return PreferencesOut(
        language=prefs.get("language", user.locale or "en"),
        notification_flags=flags,
        low_data_mode=bool(prefs.get("low_data_mode", False)),
        timezone=prefs.get("timezone"),
        extra={k: v for k, v in prefs.items() if k not in {"language", "notification_flags", "low_data_mode", "timezone"}},
    )


@router.get("/me", response_model=UserMeOut, summary="Current user profile")
def read_me(user: User = Depends(get_current_user)):
    return UserMeOut(
        **UserPublic.model_validate(user).model_dump(),
        preferences=user.preferences or {},
        extra=user.extra or {},
        updated_at=user.updated_at,
        suspended_at=user.suspended_at,
        suspension_reason=user.suspension_reason,
    )


@router.patch("/me", response_model=UserMeOut, summary="Update own profile")
def update_me(
    payload: UserUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    meta: ClientMeta = Depends(client_meta),
):
    before = audit.snapshot(user, ["full_name", "phone", "state", "lga", "locale", "avatar_url"])
    data = payload.model_dump(exclude_unset=True)
    if "phone" in data and data["phone"]:
        from sqlalchemy import select

        clash = db.execute(
            select(User).where(User.phone == data["phone"], User.id != user.id)
        ).scalar_one_or_none()
        if clash is not None:
            raise ValidationFailed("That phone number is already registered")
    for field, value in data.items():
        setattr(user, field, value)
    if "locale" in data and data["locale"]:
        user.preferences = {**(user.preferences or {}), "language": data["locale"]}
    audit.record(db, action="user.updated", entity_type="user", entity_id=user.id, actor=user,
                 before=before, after=audit.snapshot(user, ["full_name", "phone", "state", "lga", "locale", "avatar_url"]),
                 ip_address=meta.ip, request_id=meta.request_id)
    db.commit()
    return read_me(user)


@router.post("/me/avatar", response_model=AvatarOut, summary="Upload a profile photo")
def upload_avatar(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    stored = storage.save_image(file, subdir="avatars")
    previous = user.avatar_url
    user.avatar_url = stored["url"]
    if previous and previous != stored["url"]:
        storage.delete_upload(previous)
    audit.record(db, action="user.avatar_updated", entity_type="user", entity_id=user.id, actor=user,
                 after={"avatar_url": stored["url"], "size_bytes": stored["size_bytes"]})
    db.commit()
    return AvatarOut(avatar_url=stored["url"], size_bytes=stored["size_bytes"],
                     content_type=stored["content_type"], storage=stored["storage"])


@router.post("/me/password", response_model=PasswordChangeOut, summary="Change own password")
def change_password(
    payload: PasswordChangeIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if not verify_password(payload.current_password, user.password_hash):
        raise AuthenticationError("Current password is incorrect", code="invalid_credentials")
    if payload.current_password == payload.new_password:
        raise ValidationFailed("New password must be different from the current password")
    user.password_hash = hash_password(payload.new_password)
    tokens = db.query(RefreshToken).filter(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None)).all()
    for token in tokens:
        token.revoked_at = utcnow()
    audit.record(db, action="user.password_changed", entity_type="user", entity_id=user.id, actor=user,
                 after={"sessions_revoked": len(tokens)})
    db.commit()
    return PasswordChangeOut(changed=True, sessions_revoked=len(tokens))


@router.get("/me/preferences", response_model=PreferencesOut, summary="Read notification preferences")
def read_preferences(user: User = Depends(get_current_user)):
    return _preferences(user)


@router.put("/me/preferences", response_model=PreferencesOut, summary="Update notification preferences")
def update_preferences(
    payload: PreferencesIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    prefs: dict[str, Any] = dict(user.preferences or {})
    data = payload.model_dump(exclude_unset=True)
    if "language" in data and data["language"]:
        prefs["language"] = data["language"]
        user.locale = data["language"]
    if "notification_flags" in data and payload.notification_flags is not None:
        prefs["notification_flags"] = payload.notification_flags.model_dump()
    if "low_data_mode" in data and data["low_data_mode"] is not None:
        prefs["low_data_mode"] = bool(data["low_data_mode"])
    if "timezone" in data:
        prefs["timezone"] = data["timezone"]
    if payload.extra:
        prefs.update(payload.extra)
    user.preferences = prefs
    audit.record(db, action="user.preferences_updated", entity_type="user", entity_id=user.id, actor=user,
                 after={"keys": sorted(prefs.keys())})
    db.commit()
    return _preferences(user)


@router.get("/{user_id}", response_model=UserPublic, summary="Read a public user profile")
def read_user(user_id: str, db: Session = Depends(get_db), current: User = Depends(get_current_user)):
    if user_id != current.id and current.role not in STAFF_ROLES:
        target = db.get(User, user_id)
        if target is None:
            from app.core.errors import NotFoundError

            raise NotFoundError("User not found")
    target = db.get(User, user_id)
    if target is None:
        from app.core.errors import NotFoundError

        raise NotFoundError("User not found")
    return UserPublic.model_validate(target)
