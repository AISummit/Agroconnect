"""Password hashing, JWT access tokens and opaque refresh tokens.

Argon2id is used when ``argon2-cffi`` is installed (it is a pinned runtime
dependency); PBKDF2-SHA256 is a standards-compliant fallback so the platform
still boots in constrained environments.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt

from app.core.config import settings

_ALGO = "HS256"


try:  # pragma: no cover - import guard
    from argon2 import PasswordHasher
    from argon2.exceptions import InvalidHashError, VerifyMismatchError

    _hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
    ARGON2_AVAILABLE = True
except Exception:  # pragma: no cover
    ARGON2_AVAILABLE = False
    _hasher = None

_PBKDF2_ROUNDS = 260_000


def hash_password(password: str) -> str:
    if ARGON2_AVAILABLE:
        return _hasher.hash(password)
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _PBKDF2_ROUNDS)
    return "pbkdf2_sha256${}${}${}".format(
        _PBKDF2_ROUNDS,
        base64.b64encode(salt).decode(),
        base64.b64encode(digest).decode(),
    )


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    if stored.startswith("pbkdf2_sha256$"):
        try:
            _, rounds, salt_b64, digest_b64 = stored.split("$")
            salt = base64.b64decode(salt_b64)
            expected = base64.b64decode(digest_b64)
            actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, int(rounds))
            return hmac.compare_digest(expected, actual)
        except Exception:
            return False
    if ARGON2_AVAILABLE:
        try:
            return _hasher.verify(stored, password)
        except (VerifyMismatchError, InvalidHashError, Exception):
            return False
    return False


def needs_rehash(stored: str | None) -> bool:
    if not stored:
        return True
    if not ARGON2_AVAILABLE:
        return not stored.startswith("pbkdf2_sha256$")
    try:
        return _hasher.check_needs_rehash(stored)
    except Exception:
        return True


def _now() -> datetime:
    return datetime.now(timezone.utc)


def create_access_token(subject: str, *, role: str, extra: dict[str, Any] | None = None,
                        expires_minutes: int | None = None) -> tuple[str, datetime]:
    expires_at = _now() + timedelta(minutes=expires_minutes or settings.access_token_minutes)
    payload: dict[str, Any] = {
        "sub": subject,
        "role": role,
        "type": "access",
        "iat": int(_now().timestamp()),
        "exp": int(expires_at.timestamp()),
        "jti": secrets.token_urlsafe(12),
        "iss": settings.mfa_issuer,
    }
    if extra:
        payload.update(extra)
    token = jwt.encode(payload, settings.jwt_secret, algorithm=_ALGO)
    return token, expires_at


def decode_token(token: str, *, expected_type: str = "access") -> dict[str, Any]:
    payload = jwt.decode(token, settings.jwt_secret, algorithms=[_ALGO], issuer=settings.mfa_issuer)
    if payload.get("type") != expected_type:
        raise jwt.InvalidTokenError(f"expected {expected_type} token")
    return payload


def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def generate_otp(length: int = 6) -> str:
    return "".join(str(secrets.randbelow(10)) for _ in range(length))


def constant_time_compare(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def sign_payload(payload: bytes, secret: str, algorithm: str = "sha256") -> str:
    return hmac.new(secret.encode(), payload, getattr(hashlib, algorithm)).hexdigest()
