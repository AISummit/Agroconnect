"""Authentication service: registration, login, JWT/refresh rotation, OTP, TOTP MFA.

Design notes
------------
* One role-aware registration path creates the matching profile stub
  (farmer / buyer / transporter / storage provider) inside the same transaction.
* Access tokens are short-lived JWTs (``app.core.security.create_access_token``);
  refresh tokens are opaque random strings whose SHA-256 hash is stored in
  ``refresh_tokens``. Rotation revokes the old row and records ``rotated_from``.
  Presenting an already-revoked refresh token is treated as *reuse*: every active
  session for that user is revoked so a stolen token cannot be replayed.
* Login lockout is stored on the user row (``extra['failed_logins']`` /
  ``extra['lockout_until']``) so it works without Redis.
* Email/phone verification uses one-time ``OtpCode`` rows (hashed codes).
* MFA is standard RFC 6238 TOTP (HMAC-SHA1, 30s step, 6 digits) implemented with
  ``hmac``/``hashlib`` only - no third-party OTP package - and verified with a
  +/-1 step window.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.constants import (
    BUYER_ROLES,
    ROLE_BUYER,
    ROLE_STORAGE_PROVIDER,
    ROLE_TRANSPORTER,
    SELLER_ROLES,
    VERIFICATION_PENDING,
    VERIFICATION_VERIFIED,
)
from app.core.config import settings
from app.core.errors import AuthenticationError, ConflictError, NotFoundError, PermissionDenied, ValidationFailed
from app.core.security import (
    constant_time_compare,
    create_access_token,
    generate_otp,
    hash_password,
    hash_token,
    new_refresh_token,
    sign_payload,
    verify_password,
)
from app.models import (
    BuyerProfile,
    Cooperative,
    FarmerProfile,
    OtpCode,
    RefreshToken,
    StorageProvider,
    Transporter,
    User,
    utcnow,
)
from app.services import audit

OTP_TTL_MINUTES = 10
OTP_MAX_ATTEMPTS = 5
RESET_TTL_MINUTES = 60

PURPOSE_EMAIL = "email_verify"
PURPOSE_PHONE = "phone_verify"
_PURPOSE_MAP = {"email": PURPOSE_EMAIL, "phone": PURPOSE_PHONE}
_VERIFY_PURPOSES = {PURPOSE_EMAIL, PURPOSE_PHONE}


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _meta_kwargs(meta: Any) -> dict[str, Any]:
    if meta is None:
        return {}
    return {
        "ip_address": getattr(meta, "ip", None),
        "user_agent": getattr(meta, "user_agent", None),
        "request_id": getattr(meta, "request_id", None),
    }


def normalize_phone(phone: str | None) -> str | None:
    """Normalise Nigerian numbers to ``+234`` form; keep other input digits."""
    if not phone:
        return None
    digits = "".join(ch for ch in phone if ch.isdigit() or ch == "+")
    if digits.startswith("+"):
        return digits
    if digits.startswith("234"):
        return f"+{digits}"
    if digits.startswith("0") and len(digits) == 11:
        return f"+234{digits[1:]}"
    return digits


def find_user(db: Session, identifier: str) -> User | None:
    """Look a user up by email (case-insensitive) or phone (normalised)."""
    if not identifier:
        return None
    ident = identifier.strip()
    if "@" in ident:
        return db.execute(select(User).where(func.lower(User.email) == ident.lower())).scalar_one_or_none()
    normalised = normalize_phone(ident)
    if normalised:
        user = db.execute(select(User).where(User.phone == normalised)).scalar_one_or_none()
        if user:
            return user
        user = db.execute(select(User).where(User.phone == ident)).scalar_one_or_none()
        if user:
            return user
    return db.execute(select(User).where(func.lower(User.email) == ident.lower())).scalar_one_or_none()


def _json_extra(user: User, **changes: Any) -> None:
    user.extra = {**(user.extra or {}), **changes}


def _lockout_state(user: User) -> dict[str, Any]:
    extra = user.extra or {}
    failures = int(extra.get("failed_logins") or 0)
    until = extra.get("lockout_until")
    locked_until = None
    if until:
        try:
            locked_until = _aware(datetime.fromisoformat(until))
        except ValueError:
            locked_until = None
    return {"failed_logins": failures, "locked_until": locked_until}


def _ensure_active(user: User) -> None:
    if user.deleted_at is not None or not user.is_active:
        raise PermissionDenied("Account is not active", code="account_inactive")
    if user.suspended_at is not None:
        raise PermissionDenied(
            user.suspension_reason or "Account is suspended",
            code="account_suspended",
            details={"suspended_at": user.suspended_at.isoformat() if user.suspended_at else None},
        )


# --------------------------------------------------------------------------- #
# Registration
# --------------------------------------------------------------------------- #
def register(db: Session, payload: Any, meta: Any = None) -> User:
    email = str(payload.email).lower() if payload.email else None
    phone = normalize_phone(payload.phone)
    if email and db.execute(select(User).where(func.lower(User.email) == email)).scalar_one_or_none():
        raise ConflictError("An account with this email already exists", code="email_taken")
    if phone and db.execute(select(User).where(User.phone == phone)).scalar_one_or_none():
        raise ConflictError("An account with this phone number already exists", code="phone_taken")
    if len(payload.password) < settings.password_min_length:
        raise ValidationFailed(f"Password must be at least {settings.password_min_length} characters")

    user = User(
        email=email,
        phone=phone,
        full_name=payload.full_name.strip(),
        role=payload.role,
        password_hash=hash_password(payload.password),
        locale=payload.locale or "en",
        state=payload.state,
        lga=payload.lga,
        is_active=True,
        is_verified=False,
        verification_status=VERIFICATION_PENDING,
        preferences={
            "language": payload.locale or "en",
            "notification_flags": {
                "orders": True, "matches": True, "market": True, "alerts": True,
                "whatsapp": True, "sms": "critical", "email": True, "push": False,
            },
            "low_data_mode": False,
        },
        extra={"registration_role": payload.role},
    )
    db.add(user)
    db.flush()

    _create_role_profile(db, user, payload)

    audit.record(
        db, action="auth.registered", entity_type="user", entity_id=user.id, actor=user,
        after={"email": email, "phone": phone, "role": user.role}, **_meta_kwargs(meta),
    )
    db.commit()
    db.refresh(user)
    return user


def _create_role_profile(db: Session, user: User, payload: Any) -> None:
    """Role-aware profile stub, so every account has a usable profile row."""
    cooperative_id = None
    if getattr(payload, "cooperative_code", None):
        coop = db.execute(
            select(Cooperative).where(Cooperative.code == payload.cooperative_code)
        ).scalar_one_or_none()
        if coop is None:
            raise ValidationFailed(f"Unknown cooperative code '{payload.cooperative_code}'")
        cooperative_id = coop.id

    if user.role in SELLER_ROLES:
        db.add(
            FarmerProfile(
                user_id=user.id,
                cooperative_id=cooperative_id,
                farm_size_ha=getattr(payload, "farm_size_ha", None),
                primary_crops=list(getattr(payload, "primary_crops", None) or []),
                verification_status=VERIFICATION_PENDING,
            )
        )
    elif user.role in BUYER_ROLES or user.role == ROLE_BUYER:
        db.add(
            BuyerProfile(
                user_id=user.id,
                business_name=(getattr(payload, "business_name", None) or user.full_name)[:160],
                business_type=(getattr(payload, "business_type", None) or user.role or "retailer")[:60],
                state=user.state or "Kwara",
                lga=user.lga,
                verification_status=VERIFICATION_PENDING,
            )
        )
    elif user.role == ROLE_TRANSPORTER:
        db.add(
            Transporter(
                user_id=user.id,
                company_name=(getattr(payload, "company_name", None) or user.full_name)[:160],
                state=user.state or "Kwara",
                lga=user.lga,
                verification_status=VERIFICATION_PENDING,
            )
        )
    elif user.role == ROLE_STORAGE_PROVIDER:
        db.add(
            StorageProvider(
                user_id=user.id,
                name=(getattr(payload, "company_name", None) or user.full_name)[:160],
                state=user.state or "Kwara",
                lga=user.lga,
            )
        )
    db.flush()


# --------------------------------------------------------------------------- #
# Tokens & sessions
# --------------------------------------------------------------------------- #
def issue_tokens(db: Session, user: User, meta: Any = None) -> dict[str, Any]:
    access_token, expires_at = create_access_token(
        user.id,
        role=user.role,
        extra={
            "email": user.email,
            "name": user.full_name,
            "verification": user.verification_status,
            "mfa": bool(user.mfa_enabled),
        },
    )
    raw_refresh = new_refresh_token()
    refresh_expires = _now() + timedelta(days=settings.refresh_token_days)
    token_row = RefreshToken(
        user_id=user.id,
        token_hash=hash_token(raw_refresh),
        expires_at=refresh_expires,
        user_agent=(getattr(meta, "user_agent", None) or "")[:255] or None,
        ip_address=getattr(meta, "ip", None),
    )
    db.add(token_row)
    db.flush()
    return {
        "access_token": access_token,
        "refresh_token": raw_refresh,
        "token_type": "bearer",
        "expires_at": expires_at,
        "refresh_expires_at": refresh_expires,
        "user": user,
        "refresh_token_id": token_row.id,
    }


def authenticate(db: Session, payload: Any, meta: Any = None) -> dict[str, Any]:
    identifier = payload.identifier.strip()
    user = find_user(db, identifier)

    if user is None:
        audit.record(
            db, action="auth.login_failed", entity_type="user", entity_id=None,
            after={"identifier": identifier, "reason": "unknown_identifier"}, **_meta_kwargs(meta),
        )
        db.commit()
        raise AuthenticationError("Invalid credentials", code="invalid_credentials")

    _ensure_active(user)

    state = _lockout_state(user)
    locked_until = state["locked_until"]
    if locked_until and locked_until > _now():
        retry_after = int((locked_until - _now()).total_seconds())
        raise AuthenticationError(
            "Too many failed attempts; account temporarily locked",
            code="account_locked",
            details={"retry_after_seconds": max(retry_after, 1), "locked_until": locked_until.isoformat()},
        )

    if not verify_password(payload.password, user.password_hash):
        failures = state["failed_logins"] + 1
        changes: dict[str, Any] = {"failed_logins": failures}
        locked = failures >= settings.max_login_attempts
        if locked:
            changes["lockout_until"] = (_now() + timedelta(minutes=settings.login_lockout_minutes)).isoformat()
        _json_extra(user, **changes)
        audit.record(
            db, action="auth.login_failed", entity_type="user", entity_id=user.id, actor=user,
            after={"identifier": identifier, "failed_logins": failures, "locked": locked}, **_meta_kwargs(meta),
        )
        db.commit()
        details = {"attempts_remaining": max(settings.max_login_attempts - failures, 0)}
        if locked:
            details["locked_until"] = (_now() + timedelta(minutes=settings.login_lockout_minutes)).isoformat()
        raise AuthenticationError(
            "Account locked after repeated failures" if locked else "Invalid credentials",
            code="account_locked" if locked else "invalid_credentials",
            details=details,
        )

    if user.mfa_enabled:
        code = (getattr(payload, "otp_code", None) or "").strip()
        if not code:
            raise AuthenticationError(
                "MFA code required", code="mfa_required",
                details={"mfa": True, "algorithm": "TOTP/SHA1", "digits": 6, "period_seconds": 30},
            )
        if not verify_totp(user.mfa_secret or "", code):
            audit.record(
                db, action="auth.mfa_failed", entity_type="user", entity_id=user.id, actor=user,
                after={"reason": "invalid_totp"}, **_meta_kwargs(meta),
            )
            db.commit()
            raise AuthenticationError("Invalid MFA code", code="mfa_invalid")

    _json_extra(user, failed_logins=0)
    user.extra = {k: v for k, v in (user.extra or {}).items() if k != "lockout_until"}
    user.last_login_at = _now()
    tokens = issue_tokens(db, user, meta)
    audit.record(
        db, action="auth.login", entity_type="user", entity_id=user.id, actor=user,
        after={"session_id": tokens["refresh_token_id"], "mfa": bool(user.mfa_enabled)}, **_meta_kwargs(meta),
    )
    db.commit()
    db.refresh(user)
    return tokens


def rotate_refresh(db: Session, raw_token: str, meta: Any = None) -> dict[str, Any]:
    token_hash = hash_token(raw_token)
    row = db.execute(select(RefreshToken).where(RefreshToken.token_hash == token_hash)).scalar_one_or_none()
    if row is None:
        raise AuthenticationError("Unknown refresh token", code="invalid_refresh_token")

    now = _now()
    if row.revoked_at is not None:
        # Reuse detection: the token was already rotated or revoked.
        revoked = _revoke_all(db, row.user_id, reason="refresh_reuse_detected", except_id=row.id)
        audit.record(
            db, action="auth.refresh_reuse_detected", entity_type="refresh_token", entity_id=row.id,
            after={"user_id": row.user_id, "revoked_sessions": revoked}, **_meta_kwargs(meta),
        )
        db.commit()
        raise AuthenticationError(
            "Refresh token already used; all sessions revoked for safety",
            code="refresh_reuse_detected",
            details={"revoked_sessions": revoked},
        )

    if _aware(row.expires_at) and _aware(row.expires_at) < now:
        row.revoked_at = now
        db.commit()
        raise AuthenticationError("Refresh token expired", code="refresh_expired")

    user = db.get(User, row.user_id)
    if user is None:
        raise AuthenticationError("User no longer exists", code="invalid_refresh_token")
    _ensure_active(user)

    row.revoked_at = now
    tokens = issue_tokens(db, user, meta)
    new_row = db.get(RefreshToken, tokens["refresh_token_id"])
    if new_row is not None:
        new_row.rotated_from = row.id
    audit.record(
        db, action="auth.refresh_rotated", entity_type="refresh_token", entity_id=tokens["refresh_token_id"],
        actor=user, after={"rotated_from": row.id}, **_meta_kwargs(meta),
    )
    db.commit()
    db.refresh(user)
    return tokens


def _revoke_all(db: Session, user_id: str, *, reason: str, except_id: str | None = None) -> int:
    rows = db.execute(
        select(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
    ).scalars().all()
    count = 0
    for row in rows:
        if except_id and row.id == except_id:
            continue
        row.revoked_at = _now()
        count += 1
    return count


def revoke_sessions(db: Session, user: User, raw_token: str | None = None, *, all_devices: bool = False,
                    meta: Any = None) -> int:
    if all_devices or not raw_token:
        count = _revoke_all(db, user.id, reason="logout_all")
    else:
        row = db.execute(
            select(RefreshToken).where(
                RefreshToken.token_hash == hash_token(raw_token), RefreshToken.user_id == user.id
            )
        ).scalar_one_or_none()
        if row is None:
            raise NotFoundError("Refresh token not found for this account", code="refresh_token_not_found")
        row.revoked_at = _now()
        count = 1
    audit.record(
        db, action="auth.logout", entity_type="user", entity_id=user.id, actor=user,
        after={"revoked": count, "all_devices": bool(all_devices or not raw_token)}, **_meta_kwargs(meta),
    )
    db.commit()
    return count


def list_sessions(db: Session, user: User) -> list[dict[str, Any]]:
    rows = db.execute(
        select(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None), RefreshToken.expires_at > _now())
        .order_by(RefreshToken.created_at.desc())
    ).scalars().all()
    return [
        {
            "id": row.id,
            "created_at": row.created_at,
            "expires_at": row.expires_at,
            "user_agent": row.user_agent,
            "ip_address": row.ip_address,
            "rotated_from": row.rotated_from,
            "current": False,
        }
        for row in rows
    ]


def revoke_session(db: Session, user: User, session_id: str, meta: Any = None) -> None:
    row = db.get(RefreshToken, session_id)
    if row is None or row.user_id != user.id:
        raise NotFoundError("Session not found", code="session_not_found")
    row.revoked_at = row.revoked_at or _now()
    audit.record(
        db, action="auth.session_revoked", entity_type="refresh_token", entity_id=row.id, actor=user,
        **_meta_kwargs(meta),
    )
    db.commit()


# --------------------------------------------------------------------------- #
# OTP verification (email / phone)
# --------------------------------------------------------------------------- #
def _identifier_for(user: User, purpose: str, identifier: str | None) -> str:
    if identifier:
        return identifier.strip()
    if purpose == PURPOSE_PHONE:
        if not user.phone:
            raise ValidationFailed("No phone number on this account")
        return user.phone
    if not user.email:
        raise ValidationFailed("No email address on this account")
    return user.email


def request_otp(db: Session, user: User, *, purpose_key: str, identifier: str | None = None,
                channel: str | None = None, meta: Any = None) -> dict[str, Any]:
    """Issue a 6-digit one-time code for email/phone verification or login step-up."""
    purpose = _PURPOSE_MAP.get(purpose_key, purpose_key)
    ident = _identifier_for(user, purpose, identifier)
    now = _now()

    # Invalidate previous outstanding codes for the same identifier/purpose.
    previous = db.execute(
        select(OtpCode).where(
            OtpCode.identifier == ident, OtpCode.purpose == purpose, OtpCode.consumed_at.is_(None)
        )
    ).scalars().all()
    for row in previous:
        row.consumed_at = now

    code = generate_otp(6)
    row = OtpCode(
        user_id=user.id,
        identifier=ident,
        purpose=purpose,
        code_hash=hash_token(f"{ident}:{code}"),
        expires_at=now + timedelta(minutes=OTP_TTL_MINUTES),
    )
    db.add(row)
    if purpose in _VERIFY_PURPOSES:
        user.verification_token_hash = row.code_hash
    db.flush()

    delivery: dict[str, Any] = {"status": "queued", "provider": "console", "detail": ""}
    try:  # best-effort delivery; never fail the request on a transport problem
        from app.services import messaging

        if (channel or ("sms" if purpose == PURPOSE_PHONE else "email")) == "sms":
            delivery = dict(messaging.send_sms(ident, f"AGROCONNECT AI verification code: {code}"))
        else:
            delivery = dict(messaging.send_email(ident, "AGROCONNECT AI verification code", f"Your code is {code}"))
    except Exception as exc:  # pragma: no cover - transport dependent
        delivery = {"status": "failed", "provider": "console", "detail": str(exc)}

    audit.record(
        db, action="auth.otp_requested", entity_type="otp_code", entity_id=row.id, actor=user,
        after={"purpose": purpose, "identifier": ident, "delivery": delivery.get("status")}, **_meta_kwargs(meta),
    )
    db.commit()
    return {
        "identifier": ident,
        "purpose": purpose,
        "channel": channel or ("sms" if purpose == PURPOSE_PHONE else "email"),
        "expires_at": row.expires_at,
        "delivery": delivery,
        "demo_code": code if settings.demo_mode else None,
        "is_demo": bool(settings.demo_mode),
    }


def confirm_otp(db: Session, user: User, *, purpose_key: str, code: str,
                identifier: str | None = None, meta: Any = None) -> dict[str, Any]:
    purpose = _PURPOSE_MAP.get(purpose_key, purpose_key)
    ident = _identifier_for(user, purpose, identifier)
    now = _now()
    row = db.execute(
        select(OtpCode)
        .where(OtpCode.identifier == ident, OtpCode.purpose == purpose, OtpCode.consumed_at.is_(None))
        .order_by(OtpCode.created_at.desc())
    ).scalars().first()
    if row is None:
        raise ValidationFailed("No pending verification code for this identifier", code="otp_not_found")
    if _aware(row.expires_at) < now:
        raise ValidationFailed("Verification code expired", code="otp_expired")
    if row.attempts >= OTP_MAX_ATTEMPTS:
        raise ValidationFailed("Too many attempts on this code", code="otp_attempts_exceeded")

    row.attempts += 1
    if not constant_time_compare(row.code_hash, hash_token(f"{ident}:{code.strip()}")):
        audit.record(
            db, action="auth.otp_failed", entity_type="otp_code", entity_id=row.id, actor=user,
            after={"purpose": purpose, "attempts": row.attempts}, **_meta_kwargs(meta),
        )
        db.commit()
        raise ValidationFailed("Incorrect verification code", code="otp_invalid",
                               details={"attempts": row.attempts, "max_attempts": OTP_MAX_ATTEMPTS})

    row.consumed_at = now
    user.verification_token_hash = None
    if purpose in _VERIFY_PURPOSES:
        user.is_verified = True
        user.verification_status = VERIFICATION_VERIFIED
    audit.record(
        db, action="auth.verified", entity_type="user", entity_id=user.id, actor=user,
        after={"purpose": purpose, "identifier": ident}, **_meta_kwargs(meta),
    )
    db.commit()
    db.refresh(user)
    return {"purpose": purpose, "identifier": ident, "is_verified": user.is_verified,
            "verification_status": user.verification_status}


# --------------------------------------------------------------------------- #
# Password reset
# --------------------------------------------------------------------------- #
def forgot_password(db: Session, identifier: str, meta: Any = None) -> dict[str, Any]:
    user = find_user(db, identifier)
    if user is None:
        # Do not leak account existence.
        return {"sent": True, "demo_reset_token": None, "identifier": identifier}
    raw = secrets.token_urlsafe(32)
    user.reset_token_hash = hash_token(raw)
    user.reset_token_expires_at = _now() + timedelta(minutes=RESET_TTL_MINUTES)
    audit.record(
        db, action="auth.password_reset_requested", entity_type="user", entity_id=user.id, actor=user,
        **_meta_kwargs(meta),
    )
    db.commit()
    try:  # best-effort delivery
        from app.services import messaging

        if user.email:
            messaging.send_email(user.email, "AGROCONNECT AI password reset",
                                 f"Use this single-use token to reset your password: {raw}")
    except Exception:  # pragma: no cover
        pass
    return {
        "sent": True,
        "identifier": identifier,
        "expires_at": user.reset_token_expires_at.isoformat(),
        "demo_reset_token": raw if settings.demo_mode else None,
        "is_demo": bool(settings.demo_mode),
    }


def reset_password(db: Session, token: str, new_password: str, meta: Any = None) -> dict[str, Any]:
    if len(new_password) < settings.password_min_length:
        raise ValidationFailed(f"Password must be at least {settings.password_min_length} characters")
    token_hash = hash_token(token.strip())
    user = db.execute(select(User).where(User.reset_token_hash == token_hash)).scalar_one_or_none()
    if user is None:
        raise ValidationFailed("Invalid or already used reset token", code="reset_token_invalid")
    if user.reset_token_expires_at and _aware(user.reset_token_expires_at) < _now():
        user.reset_token_hash = None
        db.commit()
        raise ValidationFailed("Reset token expired", code="reset_token_expired")

    user.password_hash = hash_password(new_password)
    user.reset_token_hash = None
    user.reset_token_expires_at = None
    _json_extra(user, failed_logins=0)
    revoked = _revoke_all(db, user.id, reason="password_reset")
    audit.record(
        db, action="auth.password_reset", entity_type="user", entity_id=user.id, actor=user,
        after={"sessions_revoked": revoked}, **_meta_kwargs(meta),
    )
    db.commit()
    return {"reset": True, "sessions_revoked": revoked}


def change_password(db: Session, user: User, current_password: str, new_password: str,
                    meta: Any = None) -> int:
    if not verify_password(current_password, user.password_hash):
        raise AuthenticationError("Current password is incorrect", code="invalid_current_password")
    if len(new_password) < settings.password_min_length:
        raise ValidationFailed(f"Password must be at least {settings.password_min_length} characters")
    if current_password == new_password:
        raise ValidationFailed("New password must differ from the current password")
    user.password_hash = hash_password(new_password)
    revoked = _revoke_all(db, user.id, reason="password_change")
    audit.record(
        db, action="auth.password_changed", entity_type="user", entity_id=user.id, actor=user,
        after={"sessions_revoked": revoked}, **_meta_kwargs(meta),
    )
    db.commit()
    return revoked


# --------------------------------------------------------------------------- #
# TOTP MFA (RFC 6238, HMAC-SHA1, 6 digits, 30 second step)
# --------------------------------------------------------------------------- #
TOTP_DIGITS = 6
TOTP_PERIOD = 30
TOTP_ALGORITHM = "SHA1"


def generate_totp_secret(length: int = 20) -> str:
    return base64.b32encode(secrets.token_bytes(length)).decode("ascii").rstrip("=")


def _totp_code(secret: str, counter: int, digits: int = TOTP_DIGITS) -> str:
    padded = secret + "=" * ((8 - len(secret) % 8) % 8)
    key = base64.b32decode(padded.upper(), casefold=True)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    chunk = digest[offset:offset + 4]
    value = struct.unpack(">I", chunk)[0] & 0x7FFFFFFF
    return str(value % (10 ** digits)).zfill(digits)


def totp_now(secret: str, at: datetime | None = None) -> str:
    at = at or _now()
    return _totp_code(secret, int(at.timestamp()) // TOTP_PERIOD)


def verify_totp(secret: str, code: str, *, window: int = 1, at: datetime | None = None) -> bool:
    """Verify a TOTP code allowing +/- ``window`` steps of clock drift."""
    if not secret or not code:
        return False
    candidate = "".join(ch for ch in str(code) if ch.isdigit())
    if len(candidate) != TOTP_DIGITS:
        return False
    at = at or _now()
    counter = int(at.timestamp()) // TOTP_PERIOD
    for offset in range(-window, window + 1):
        if hmac.compare_digest(_totp_code(secret, counter + offset), candidate):
            return True
    return False


def provisioning_uri(user: User, secret: str) -> str:
    issuer = settings.mfa_issuer
    label = (user.email or user.phone or user.id).replace(" ", "")
    return (
        f"otpauth://totp/{issuer}:{label}?secret={secret}&issuer={issuer}"
        f"&algorithm={TOTP_ALGORITHM}&digits={TOTP_DIGITS}&period={TOTP_PERIOD}"
    )


def enable_mfa(db: Session, user: User, meta: Any = None) -> dict[str, Any]:
    """Create (or replace) a pending TOTP secret; enabled only after verification."""
    secret = generate_totp_secret()
    user.mfa_secret = secret
    user.mfa_enabled = False
    audit.record(
        db, action="auth.mfa_secret_issued", entity_type="user", entity_id=user.id, actor=user,
        after={"algorithm": TOTP_ALGORITHM, "digits": TOTP_DIGITS, "period": TOTP_PERIOD},
        **_meta_kwargs(meta),
    )
    db.commit()
    return {
        "secret": secret,
        "provisioning_uri": provisioning_uri(user, secret),
        "digits": TOTP_DIGITS,
        "period_seconds": TOTP_PERIOD,
        "algorithm": TOTP_ALGORITHM,
        "issuer": settings.mfa_issuer,
        "enabled": False,
    }


def verify_mfa_code(db: Session, user: User, code: str, meta: Any = None) -> dict[str, Any]:
    if not user.mfa_secret:
        raise ValidationFailed("Start MFA enrolment first (POST /auth/mfa/enable)", code="mfa_not_started")
    if not verify_totp(user.mfa_secret, code):
        raise ValidationFailed("Invalid TOTP code", code="mfa_invalid")
    user.mfa_enabled = True
    audit.record(
        db, action="auth.mfa_enabled", entity_type="user", entity_id=user.id, actor=user, **_meta_kwargs(meta),
    )
    db.commit()
    return {"mfa_enabled": True, "secret_preview": f"{user.mfa_secret[:4]}...{user.mfa_secret[-4:]}"}


def disable_mfa(db: Session, user: User, password: str, code: str | None = None,
                meta: Any = None) -> dict[str, Any]:
    if not verify_password(password, user.password_hash):
        raise AuthenticationError("Password is incorrect", code="invalid_current_password")
    if user.mfa_enabled and code and not verify_totp(user.mfa_secret or "", code):
        raise ValidationFailed("Invalid TOTP code", code="mfa_invalid")
    user.mfa_enabled = False
    user.mfa_secret = None
    audit.record(
        db, action="auth.mfa_disabled", entity_type="user", entity_id=user.id, actor=user, **_meta_kwargs(meta),
    )
    db.commit()
    return {"mfa_enabled": False, "secret_preview": None}


# --------------------------------------------------------------------------- #
# Effective permissions helper
# --------------------------------------------------------------------------- #
def effective_permissions(db: Session, user: User) -> list[str]:
    from app.core.deps import user_permissions

    return sorted(user_permissions(db, user))
