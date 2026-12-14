"""Authentication: registration, login, refresh rotation, OTP, password reset, MFA, sessions.

Security notes:
* Access tokens are short-lived JWTs; refresh tokens are opaque, hashed at rest and
  rotated on every use (reuse of a revoked token is rejected).
* Login failures are counted per user and lock the account for a cooling period.
* OTP codes are stored hashed, single-use and attempt-limited.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.constants import (
    BUYER_ROLES,
    ROLE_ADMIN,
    ROLE_COOPERATIVE_MANAGER,
    ROLE_FARMER,
    ROLE_SUPPORT,
    ROLE_TRANSPORTER,
)
from app.core.config import settings
from app.core.db import get_db
from app.core.deps import ClientMeta, client_meta, get_current_user, user_permissions
from app.core.errors import AuthenticationError, ConflictError, NotFoundError, PermissionDenied, ValidationFailed
from app.core.security import (
    constant_time_compare,
    create_access_token,
    generate_otp,
    hash_password,
    hash_token,
    needs_rehash,
    new_refresh_token,
    verify_password,
)
from app.models import (
    BuyerProfile,
    Cooperative,
    FarmerProfile,
    OtpCode,
    RefreshToken,
    Transporter,
    User,
    utcnow,
)
from app.schemas.auth import (
    LoginIn,
    LogoutIn,
    MfaDisableIn,
    MfaEnableOut,
    MfaStatusOut,
    MfaVerifyIn,
    OtpIssuedOut,
    PasswordForgotIn,
    PasswordResetIn,
    PasswordResetOut,
    PermissionsOut,
    RefreshIn,
    RegisterIn,
    SessionOut,
    TokenOut,
    UserPublic,
    VerificationPurpose,
    VerifyConfirmIn,
    VerifyRequestIn,
)
from app.services import audit, messaging
from app.services.notifications import notify

router = APIRouter()

STAFF_ROLES = [ROLE_ADMIN, ROLE_SUPPORT]
OTP_PURPOSE = {"email": "email_verify", "phone": "phone_verify"}
OTP_TTL_MINUTES = 10
OTP_MAX_ATTEMPTS = 5
RESET_TTL_MINUTES = 30


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _find_user(db: Session, identifier: str) -> User | None:
    identifier = identifier.strip()
    user = db.execute(select(User).where(User.email == identifier.lower())).scalar_one_or_none()
    if user is None:
        user = db.execute(select(User).where(User.phone == identifier)).scalar_one_or_none()
    if user is None:
        # tolerate local-format phone numbers (0803... -> +234803...)
        digits = "".join(ch for ch in identifier if ch.isdigit())
        if len(digits) >= 10:
            for candidate in (f"+234{digits[-10:]}", f"+234{digits}", digits):
                user = db.execute(select(User).where(User.phone == candidate)).scalar_one_or_none()
                if user is not None:
                    break
    return user


def _issue_tokens(db: Session, user: User, *, meta: ClientMeta | None = None,
                  rotated_from: str | None = None) -> TokenOut:
    access_token, expires_at = create_access_token(user.id, role=user.role)
    raw_refresh = new_refresh_token()
    refresh_expires = utcnow() + timedelta(days=settings.refresh_token_days)
    record = RefreshToken(
        user_id=user.id,
        token_hash=hash_token(raw_refresh),
        expires_at=refresh_expires,
        rotated_from=rotated_from,
        user_agent=(meta.user_agent if meta else None),
        ip_address=(meta.ip if meta else None),
    )
    db.add(record)
    db.flush()
    return TokenOut(
        access_token=access_token,
        refresh_token=raw_refresh,
        expires_at=expires_at,
        refresh_expires_at=refresh_expires,
        user=UserPublic.model_validate(user),
    )


def _revoke_all(db: Session, user_id: str) -> int:
    tokens = db.execute(
        select(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
    ).scalars().all()
    now = utcnow()
    for token in tokens:
        token.revoked_at = now
    return len(tokens)


def _totp(secret: str, at: int | None = None, step: int = 30, digits: int = 6) -> str:
    padded = secret + "=" * ((8 - len(secret) % 8) % 8)
    key = base64.b32decode(padded)
    counter = int((at if at is not None else time.time()) // step)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(value).rjust(digits, "0")


def _verify_totp(secret: str, code: str, window: int = 1) -> bool:
    now = int(time.time())
    code = (code or "").strip()
    return any(constant_time_compare(_totp(secret, now + offset * 30), code) for offset in range(-window, window + 1))


def _register_profile_stub(db: Session, user: User, payload: RegisterIn) -> None:
    if user.role in (ROLE_FARMER, ROLE_COOPERATIVE_MANAGER):
        cooperative_id = None
        if payload.cooperative_code:
            coop = db.execute(
                select(Cooperative).where(Cooperative.code == payload.cooperative_code.strip().upper())
            ).scalar_one_or_none()
            if coop is None:
                raise ValidationFailed(f"Unknown cooperative code '{payload.cooperative_code}'")
            cooperative_id = coop.id
        profile = FarmerProfile(
            user_id=user.id,
            cooperative_id=cooperative_id,
            farm_size_ha=payload.farm_size_ha,
            primary_crops=payload.primary_crops or [],
            verification_status="pending",
        )
        db.add(profile)
        if cooperative_id:
            coop = db.get(Cooperative, cooperative_id)
            if coop is not None:
                coop.member_count = (coop.member_count or 0) + 1
    elif user.role in BUYER_ROLES:
        db.add(
            BuyerProfile(
                user_id=user.id,
                business_name=payload.business_name or payload.company_name or payload.full_name,
                business_type=payload.business_type or user.role,
                state=user.state or "Kwara",
                lga=user.lga,
                verification_status="pending",
            )
        )
    elif user.role == ROLE_TRANSPORTER:
        db.add(
            Transporter(
                user_id=user.id,
                company_name=payload.company_name or payload.business_name or f"{payload.full_name} Transport",
                state=user.state or "Kwara",
                lga=user.lga,
                verification_status="pending",
            )
        )


@router.post("/register", response_model=TokenOut, status_code=status.HTTP_201_CREATED,
             summary="Register a new account and return a session")
def register(
    payload: RegisterIn,
    db: Session = Depends(get_db),
    meta: ClientMeta = Depends(client_meta),
):
    email = payload.email.lower() if payload.email else None
    phone = payload.phone.strip() if payload.phone else None
    if email and db.execute(select(User).where(User.email == email)).scalar_one_or_none():
        raise ConflictError("An account already exists with this email", code="email_taken")
    if phone and db.execute(select(User).where(User.phone == phone)).scalar_one_or_none():
        raise ConflictError("An account already exists with this phone number", code="phone_taken")

    user = User(
        email=email,
        phone=phone,
        full_name=payload.full_name.strip(),
        role=payload.role,
        password_hash=hash_password(payload.password),
        locale=payload.locale,
        state=payload.state,
        lga=payload.lga,
        preferences={"language": payload.locale, "low_data_mode": False},
        extra={},
    )
    db.add(user)
    db.flush()
    _register_profile_stub(db, user, payload)
    audit.record(db, action="auth.register", entity_type="user", entity_id=user.id, actor=user,
                 after={"role": user.role, "email": email, "phone": phone}, ip_address=meta.ip,
                 user_agent=meta.user_agent, request_id=meta.request_id)
    notify(
        db,
        user=user,
        title="Welcome to AGROCONNECT AI",
        body=(
            "Your account is created. Complete verification to unlock transactions; "
            "your role is " + user.role.replace("_", " ") + "."
        ),
        category="account",
        channels=("in_app",),
        template="account.welcome",
        dedupe_key=f"welcome:{user.id}",
    )
    tokens = _issue_tokens(db, user, meta=meta)
    db.commit()
    return tokens


@router.post("/login", response_model=TokenOut, summary="Login with email or phone and password")
def login(payload: LoginIn, db: Session = Depends(get_db), meta: ClientMeta = Depends(client_meta)):
    user = _find_user(db, payload.identifier)
    if user is None or user.deleted_at is not None:
        raise AuthenticationError("Invalid credentials", code="invalid_credentials")

    extra = dict(user.extra or {})
    locked_until = _aware(_parse_dt(extra.get("locked_until")))
    if locked_until and locked_until > utcnow():
        raise AuthenticationError(
            f"Account locked until {locked_until.isoformat()} after repeated failed logins",
            code="account_locked",
            status_code=status.HTTP_423_LOCKED,
        )

    if not verify_password(payload.password, user.password_hash):
        failures = int(extra.get("failed_logins", 0)) + 1
        extra["failed_logins"] = failures
        if failures >= settings.max_login_attempts:
            extra["locked_until"] = (utcnow() + timedelta(minutes=settings.login_lockout_minutes)).isoformat()
            extra["failed_logins"] = 0
        user.extra = extra
        audit.record(db, action="auth.login_failed", entity_type="user", entity_id=user.id,
                     ip_address=meta.ip, user_agent=meta.user_agent, request_id=meta.request_id,
                     after={"failures": failures})
        db.commit()
        raise AuthenticationError("Invalid credentials", code="invalid_credentials")

    if user.mfa_enabled:
        if not payload.otp_code:
            raise AuthenticationError("MFA code required", code="mfa_required", status_code=status.HTTP_401_UNAUTHORIZED)
        if not user.mfa_secret or not _verify_totp(user.mfa_secret, payload.otp_code):
            raise AuthenticationError("Invalid MFA code", code="mfa_invalid")

    if not user.is_active or user.suspended_at is not None:
        raise PermissionDenied("Account is suspended", code="account_inactive")

    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(payload.password)
    user.extra = {k: v for k, v in extra.items() if k not in {"failed_logins", "locked_until"}}
    user.last_login_at = utcnow()
    tokens = _issue_tokens(db, user, meta=meta)
    audit.record(db, action="auth.login", entity_type="user", entity_id=user.id, actor=user,
                 ip_address=meta.ip, user_agent=meta.user_agent, request_id=meta.request_id)
    db.commit()
    return tokens


def _parse_dt(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


@router.post("/refresh", response_model=TokenOut, summary="Rotate a refresh token into a new session")
def refresh(payload: RefreshIn, db: Session = Depends(get_db), meta: ClientMeta = Depends(client_meta)):
    token_hash = hash_token(payload.refresh_token)
    record = db.execute(select(RefreshToken).where(RefreshToken.token_hash == token_hash)).scalar_one_or_none()
    if record is None:
        raise AuthenticationError("Unknown refresh token", code="invalid_refresh_token")
    if record.revoked_at is not None:
        # Possible token reuse: revoke the whole family defensively.
        _revoke_all(db, record.user_id)
        db.commit()
        raise AuthenticationError("Refresh token already used", code="refresh_token_reused")
    if _aware(record.expires_at) <= utcnow():
        raise AuthenticationError("Refresh token expired", code="refresh_token_expired")
    user = db.get(User, record.user_id)
    if user is None or not user.is_active or user.suspended_at is not None:
        raise PermissionDenied("Account is not active", code="account_inactive")
    record.revoked_at = utcnow()
    tokens = _issue_tokens(db, user, meta=meta, rotated_from=record.id)
    audit.record(db, action="auth.refresh", entity_type="user", entity_id=user.id, actor=user,
                 ip_address=meta.ip, request_id=meta.request_id)
    db.commit()
    return tokens


@router.post("/logout", summary="Revoke one or all refresh tokens")
def logout(
    payload: LogoutIn | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    meta: ClientMeta = Depends(client_meta),
):
    revoked = 0
    if payload and payload.refresh_token and not payload.all_devices:
        record = db.execute(
            select(RefreshToken).where(
                RefreshToken.token_hash == hash_token(payload.refresh_token), RefreshToken.user_id == user.id
            )
        ).scalar_one_or_none()
        if record is not None and record.revoked_at is None:
            record.revoked_at = utcnow()
            revoked = 1
    else:
        revoked = _revoke_all(db, user.id)
    audit.record(db, action="auth.logout", entity_type="user", entity_id=user.id, actor=user,
                 after={"revoked": revoked}, ip_address=meta.ip, request_id=meta.request_id)
    db.commit()
    return {"logged_out": True, "revoked_sessions": revoked}


@router.post("/verify/request", response_model=OtpIssuedOut, summary="Send a verification code")
def verify_request(
    payload: VerifyRequestIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    identifier = payload.identifier or (user.email if payload.purpose == "email" else user.phone)
    if not identifier:
        raise ValidationFailed(f"No {payload.purpose} address on this account")
    if payload.purpose == "email" and user.email and identifier.lower() != user.email.lower():
        raise ValidationFailed("Only your own email address can be verified")
    if payload.purpose == "phone" and user.phone and identifier != user.phone:
        raise ValidationFailed("Only your own phone number can be verified")

    code = generate_otp()
    otp = OtpCode(
        user_id=user.id,
        identifier=identifier,
        purpose=OTP_PURPOSE[payload.purpose],
        code_hash=hash_token(code),
        expires_at=utcnow() + timedelta(minutes=OTP_TTL_MINUTES),
    )
    db.add(otp)
    db.flush()

    channel = payload.channel or ("email" if payload.purpose == "email" else "sms")
    if payload.purpose == "email":
        delivery = dict(messaging.send_email(identifier, "Your AGROCONNECT AI verification code",
                                             f"Your verification code is {code}. It expires in {OTP_TTL_MINUTES} minutes."))
    else:
        delivery = dict(messaging.send_sms(identifier, f"AGROCONNECT AI verification code: {code}"))
    audit.record(db, action="auth.verify_requested", entity_type="user", entity_id=user.id, actor=user,
                 after={"purpose": payload.purpose, "channel": channel})
    db.commit()
    return OtpIssuedOut(
        identifier=identifier,
        purpose=payload.purpose,
        channel=channel,
        expires_at=otp.expires_at,
        delivery=delivery,
        demo_code=code if settings.demo_mode else None,
        is_demo=settings.demo_mode,
    )


@router.post("/verify/confirm", response_model=UserPublic, summary="Confirm a verification code")
def verify_confirm(
    payload: VerifyConfirmIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    purpose = OTP_PURPOSE[payload.purpose]
    identifier = payload.identifier or (user.email if payload.purpose == "email" else user.phone)
    if not identifier:
        raise ValidationFailed(f"No {payload.purpose} address on this account")
    otp = db.execute(
        select(OtpCode)
        .where(
            OtpCode.user_id == user.id,
            OtpCode.identifier == identifier,
            OtpCode.purpose == purpose,
            OtpCode.consumed_at.is_(None),
        )
        .order_by(OtpCode.created_at.desc())
    ).scalars().first()
    if otp is None:
        raise ValidationFailed("No verification code was requested", code="otp_missing")
    if _aware(otp.expires_at) <= utcnow():
        raise ValidationFailed("Verification code expired", code="otp_expired")
    if otp.attempts >= OTP_MAX_ATTEMPTS:
        raise ValidationFailed("Too many attempts for this code", code="otp_attempt_limit")
    otp.attempts += 1
    if not constant_time_compare(otp.code_hash, hash_token(payload.code.strip())):
        db.commit()
        raise ValidationFailed("Incorrect verification code", code="otp_invalid")

    otp.consumed_at = utcnow()
    user.is_verified = True
    user.verification_status = "verified"
    if payload.purpose == "email":
        # keep an explicit record even though email is the login identifier
        user.extra = {**(user.extra or {}), "email_verified_at": utcnow().isoformat()}
    else:
        user.extra = {**(user.extra or {}), "phone_verified_at": utcnow().isoformat()}
    audit.record(db, action="auth.verified", entity_type="user", entity_id=user.id, actor=user,
                 after={"purpose": payload.purpose})
    notify(db, user=user, title="Account verified", body="Your account contact has been verified.",
           category="account", template="account.verified", dedupe_key=f"verified:{user.id}:{payload.purpose}")
    db.commit()
    return UserPublic.model_validate(user)


@router.post("/password/forgot", response_model=PasswordResetOut, summary="Start a password reset")
def password_forgot(payload: PasswordForgotIn, db: Session = Depends(get_db)):
    user = _find_user(db, payload.identifier)
    raw_token = secrets.token_urlsafe(32)
    if user is not None:
        user.reset_token_hash = hash_token(raw_token)
        user.reset_token_expires_at = utcnow() + timedelta(minutes=RESET_TTL_MINUTES)
        audit.record(db, action="auth.password_reset_requested", entity_type="user", entity_id=user.id, actor=user)
        if user.email:
            messaging.send_email(user.email, "AGROCONNECT AI password reset",
                                 f"Use this reset token within {RESET_TTL_MINUTES} minutes: {raw_token}")
        db.commit()
    # Never reveal whether an account exists.
    return PasswordResetOut(
        reset=True,
        sessions_revoked=0,
        demo_reset_token=raw_token if (settings.demo_mode and user is not None) else None,
        is_demo=settings.demo_mode and user is not None,
    )


@router.post("/password/reset", response_model=PasswordResetOut, summary="Complete a password reset")
def password_reset(payload: PasswordResetIn, db: Session = Depends(get_db)):
    token_hash = hash_token(payload.token.strip())
    user = db.execute(select(User).where(User.reset_token_hash == token_hash)).scalar_one_or_none()
    if user is None:
        raise ValidationFailed("Invalid reset token", code="reset_token_invalid")
    if _aware(user.reset_token_expires_at) is None or _aware(user.reset_token_expires_at) <= utcnow():
        raise ValidationFailed("Reset token expired", code="reset_token_expired")
    user.password_hash = hash_password(payload.new_password)
    user.reset_token_hash = None
    user.reset_token_expires_at = None
    user.extra = {k: v for k, v in (user.extra or {}).items() if k not in {"failed_logins", "locked_until"}}
    revoked = _revoke_all(db, user.id)
    audit.record(db, action="auth.password_reset", entity_type="user", entity_id=user.id, actor=user,
                 after={"sessions_revoked": revoked})
    db.commit()
    return PasswordResetOut(reset=True, sessions_revoked=revoked)


@router.post("/mfa/enable", response_model=MfaEnableOut, summary="Generate a TOTP secret for MFA")
def mfa_enable(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    secret = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
    user.extra = {**(user.extra or {}), "mfa_pending_secret": secret}
    label = user.email or user.phone or user.id
    uri = f"otpauth://totp/{settings.mfa_issuer.replace(' ', '%20')}:{label}?secret={secret}&issuer={settings.mfa_issuer.replace(' ', '%20')}&algorithm=SHA1&digits=6&period=30"
    audit.record(db, action="auth.mfa_enable_requested", entity_type="user", entity_id=user.id, actor=user)
    db.commit()
    return MfaEnableOut(secret=secret, provisioning_uri=uri, issuer=settings.mfa_issuer,
                        enabled=user.mfa_enabled)


@router.post("/mfa/verify", response_model=MfaStatusOut, summary="Confirm MFA with a TOTP code")
def mfa_verify(payload: MfaVerifyIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    secret = (user.extra or {}).get("mfa_pending_secret") or user.mfa_secret
    if not secret:
        raise ValidationFailed("Call /auth/mfa/enable first", code="mfa_not_started")
    if not _verify_totp(secret, payload.code):
        raise ValidationFailed("Invalid TOTP code", code="mfa_invalid")
    extra = dict(user.extra or {})
    extra.pop("mfa_pending_secret", None)
    user.extra = extra
    user.mfa_secret = secret
    user.mfa_enabled = True
    audit.record(db, action="auth.mfa_enabled", entity_type="user", entity_id=user.id, actor=user)
    db.commit()
    return MfaStatusOut(mfa_enabled=True, secret_preview=secret[:4] + "...")


@router.post("/mfa/disable", response_model=MfaStatusOut, summary="Disable MFA (password required)")
def mfa_disable(payload: MfaDisableIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if not verify_password(payload.password, user.password_hash):
        raise AuthenticationError("Password is incorrect", code="invalid_credentials")
    if payload.code and user.mfa_secret and not _verify_totp(user.mfa_secret, payload.code):
        raise ValidationFailed("Invalid TOTP code", code="mfa_invalid")
    user.mfa_enabled = False
    user.mfa_secret = None
    audit.record(db, action="auth.mfa_disabled", entity_type="user", entity_id=user.id, actor=user)
    db.commit()
    return MfaStatusOut(mfa_enabled=False)


@router.get("/sessions", response_model=list[SessionOut], summary="List active sessions")
def list_sessions(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    now = utcnow()
    rows = db.execute(
        select(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None),
               RefreshToken.expires_at > now)
        .order_by(RefreshToken.created_at.desc())
    ).scalars().all()
    sessions = [SessionOut.model_validate(row) for row in rows]
    if sessions:
        sessions[0].current = True
    return sessions


@router.delete("/sessions/{session_id}", summary="Revoke one session")
def revoke_session(session_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    record = db.get(RefreshToken, session_id)
    if record is None or record.user_id != user.id:
        raise NotFoundError("Session not found")
    record.revoked_at = record.revoked_at or utcnow()
    audit.record(db, action="auth.session_revoked", entity_type="refresh_token", entity_id=record.id, actor=user)
    db.commit()
    return {"revoked": True, "session_id": record.id}


@router.get("/permissions", response_model=PermissionsOut, summary="Effective permissions for the caller")
def permissions(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    held = sorted(user_permissions(db, user))
    return PermissionsOut(role=user.role, permissions=held, count=len(held))
