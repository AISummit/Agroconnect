"""Farmer profiles, farms, planting records, analytics and cooperatives API tests.

Every test asserts observable behaviour (persisted rows, audit entries,
notifications, ownership errors) rather than just a status code.
"""
from __future__ import annotations

import uuid

from sqlalchemy import func, select

from app.core.security import hash_password
from app.models import (
    AuditLog,
    Crop,
    Farm,
    FarmerProfile,
    Notification,
    User,
)

BASE = "/api/v1"


def _profile_for(db, user_id: str) -> FarmerProfile:
    db.rollback()
    return db.execute(
        select(FarmerProfile).where(FarmerProfile.user_id == user_id)
    ).scalar_one()


def _crop_id(db, name: str = "tomato") -> str:
    db.rollback()
    return db.execute(select(Crop.id).where(Crop.name == name)).scalar_one()


def _new_farm(client, auth, **overrides) -> dict:
    body = {"name": "Boundary Farm", "state": "Kwara", "lga": "Asa", "size_ha": 1.5}
    body.update(overrides)
    response = client.post(f"{BASE}/farmers/me/farms", headers=auth("farmer_amina"), json=body)
    assert response.status_code == 201, response.text
    return response.json()


# --------------------------------------------------------------------------- #
# profiles
# --------------------------------------------------------------------------- #
def test_my_profile_returns_seeded_detail(client, auth, accounts):
    response = client.get(f"{BASE}/farmers/me", headers=auth("farmer_amina"))
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["user_id"] == accounts["farmer_amina"].id
    assert body["verification_status"] == "verified"
    assert body["cooperative_name"] == "Ilorin Farmers Cooperative Union"
    assert body["user"]["email"] == accounts["farmer_amina"].email
    assert body["years_experience"] == 9
    assert body["auto_created"] is False
    assert len(body["farms"]) == 2
    assert {farm["name"] for farm in body["farms"]} == {"Amina Tomato Farm", "Amina Pepper Plot"}
    assert all(farm["farmer_id"] == accounts["farmer_amina"].id for farm in body["farms"])


def test_my_profile_is_auto_created_on_first_read(client, auth, accounts, db):
    profile = _profile_for(db, accounts["farmer_amina"].id)
    original_id = profile.id
    db.delete(profile)
    db.commit()

    first = client.get(f"{BASE}/farmers/me", headers=auth("farmer_amina"))
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["auto_created"] is True
    assert body["user_id"] == accounts["farmer_amina"].id
    assert body["id"] != original_id

    db.rollback()
    rows = db.execute(
        select(FarmerProfile).where(FarmerProfile.user_id == accounts["farmer_amina"].id)
    ).scalars().all()
    assert len(rows) == 1
    audit_row = db.execute(
        select(AuditLog).where(AuditLog.action == "farmer.profile_auto_created")
    ).scalar_one()
    assert audit_row.entity_id == rows[0].id
    assert audit_row.actor_id == accounts["farmer_amina"].id

    second = client.get(f"{BASE}/farmers/me", headers=auth("farmer_amina"))
    assert second.status_code == 200
    assert second.json()["auto_created"] is False
    assert second.json()["id"] == rows[0].id


def test_patch_my_profile_persists_and_validates(client, auth, accounts, db):
    updated = client.patch(
        f"{BASE}/farmers/me",
        headers=auth("farmer_amina"),
        json={"farm_size_ha": 9.25, "years_experience": 12, "primary_crops": ["tomato", "yam"]},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["farm_size_ha"] == 9.25
    assert updated.json()["primary_crops"] == ["tomato", "yam"]

    bad = client.patch(f"{BASE}/farmers/me", headers=auth("farmer_amina"), json={"years_experience": 400})
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "validation_error"

    missing_coop = client.patch(
        f"{BASE}/farmers/me", headers=auth("farmer_amina"), json={"cooperative_id": str(uuid.uuid4())}
    )
    assert missing_coop.status_code == 404
    assert missing_coop.json()["error"]["code"] == "cooperative_not_found"

    row = _profile_for(db, accounts["farmer_amina"].id)
    assert row.farm_size_ha == 9.25
    assert row.years_experience == 12
    assert db.execute(
        select(AuditLog).where(AuditLog.action == "farmer.profile_updated")
    ).scalar_one().entity_id == row.id


def test_create_farmer_profile_conflict_role_denied_and_staff_on_behalf(client, auth, accounts, db):
    duplicate = client.post(f"{BASE}/farmers", headers=auth("farmer_amina"), json={})
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "farmer_profile_exists"

    denied = client.post(f"{BASE}/farmers", headers=auth("buyer_a"), json={})
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "role_not_allowed"

    anonymous = client.post(f"{BASE}/farmers", json={})
    assert anonymous.status_code == 401

    legacy = User(
        email=f"legacy-{uuid.uuid4().hex[:8]}@agroconnect.ng",
        full_name="Legacy Farmer",
        role="farmer",
        password_hash=hash_password("Demo1234!"),
        verification_status="pending",
    )
    db.add(legacy)
    db.commit()

    created = client.post(
        f"{BASE}/farmers",
        headers=auth("admin"),
        json={"user_id": legacy.id, "farm_size_ha": 2.5, "primary_crops": ["maize"]},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["user_id"] == legacy.id
    assert body["farm_size_ha"] == 2.5
    assert body["primary_crops"] == ["maize"]
    assert body["verification_status"] == "pending"


def test_list_farmers_is_role_scoped(client, auth, accounts):
    own = client.get(f"{BASE}/farmers", headers=auth("farmer_amina"))
    assert own.status_code == 200, own.text
    assert own.json()["meta"]["total"] == 1
    assert own.json()["items"][0]["user_id"] == accounts["farmer_amina"].id
    assert own.json()["filters"]["scope"] == "own"

    everything = client.get(f"{BASE}/farmers", headers=auth("admin"), params={"per_page": 50})
    assert everything.status_code == 200
    assert everything.json()["meta"]["total"] >= 2
    assert everything.json()["filters"]["scope"] == "all"
    listed_user_ids = {item["user_id"] for item in everything.json()["items"]}
    assert {accounts["farmer_amina"].id, accounts["farmer_tunde"].id} <= listed_user_ids

    filtered = client.get(f"{BASE}/farmers", headers=auth("admin"), params={"state": "Kwara", "q": "Amina"})
    assert filtered.status_code == 200
    assert filtered.json()["meta"]["total"] == 1
    assert filtered.json()["items"][0]["user_id"] == accounts["farmer_amina"].id

    anonymous = client.get(f"{BASE}/farmers")
    assert anonymous.status_code == 401


def test_verify_farmer_requires_staff_permission_and_notifies(client, auth, db):
    registered = client.post(
        f"{BASE}/auth/register",
        json={
            "role": "farmer",
            "full_name": "New Farmer",
            "email": f"new-farmer-{uuid.uuid4().hex[:8]}@agroconnect.ng",
            "password": "Demo1234!",
            "state": "Kwara",
        },
    )
    assert registered.status_code == 201, registered.text
    farmer_user_id = registered.json()["user"]["id"]

    denied = client.post(
        f"{BASE}/farmers/{farmer_user_id}/verify",
        headers=auth("farmer_amina"),
        json={"status": "verified"},
    )
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "missing_permission"

    verified = client.post(
        f"{BASE}/farmers/{farmer_user_id}/verify",
        headers=auth("admin"),
        json={"status": "verified", "note": "National ID checked"},
    )
    assert verified.status_code == 200, verified.text
    body = verified.json()
    assert body["entity"] == "farmer"
    assert body["verification_status"] == "verified"
    assert body["verified_at"] is not None
    assert body["note"] == "National ID checked"

    db.rollback()
    notifications = db.execute(
        select(Notification).where(
            Notification.user_id == farmer_user_id,
            Notification.template == "farmer.verification",
        )
    ).scalars().all()
    assert len(notifications) == 1
    assert notifications[0].category == "alerts"
    assert notifications[0].payload["status"] == "verified"
    audit_row = db.execute(
        select(AuditLog).where(AuditLog.action == "farmer.verification_verified")
    ).scalar_one()
    assert audit_row.entity_type == "farmer_profile"

    unknown = client.post(
        f"{BASE}/farmers/{uuid.uuid4()}/verify", headers=auth("admin"), json={"status": "verified"}
    )
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "farmer_not_found"

    bad_status = client.post(
        f"{BASE}/farmers/{farmer_user_id}/verify", headers=auth("admin"), json={"status": "maybe"}
    )
    assert bad_status.status_code == 422


def test_farmer_detail_resolves_profile_and_user_ids(client, auth, accounts, db):
    profile_id = _profile_for(db, accounts["farmer_amina"].id).id

    by_profile = client.get(f"{BASE}/farmers/{profile_id}", headers=auth("buyer_a"))
    assert by_profile.status_code == 200, by_profile.text
    assert by_profile.json()["id"] == profile_id
    assert by_profile.json()["user"]["full_name"] == "Amina Yusuf"
    assert len(by_profile.json()["farms"]) == 2

    by_user = client.get(f"{BASE}/farmers/{accounts['farmer_amina'].id}", headers=auth("admin"))
    assert by_user.status_code == 200
    assert by_user.json()["id"] == profile_id

    unknown = client.get(f"{BASE}/farmers/{uuid.uuid4()}", headers=auth("admin"))
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "farmer_not_found"


# --------------------------------------------------------------------------- #
# farms
# --------------------------------------------------------------------------- #
def test_farm_create_list_update_and_delete_with_ownership(client, auth, accounts, db):
    farm = _new_farm(client, auth)
    assert farm["farmer_id"] == accounts["farmer_amina"].id
    assert farm["name"] == "Boundary Farm"
    assert farm["coordinates_source"] == "state_lga_centroid"
    assert farm["latitude"] is not None and farm["longitude"] is not None

    listed = client.get(f"{BASE}/farmers/me/farms", headers=auth("farmer_amina"))
    assert listed.status_code == 200
    assert listed.json()["meta"]["total"] == 3
    assert farm["id"] in {row["id"] for row in listed.json()["items"]}

    hijacked = client.patch(
        f"{BASE}/farmers/me/farms/{farm['id']}", headers=auth("farmer_tunde"), json={"name": "Hijacked"}
    )
    assert hijacked.status_code == 404
    assert hijacked.json()["error"]["code"] == "farm_not_found"

    updated = client.patch(
        f"{BASE}/farmers/me/farms/{farm['id']}",
        headers=auth("farmer_amina"),
        json={"name": "Boundary Farm 2", "latitude": 8.55, "longitude": 4.61},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "Boundary Farm 2"
    assert updated.json()["latitude"] == 8.55
    assert updated.json()["coordinates_source"] == "provided"

    other_delete = client.delete(f"{BASE}/farmers/me/farms/{farm['id']}", headers=auth("farmer_tunde"))
    assert other_delete.status_code == 404

    deleted = client.delete(f"{BASE}/farmers/me/farms/{farm['id']}", headers=auth("farmer_amina"))
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {"deleted": True, "farm_id": farm["id"]}

    db.rollback()
    assert db.execute(select(Farm).where(Farm.id == farm["id"])).scalar_one_or_none() is None
    assert db.execute(
        select(AuditLog).where(AuditLog.action == "farmer.farm_deleted")
    ).scalar_one().entity_id == farm["id"]


def test_farm_validation_rejects_unresolvable_location_and_bad_input(client, auth, db):
    unresolved = client.post(
        f"{BASE}/farmers/me/farms",
        headers=auth("farmer_amina"),
        json={"name": "Nowhere Farm", "state": "Narnia"},
    )
    assert unresolved.status_code == 422
    assert unresolved.json()["error"]["code"] == "coordinates_unresolved"

    bad_latitude = client.post(
        f"{BASE}/farmers/me/farms",
        headers=auth("farmer_amina"),
        json={"name": "Bad Farm", "state": "Kwara", "latitude": 123.0},
    )
    assert bad_latitude.status_code == 422
    assert bad_latitude.json()["error"]["code"] == "validation_error"

    short_name = client.post(
        f"{BASE}/farmers/me/farms", headers=auth("farmer_amina"), json={"name": "x", "state": "Kwara"}
    )
    assert short_name.status_code == 422

    db.rollback()
    assert db.execute(select(func.count()).select_from(Farm)).scalar() == 3


# --------------------------------------------------------------------------- #
# planting records
# --------------------------------------------------------------------------- #
def test_planting_record_creation_ownership_and_farm_delete_guard(client, auth, db):
    crop_id = _crop_id(db, "tomato")
    farm = _new_farm(client, auth, name="Planting Farm")

    created = client.post(
        f"{BASE}/farmers/me/planting-records",
        headers=auth("farmer_amina"),
        json={
            "farm_id": farm["id"],
            "crop_id": crop_id,
            "season": "2026 dry season",
            "planted_on": "2026-01-05",
            "expected_harvest_on": "2026-03-20",
            "area_ha": 1.2,
            "expected_yield_kg": 5000,
            "status": "planted",
        },
    )
    assert created.status_code == 201, created.text
    record = created.json()
    assert record["crop_name"] == "tomato"
    assert record["farm_name"] == "Planting Farm"
    assert record["expected_yield_kg"] == 5000
    assert record["status"] == "planted"

    unknown_crop = client.post(
        f"{BASE}/farmers/me/planting-records",
        headers=auth("farmer_amina"),
        json={"farm_id": farm["id"], "crop_id": str(uuid.uuid4())},
    )
    assert unknown_crop.status_code == 404
    assert unknown_crop.json()["error"]["code"] == "crop_not_found"

    other_farm = client.post(
        f"{BASE}/farmers/me/planting-records",
        headers=auth("farmer_tunde"),
        json={"farm_id": farm["id"], "crop_id": crop_id},
    )
    assert other_farm.status_code == 404
    assert other_farm.json()["error"]["code"] == "farm_not_found"

    blocked = client.delete(f"{BASE}/farmers/me/farms/{farm['id']}", headers=auth("farmer_amina"))
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "farm_in_use"
    assert blocked.json()["error"]["details"] == {"planting_records": 1}

    listed = client.get(f"{BASE}/farmers/me/planting-records", headers=auth("farmer_amina"))
    assert listed.status_code == 200
    assert listed.json()["meta"]["total"] == 1
    assert listed.json()["items"][0]["id"] == record["id"]
    assert listed.json()["items"][0]["crop_name"] == "tomato"

    filtered = client.get(
        f"{BASE}/farmers/me/planting-records",
        headers=auth("farmer_amina"),
        params={"crop_id": crop_id, "farm_id": farm["id"]},
    )
    assert filtered.json()["meta"]["total"] == 1
    assert client.get(
        f"{BASE}/farmers/me/planting-records",
        headers=auth("farmer_amina"),
        params={"crop_id": str(uuid.uuid4())},
    ).json()["meta"]["total"] == 0


def test_planting_record_update_enforces_ownership_and_validates(client, auth, db):
    crop_id = _crop_id(db, "maize")
    farm = _new_farm(client, auth, name="Update Farm")
    record = client.post(
        f"{BASE}/farmers/me/planting-records",
        headers=auth("farmer_amina"),
        json={"farm_id": farm["id"], "crop_id": crop_id, "expected_yield_kg": 900},
    ).json()

    hijacked = client.patch(
        f"{BASE}/farmers/planting-records/{record['id']}",
        headers=auth("farmer_tunde"),
        json={"status": "harvested"},
    )
    assert hijacked.status_code == 403
    assert hijacked.json()["error"]["code"] == "not_owner"

    updated = client.patch(
        f"{BASE}/farmers/planting-records/{record['id']}",
        headers=auth("farmer_amina"),
        json={"status": "harvested", "actual_yield_kg": 860.5, "actual_harvest_on": "2026-03-18"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["status"] == "harvested"
    assert updated.json()["actual_yield_kg"] == 860.5
    assert updated.json()["crop_name"] == "maize"

    invalid_status = client.patch(
        f"{BASE}/farmers/planting-records/{record['id']}", headers=auth("farmer_amina"), json={"status": "rotten"}
    )
    assert invalid_status.status_code == 422

    unknown = client.patch(
        f"{BASE}/farmers/planting-records/{uuid.uuid4()}", headers=auth("farmer_amina"), json={"status": "growing"}
    )
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "planting_record_not_found"


# --------------------------------------------------------------------------- #
# analytics
# --------------------------------------------------------------------------- #
def test_analytics_are_computed_from_rows_with_period_and_sources(client, auth, accounts):
    response = client.get(f"{BASE}/farmers/me/analytics", headers=auth("farmer_amina"))
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["farmer_id"] == accounts["farmer_amina"].id
    assert body["verified"] is True
    assert body["listings_total"] >= 2
    assert body["listings_active"] >= 2
    # seeded: 200 crates tomato (20 kg/crate) + 300 kg pepper
    assert body["volume_listed_kg"] >= 4300
    assert body["volume_available_kg"] > 0
    assert body["farms_total"] == 2
    assert body["orders_total"] == 0
    assert body["revenue_ngn"] == 0
    assert body["reliability_score"] == 0.92
    assert body["is_estimate"] is False
    assert body["period"].startswith("all-time")
    assert body["as_of"] is not None
    assert body["currency"] == "NGN"
    assert {"listings", "volume_kg", "completed_orders", "revenue_ngn"} <= set(body["sources"])

    not_a_farmer = client.get(f"{BASE}/farmers/me/analytics", headers=auth("buyer_a"))
    assert not_a_farmer.status_code == 404
    assert not_a_farmer.json()["error"]["code"] == "farmer_profile_missing"


# --------------------------------------------------------------------------- #
# cooperatives
# --------------------------------------------------------------------------- #
def test_cooperatives_list_detail_and_creation_rules(client, auth, db):
    listed = client.get(f"{BASE}/farmers/cooperatives", headers=auth("farmer_amina"))
    assert listed.status_code == 200, listed.text
    assert listed.json()["meta"]["total"] >= 1
    seeded = [row for row in listed.json()["items"] if row["code"] == "KW-COOP-001"]
    assert len(seeded) == 1
    coop = seeded[0]
    assert coop["farmers_count"] >= 2
    assert coop["state"] == "Kwara"
    assert coop["is_verified"] is True

    detail = client.get(f"{BASE}/farmers/cooperatives/{coop['id']}", headers=auth("farmer_amina"))
    assert detail.status_code == 200
    assert detail.json()["name"] == "Ilorin Farmers Cooperative Union"

    denied = client.post(
        f"{BASE}/farmers/cooperatives", headers=auth("farmer_amina"), json={"name": "Farmers United", "state": "Kwara"}
    )
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "role_not_allowed"

    created = client.post(
        f"{BASE}/farmers/cooperatives",
        headers=auth("cooperative"),
        json={"name": "Offa Growers Cooperative", "state": "Kwara", "lga": "Offa", "member_count": 12},
    )
    assert created.status_code == 201, created.text
    new_coop = created.json()
    assert new_coop["code"].startswith("COOP-")
    assert new_coop["manager_id"] is not None
    assert new_coop["farmers_count"] == 0

    duplicate = client.post(
        f"{BASE}/farmers/cooperatives",
        headers=auth("cooperative"),
        json={"name": "Offa Growers Cooperative", "code": new_coop["code"], "state": "Kwara"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "cooperative_code_taken"

    filtered = client.get(
        f"{BASE}/farmers/cooperatives", headers=auth("admin"), params={"state": "Kwara", "q": "Offa"}
    )
    assert filtered.json()["meta"]["total"] == 1
    assert filtered.json()["items"][0]["id"] == new_coop["id"]

    unknown = client.get(f"{BASE}/farmers/cooperatives/{uuid.uuid4()}", headers=auth("farmer_amina"))
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "cooperative_not_found"
