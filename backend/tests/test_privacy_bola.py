"""BOLA / PII regression: public profile endpoints must not reveal another user's email or phone."""
from __future__ import annotations

from sqlalchemy import select

from app.models import BuyerProfile, FarmerProfile

API = "/api/v1"
CONTACT_KEYS = ("email", "phone")


def _profile_id(db, model, user_id: str) -> str:
    db.rollback()
    db.expire_all()
    return db.execute(select(model.id).where(model.user_id == user_id)).scalar_one()


def test_user_profile_hides_contact_from_other_users(client, db, accounts, auth):
    tunde = accounts["farmer_tunde"]
    other = client.get(f"{API}/users/{tunde.id}", headers=auth("farmer_amina"))
    assert other.status_code == 200, other.text
    body = other.json()
    assert body["id"] == tunde.id
    assert body["full_name"] == tunde.full_name
    assert not any(key in body for key in CONTACT_KEYS), body
    assert "last_login_at" not in body

    own = client.get(f"{API}/users/{tunde.id}", headers=auth("farmer_tunde"))
    assert own.status_code == 200
    assert own.json()["email"] == tunde.email
    assert own.json()["phone"] == tunde.phone

    staff = client.get(f"{API}/users/{tunde.id}", headers=auth("support"))
    assert staff.status_code == 200
    assert staff.json()["email"] == tunde.email
    assert staff.json()["phone"] == tunde.phone

    anonymous = client.get(f"{API}/users/{tunde.id}")
    assert anonymous.status_code == 401


def test_farmer_profile_detail_hides_user_contact(client, db, accounts, auth):
    tunde = accounts["farmer_tunde"]
    profile_id = _profile_id(db, FarmerProfile, tunde.id)

    other = client.get(f"{API}/farmers/{profile_id}", headers=auth("buyer_a"))
    assert other.status_code == 200, other.text
    user_obj = other.json()["user"]
    assert user_obj["full_name"] == tunde.full_name
    assert not any(key in user_obj for key in CONTACT_KEYS), user_obj
    # bank details are not part of the public profile either
    for key in ("bank_name", "account_number"):
        assert key not in other.json()

    own = client.get(f"{API}/farmers/{profile_id}", headers=auth("farmer_tunde"))
    assert own.status_code == 200
    assert own.json()["user"]["email"] == tunde.email
    assert own.json()["user"]["phone"] == tunde.phone

    staff = client.get(f"{API}/farmers/{profile_id}", headers=auth("admin"))
    assert staff.status_code == 200
    assert staff.json()["user"]["email"] == tunde.email


def test_buyer_profile_detail_and_list_hide_user_contact(client, db, accounts, auth):
    buyer_b = accounts["buyer_b"]
    profile_id = _profile_id(db, BuyerProfile, buyer_b.id)

    other = client.get(f"{API}/buyers/{profile_id}", headers=auth("farmer_amina"))
    assert other.status_code == 200, other.text
    user_obj = other.json()["user"]
    assert user_obj["full_name"] == buyer_b.full_name
    assert not any(key in user_obj for key in CONTACT_KEYS), user_obj

    own = client.get(f"{API}/buyers/{profile_id}", headers=auth("buyer_b"))
    assert own.status_code == 200
    assert own.json()["user"]["email"] == buyer_b.email

    staff = client.get(f"{API}/buyers/{profile_id}", headers=auth("admin"))
    assert staff.status_code == 200
    assert staff.json()["user"]["phone"] == buyer_b.phone

    # the list endpoint is scoped: non-staff see only their own profile
    listed = client.get(f"{API}/buyers", headers=auth("farmer_amina"))
    assert listed.status_code == 200, listed.text
    assert listed.json()["items"] == []
    mine = client.get(f"{API}/buyers", headers=auth("buyer_a"))
    assert mine.status_code == 200
    assert len(mine.json()["items"]) == 1
    assert mine.json()["items"][0]["user"]["email"] == accounts["buyer_a"].email

    my_profile = client.get(f"{API}/buyers/me", headers=auth("buyer_a"))
    assert my_profile.status_code == 200
    assert my_profile.json()["user"]["email"] == accounts["buyer_a"].email
