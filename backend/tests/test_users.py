"""Users domain tests: profile, avatar, password change, preferences and user lookup."""
from __future__ import annotations

from sqlalchemy import select

from app.models import User
from app.seed import DEMO_PASSWORD

API = "/api/v1"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 128


def _items(payload):
    return payload["items"] if isinstance(payload, dict) and "items" in payload else payload


def test_read_and_update_me(client, auth, db):
    me = client.get(f"{API}/users/me", headers=auth("farmer_amina"))
    assert me.status_code == 200, me.text
    body = me.json()
    assert body["email"] == "amina.farmer@agroconnect.ng"
    assert body["role"] == "farmer"
    assert body["verification_status"] == "verified"
    assert isinstance(body["preferences"], dict)

    updated = client.patch(f"{API}/users/me", headers=auth("farmer_amina"),
                           json={"full_name": "Amina Y. Yusuf", "state": "Kwara", "lga": "Ilorin West"})
    assert updated.status_code == 200, updated.text
    assert updated.json()["full_name"] == "Amina Y. Yusuf"
    assert updated.json()["lga"] == "Ilorin West"

    row = db.execute(select(User).where(User.email == "amina.farmer@agroconnect.ng")).scalar_one()
    assert row.full_name == "Amina Y. Yusuf"


def test_avatar_upload_and_type_validation(client, db):
    upload = client.post(f"{API}/users/me/avatar", headers={"Authorization": "Bearer " + _token(client, "farmer_amina")},
                         files={"file": ("avatar.png", PNG, "image/png")})
    assert upload.status_code == 200, upload.text
    body = upload.json()
    assert body["avatar_url"].startswith("/uploads/")
    assert body["content_type"] == "image/png"
    assert body["size_bytes"] == len(PNG)

    row = db.execute(select(User).where(User.email == "amina.farmer@agroconnect.ng")).scalar_one()
    assert row.avatar_url == body["avatar_url"]

    bad = client.post(f"{API}/users/me/avatar", headers={"Authorization": "Bearer " + _token(client, "farmer_amina")},
                      files={"file": ("notes.txt", b"not an image", "text/plain")})
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] in {"validation_error", "invalid_image_type"}


def _token(client, account: str) -> str:
    from app.seed import DEMO_ACCOUNTS

    response = client.post(f"{API}/auth/login", json={
        "identifier": DEMO_ACCOUNTS[account], "password": DEMO_PASSWORD,
    })
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def test_password_change_requires_current_password(client, db):
    headers = {"Authorization": "Bearer " + _token(client, "farmer_tunde")}

    wrong = client.post(f"{API}/users/me/password", headers=headers,
                        json={"current_password": "not-my-password", "new_password": "AnotherPass123!"})
    assert wrong.status_code in (401, 403), wrong.text

    same = client.post(f"{API}/users/me/password", headers=headers,
                       json={"current_password": DEMO_PASSWORD, "new_password": DEMO_PASSWORD})
    assert same.status_code == 422

    changed = client.post(f"{API}/users/me/password", headers=headers,
                          json={"current_password": DEMO_PASSWORD, "new_password": "FreshPass123!"})
    assert changed.status_code == 200, changed.text
    assert changed.json()["changed"] is True
    assert changed.json()["sessions_revoked"] >= 1

    old_login = client.post(f"{API}/auth/login", json={
        "identifier": "tunde.farmer@agroconnect.ng", "password": DEMO_PASSWORD,
    })
    assert old_login.status_code == 401
    new_login = client.post(f"{API}/auth/login", json={
        "identifier": "tunde.farmer@agroconnect.ng", "password": "FreshPass123!",
    })
    assert new_login.status_code == 200


def test_preferences_roundtrip(client, db):
    headers = {"Authorization": "Bearer " + _token(client, "farmer_amina")}

    current = client.get(f"{API}/users/me/preferences", headers=headers)
    assert current.status_code == 200, current.text
    assert current.json()["language"] in {"en", "yo", "ha", "ig"}
    assert "supported_languages" in current.json()

    payload = {
        "language": "yo",
        "notification_flags": {"orders": False, "matches": True, "market": True, "alerts": True,
                               "whatsapp": False, "sms": "all", "email": True, "push": True},
        "low_data_mode": True,
        "timezone": "Africa/Lagos",
    }
    updated = client.put(f"{API}/users/me/preferences", headers=headers, json=payload)
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["language"] == "yo"
    assert body["low_data_mode"] is True
    assert body["notification_flags"]["push"] is True
    assert body["notification_flags"]["sms"] == "all"
    assert body["timezone"] == "Africa/Lagos"

    reread = client.get(f"{API}/users/me/preferences", headers=headers).json()
    assert reread["language"] == "yo"
    assert reread["low_data_mode"] is True

    row = db.execute(select(User).where(User.email == "amina.farmer@agroconnect.ng")).scalar_one()
    assert row.locale == "yo"
    assert row.preferences["language"] == "yo"
    assert row.preferences["low_data_mode"] is True

    invalid = client.put(f"{API}/users/me/preferences", headers=headers, json={"language": "fr"})
    assert invalid.status_code == 422


def test_user_lookup_scopes(client, auth, accounts):
    admin_view = client.get(f"{API}/users/{accounts['farmer_amina'].id}", headers=auth("admin"))
    assert admin_view.status_code == 200, admin_view.text
    assert admin_view.json()["email"] == "amina.farmer@agroconnect.ng"

    self_view = client.get(f"{API}/users/{accounts['farmer_amina'].id}", headers=auth("farmer_amina"))
    assert self_view.status_code == 200

    other_view = client.get(f"{API}/users/{accounts['farmer_tunde'].id}", headers=auth("farmer_amina"))
    assert other_view.status_code in (200, 403)
    if other_view.status_code == 200:
        # a public profile must not leak private account data
        assert other_view.json()["id"] == accounts["farmer_tunde"].id
        assert "preferences" not in other_view.json()

    missing = client.get(f"{API}/users/00000000-0000-0000-0000-000000000000", headers=auth("admin"))
    assert missing.status_code == 404

    anonymous = client.get(f"{API}/users/me")
    assert anonymous.status_code == 401
