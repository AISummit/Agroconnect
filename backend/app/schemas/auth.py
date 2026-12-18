"""Auth schemas: registration, login, tokens, OTP, password reset, MFA, sessions."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

from app.constants import ALL_ROLES

VerificationPurpose = Literal["email", "phone"]


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class RegisterIn(BaseModel):
    role: str = Field(description=f"One of {', '.join(ALL_ROLES)}")
    full_name: str = Field(min_length=2, max_length=160)
    password: str = Field(min_length=8, max_length=128)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=32)
    state: str | None = Field(default=None, max_length=60)
    lga: str | None = Field(default=None, max_length=80)
    locale: Literal["en", "yo", "ha", "ig"] = "en"
    # Optional role-profile stub details
    business_name: str | None = Field(default=None, max_length=160)
    business_type: str | None = Field(default=None, max_length=60)
    company_name: str | None = Field(default=None, max_length=160)
    cooperative_code: str | None = Field(default=None, max_length=40)
    primary_crops: list[str] | None = None
    farm_size_ha: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _validate(self):
        if self.role not in ALL_ROLES:
            raise ValueError(f"role must be one of {', '.join(ALL_ROLES)}")
        if not self.email and not self.phone:
            raise ValueError("an email or a phone number is required")
        return self


class LoginIn(BaseModel):
    identifier: str = Field(min_length=3, max_length=255, description="Email address or phone number")
    password: str = Field(min_length=1, max_length=128)
    otp_code: str | None = Field(default=None, max_length=10, description="TOTP code when MFA is enabled")


class UserPublic(ORMModel):
    id: str
    email: str | None = None
    phone: str | None = None
    full_name: str
    role: str
    is_active: bool
    is_verified: bool
    verification_status: str
    mfa_enabled: bool
    locale: str
    state: str | None = None
    lga: str | None = None
    avatar_url: str | None = None
    last_login_at: datetime | None = None
    created_at: datetime | None = None


class PublicUserOut(ORMModel):
    """Safe profile of another user: no email, phone, MFA or login metadata."""

    id: str
    full_name: str
    role: str
    is_verified: bool = False
    verification_status: str | None = None
    state: str | None = None
    lga: str | None = None
    avatar_url: str | None = None
    created_at: datetime | None = None


class TokenOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_at: datetime
    refresh_expires_at: datetime | None = None
    user: UserPublic


class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=10)


class LogoutIn(BaseModel):
    refresh_token: str | None = Field(default=None, description="Token to revoke; omit to revoke every session")
    all_devices: bool = False


class VerifyRequestIn(BaseModel):
    purpose: VerificationPurpose = "email"
    identifier: str | None = Field(default=None, description="Defaults to the caller's email/phone")
    channel: Literal["email", "sms"] | None = None


class VerifyConfirmIn(BaseModel):
    purpose: VerificationPurpose = "email"
    identifier: str | None = None
    code: str = Field(min_length=4, max_length=10)


class OtpIssuedOut(BaseModel):
    identifier: str
    purpose: str
    channel: str
    expires_at: datetime
    delivery: dict[str, Any] = Field(default_factory=dict)
    # Only populated when settings.demo_mode is on, so the demo/test client can read
    # the code without a mail gateway. Always labelled.
    demo_code: str | None = None
    is_demo: bool = False


class PasswordForgotIn(BaseModel):
    identifier: str = Field(min_length=3, max_length=255)


class PasswordResetIn(BaseModel):
    token: str = Field(min_length=10, max_length=255)
    new_password: str = Field(min_length=8, max_length=128)


class PasswordResetOut(BaseModel):
    reset: bool
    sessions_revoked: int
    demo_reset_token: str | None = None
    is_demo: bool = False


class MfaEnableOut(BaseModel):
    secret: str
    provisioning_uri: str
    digits: int = 6
    period_seconds: int = 30
    algorithm: str = "SHA1"
    issuer: str
    enabled: bool
    note: str = "Scan the provisioning URI in an authenticator app, then POST /auth/mfa/verify with a code."


class MfaVerifyIn(BaseModel):
    code: str = Field(min_length=6, max_length=8)


class MfaDisableIn(BaseModel):
    password: str = Field(min_length=1, max_length=128)
    code: str | None = Field(default=None, max_length=8)


class MfaStatusOut(BaseModel):
    mfa_enabled: bool
    secret_preview: str | None = None


class SessionOut(ORMModel):
    id: str
    created_at: datetime | None = None
    expires_at: datetime | None = None
    user_agent: str | None = None
    ip_address: str | None = None
    rotated_from: str | None = None
    current: bool = False


class PermissionsOut(BaseModel):
    role: str
    permissions: list[str]
    count: int
    source: str = "constants.ROLE_PERMISSIONS + role_permissions rows"
