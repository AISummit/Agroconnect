"""Auth domain tests: registration, login, refresh rotation, lockout, OTP, reset, TOTP MFA, sessions."""
from __future__ import annotations

import base64
import hashlib
import hmac
import struct
import time

from sqlalchemy import select

from app.models import AuditLog, OtpCode, RefreshToken, User
from app.seed import DEMO_PASSWORD

API = "/api/v1"


def _totp(secret: str, offset: int = 0) -> str:
    """Independent RFC 6238 implementation (HMAC-SHA1, 30s step, 6 digits)."""
    padded = secret + "=" * ((8 - len(secret) % 8) % 8)
    key = base64.b32decode(padded)
    counter = int(time.time()) // 30 + offset
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    start = digest[-1] & 0x0F
    code = struct.unpack(">I", digest[start:start + 4])[0] & 0x7FFFFFFF
    return str(code % 1_000_000).zfill(6)


def test_register_creates_user_and_role_profile(client, db):
    payload = {
        "role": "farmer",
        "full_name": "New Farmer",
        "email": "new.farmer@example.ng",
        "phone": "08031234567",
        "password": "StrongPass123!",
        "state": "Kwara",
        "lga": "Asa",
        "primary_crops": ["tomato"],
    }
    response = client.post(f"{API}/auth/register", json=payload)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"] and body["refresh_token"]
    assert body["user"]["email"] == "new.farmer@example.ng"
    assert body["user"]["role"] == "farmer"
    assert body["user"]["is_verified"] is False

    created = db.execute(select(User).where(User.email == "new.farmer@example.ng")).scalar_one()
    # phone is stored as supplied and matched tolerantly at login (both forms resolve)
    assert created.phone in {"08031234567", "+2348031234567"}
    assert created.password_hash != "StrongPass123!"

    headers = {"Authorization": f"Bearer {body['access_token']}"}
    profile = client.get(f"{API}/farmers/me", headers=headers)
    assert profile.status_code == 200, profile.text
    assert profile.json()["user_id"] == created.id

    perms = client.get(f"{API}/auth/permissions", headers=headers)
    assert perms.status_code == 200
    assert "listing:create" in perms.json()["permissions"]


def test_register_buyer_and_transporter_stubs(client, db):
    buyer = client.post(f"{API}/auth/register", json={
        "role": "retailer", "full_name": "Shop Owner", "email": "shop@example.ng",
        "password": "StrongPass123!", "business_name": "Shop Ventures",
    })
    assert buyer.status_code == 201, buyer.text
    token = buyer.json()["access_token"]
    profile = client.get(f"{API}/buyers/me", headers={"Authorization": f"Bearer {token}"})
    assert profile.status_code == 200, profile.text
    assert profile.json()["business_name"] == "Shop Ventures"

    transporter = client.post(f"{API}/auth/register", json={
        "role": "transporter", "full_name": "Haulage Co", "email": "haul@example.ng",
        "password": "StrongPass123!", "company_name": "Haulage Co Ltd",
    })
    assert transporter.status_code == 201, transporter.text
    from app.models import Transporter

    row = db.execute(select(Transporter).where(Transporter.company_name == "Haulage Co Ltd")).scalar_one()
    assert row.state == "Kwara"


def test_register_validation_and_conflicts(client):
    missing_contact = client.post(f"{API}/auth/register", json={
        "role": "farmer", "full_name": "No Contact", "password": "StrongPass123!",
    })
    assert missing_contact.status_code == 422

    bad_role = client.post(f"{API}/auth/register", json={
        "role": "wizard", "full_name": "Wizard", "email": "w@example.ng", "password": "StrongPass123!",
    })
    assert bad_role.status_code == 422

    duplicate = client.post(f"{API}/auth/register", json={
        "role": "farmer", "full_name": "Amina Clone", "email": "amina.farmer@agroconnect.ng",
        "password": "StrongPass123!",
    })
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "email_taken"


def test_login_by_email_and_phone(client):
    by_email = client.post(f"{API}/auth/login", json={
        "identifier": "amina.farmer@agroconnect.ng", "password": DEMO_PASSWORD,
    })
    assert by_email.status_code == 200, by_email.text
    assert by_email.json()["user"]["role"] == "farmer"

    by_phone = client.post(f"{API}/auth/login", json={"identifier": "+2348030000011", "password": DEMO_PASSWORD})
    assert by_phone.status_code == 200, by_phone.text
    assert by_phone.json()["user"]["email"] == "amina.farmer@agroconnect.ng"

    wrong = client.post(f"{API}/auth/login", json={
        "identifier": "amina.farmer@agroconnect.ng", "password": "nope-nope",
    })
    assert wrong.status_code == 401
    assert wrong.json()["error"]["code"] == "invalid_credentials"

    unknown = client.post(f"{API}/auth/login", json={"identifier": "ghost@example.ng", "password": "whatever"})
    assert unknown.status_code == 401


def test_login_lockout_after_repeated_failures(client):
    from app.core.config import settings

    identifier = "tunde.farmer@agroconnect.ng"
    for _ in range(settings.max_login_attempts):
        response = client.post(f"{API}/auth/login", json={"identifier": identifier, "password": "wrong-password"})
        assert response.status_code == 401
    locked = client.post(f"{API}/auth/login", json={"identifier": identifier, "password": DEMO_PASSWORD})
    assert locked.status_code in (401, 423), locked.text
    assert locked.json()["error"]["code"] == "account_locked"


def test_refresh_rotation_and_reuse_detection(client):
    login = client.post(f"{API}/auth/login", json={
        "identifier": "buyer.a@agroconnect.ng", "password": DEMO_PASSWORD,
    }).json()
    first_refresh = login["refresh_token"]

    rotated = client.post(f"{API}/auth/refresh", json={"refresh_token": first_refresh})
    assert rotated.status_code == 200, rotated.text
    second_refresh = rotated.json()["refresh_token"]
    assert second_refresh != first_refresh
    assert rotated.json()["access_token"]

    reuse = client.post(f"{API}/auth/refresh", json={"refresh_token": first_refresh})
    assert reuse.status_code == 401
    assert reuse.json()["error"]["code"] in {"refresh_reuse_detected", "refresh_token_reused"}

    # reuse revokes every active session for the account, including the rotated token
    after_reuse = client.post(f"{API}/auth/refresh", json={"refresh_token": second_refresh})
    assert after_reuse.status_code == 401


def test_logout_and_session_management(client, db, auth):
    login = client.post(f"{API}/auth/login", json={
        "identifier": "amina.farmer@agroconnect.ng", "password": DEMO_PASSWORD,
    }).json()
    headers = {"Authorization": f"Bearer {login['access_token']}"}

    sessions = client.get(f"{API}/auth/sessions", headers=headers)
    assert sessions.status_code == 200
    assert len(sessions.json()) >= 1
    session_id = sessions.json()[0]["id"]

    revoked = client.delete(f"{API}/auth/sessions/{session_id}", headers=headers)
    assert revoked.status_code == 200
    assert revoked.json()["revoked"] is True

    rows = db.execute(select(RefreshToken).where(RefreshToken.id == session_id)).scalar_one()
    assert rows.revoked_at is not None

    out = client.post(f"{API}/auth/logout", headers=headers, json={"refresh_token": login["refresh_token"]})
    assert out.status_code == 200
    assert out.json()["logged_out"] is True


def test_email_verification_otp_flow(client, db):
    registered = client.post(f"{API}/auth/register", json={
        "role": "farmer", "full_name": "OTP Farmer", "email": "otp.farmer@example.ng",
        "password": "StrongPass123!",
    }).json()
    headers = {"Authorization": f"Bearer {registered['access_token']}"}

    issued = client.post(f"{API}/auth/verify/request", headers=headers, json={"purpose": "email"})
    assert issued.status_code == 200, issued.text
    body = issued.json()
    assert body["identifier"] == "otp.farmer@example.ng"
    assert body["demo_code"] and len(body["demo_code"]) == 6
    assert body["is_demo"] is True

    wrong = client.post(f"{API}/auth/verify/confirm", headers=headers,
                        json={"purpose": "email", "code": "000000" if body["demo_code"] != "000000" else "111111"})
    assert wrong.status_code == 422
    assert wrong.json()["error"]["code"] == "otp_invalid"

    confirmed = client.post(f"{API}/auth/verify/confirm", headers=headers,
                            json={"purpose": "email", "code": body["demo_code"]})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["is_verified"] is True

    user = db.execute(select(User).where(User.email == "otp.farmer@example.ng")).scalar_one()
    assert user.is_verified is True
    assert user.verification_status == "verified"
    otp_rows = db.execute(select(OtpCode).where(OtpCode.identifier == "otp.farmer@example.ng")).scalars().all()
    assert otp_rows and all(row.consumed_at is not None for row in otp_rows)


def test_password_forgot_and_reset_single_use(client):
    forgot = client.post(f"{API}/auth/password/forgot", json={"identifier": "tunde.farmer@agroconnect.ng"})
    assert forgot.status_code == 200, forgot.text
    token = forgot.json()["demo_reset_token"]
    assert token

    unknown = client.post(f"{API}/auth/password/forgot", json={"identifier": "nobody@example.ng"})
    assert unknown.status_code == 200  # does not leak account existence
    assert unknown.json()["demo_reset_token"] is None

    reset = client.post(f"{API}/auth/password/reset", json={"token": token, "new_password": "BrandNew456!"})
    assert reset.status_code == 200, reset.text
    assert reset.json()["reset"] is True

    old = client.post(f"{API}/auth/login", json={
        "identifier": "tunde.farmer@agroconnect.ng", "password": DEMO_PASSWORD,
    })
    assert old.status_code == 401
    new = client.post(f"{API}/auth/login", json={
        "identifier": "tunde.farmer@agroconnect.ng", "password": "BrandNew456!",
    })
    assert new.status_code == 200

    reuse = client.post(f"{API}/auth/password/reset", json={"token": token, "new_password": "Another789!"})
    assert reuse.status_code == 422
    assert reuse.json()["error"]["code"] == "reset_token_invalid"


def test_totp_mfa_enable_login_and_disable(client, db):
    login = client.post(f"{API}/auth/login", json={
        "identifier": "buyer.b@agroconnect.ng", "password": DEMO_PASSWORD,
    }).json()
    headers = {"Authorization": f"Bearer {login['access_token']}"}

    enabled = client.post(f"{API}/auth/mfa/enable", headers=headers)
    assert enabled.status_code == 200, enabled.text
    secret = enabled.json()["secret"]
    assert enabled.json()["provisioning_uri"].startswith("otpauth://totp/")
    assert enabled.json()["enabled"] is False

    bad = client.post(f"{API}/auth/mfa/verify", headers=headers, json={"code": "000000"})
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "mfa_invalid"

    verified = client.post(f"{API}/auth/mfa/verify", headers=headers, json={"code": _totp(secret)})
    assert verified.status_code == 200, verified.text
    assert verified.json()["mfa_enabled"] is True

    user = db.execute(select(User).where(User.email == "buyer.b@agroconnect.ng")).scalar_one()
    assert user.mfa_enabled is True

    without_code = client.post(f"{API}/auth/login", json={
        "identifier": "buyer.b@agroconnect.ng", "password": DEMO_PASSWORD,
    })
    assert without_code.status_code == 401
    assert without_code.json()["error"]["code"] == "mfa_required"

    with_code = client.post(f"{API}/auth/login", json={
        "identifier": "buyer.b@agroconnect.ng", "password": DEMO_PASSWORD, "otp_code": _totp(secret),
    })
    assert with_code.status_code == 200, with_code.text

    disabled = client.post(f"{API}/auth/mfa/disable", headers=headers,
                           json={"password": DEMO_PASSWORD, "code": _totp(secret)})
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["mfa_enabled"] is False


def test_permissions_and_suspension_enforcement(client, db, auth):
    farmer_perms = client.get(f"{API}/auth/permissions", headers=auth("farmer_amina")).json()
    assert "listing:create" in farmer_perms["permissions"]
    assert "admin:users" not in farmer_perms["permissions"]

    support_perms = client.get(f"{API}/auth/permissions", headers=auth("support")).json()
    assert "listing:moderate" in support_perms["permissions"]
    assert support_perms["role"] == "support_officer"

    # suspension: blocked at login and on existing sessions
    tunde = db.execute(select(User).where(User.email == "tunde.farmer@agroconnect.ng")).scalar_one()
    headers = auth("farmer_tunde")
    from app.models import utcnow

    tunde.suspended_at = utcnow()
    tunde.suspension_reason = "Compliance review"
    db.commit()

    blocked_login = client.post(f"{API}/auth/login", json={
        "identifier": "tunde.farmer@agroconnect.ng", "password": DEMO_PASSWORD,
    })
    assert blocked_login.status_code == 403
    assert blocked_login.json()["error"]["code"] in {"account_suspended", "account_inactive"}

    blocked_session = client.get(f"{API}/users/me", headers=headers)
    assert blocked_session.status_code == 403


def test_audit_log_records_auth_events(client, db):
    client.post(f"{API}/auth/login", json={
        "identifier": "amina.farmer@agroconnect.ng", "password": DEMO_PASSWORD,
    })
    client.post(f"{API}/auth/login", json={
        "identifier": "amina.farmer@agroconnect.ng", "password": "bad-password",
    })
    actions = {row.action for row in db.execute(select(AuditLog)).scalars().all()}
    assert "auth.login" in actions
    assert "auth.login_failed" in actions
