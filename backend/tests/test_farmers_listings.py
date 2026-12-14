"""Farmer, crop, farm, planting-record, listing, search and inventory tests."""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from app.models import (
    Farm,
    Notification,
    PlantingRecord,
    ProduceImage,
    ProduceListing,
    User,
    utcnow,
)

API = "/api/v1"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 96


def _items(payload):
    return payload["items"] if isinstance(payload, dict) and "items" in payload else payload


def _tomato_id(client, auth) -> str:
    crops = client.get(f"{API}/crops?q=tomato", headers=auth("farmer_amina")).json()["items"]
    return crops[0]["id"]


def _create_listing(client, auth, **overrides):
    payload = {
        "crop_id": _tomato_id(client, auth),
        "quantity": 5,
        "unit": "crate",
        "unit_price": 18000,
        "quality_grade": "A",
        "state": "Kwara",
        "lga": "Asa",
        "publish": True,
        "description": "Fresh tomatoes from Afon",
    }
    payload.update(overrides)
    return client.post(f"{API}/listings", headers=auth("farmer_amina"), json=payload)


# --------------------------------------------------------------------------- #
# farmers
# --------------------------------------------------------------------------- #
def test_farmer_profile_detail_and_list_scoping(client, auth, accounts):
    mine = client.get(f"{API}/farmers/me", headers=auth("farmer_amina"))
    assert mine.status_code == 200, mine.text
    body = mine.json()
    assert body["user_id"] == accounts["farmer_amina"].id
    assert body["verification_status"] == "verified"
    assert body["user"]["full_name"] == "Amina Yusuf"
    assert len(body["farms"]) >= 2
    assert all(farm["farmer_id"] == accounts["farmer_amina"].id for farm in body["farms"])

    staff_list = client.get(f"{API}/farmers", headers=auth("admin"))
    assert staff_list.status_code == 200
    assert staff_list.json()["meta"]["total"] >= 2

    own_list = client.get(f"{API}/farmers", headers=auth("farmer_amina"))
    assert own_list.status_code == 200
    assert own_list.json()["meta"]["total"] == 1

    detail = client.get(f"{API}/farmers/{accounts['farmer_tunde'].id}", headers=auth("admin"))
    assert detail.status_code == 200, detail.text
    assert detail.json()["user_id"] == accounts["farmer_tunde"].id


def test_farmer_update_and_staff_verification(client, auth, db, accounts):
    updated = client.patch(f"{API}/farmers/me", headers=auth("farmer_tunde"),
                           json={"years_experience": 12, "primary_crops": ["maize", "yam"]})
    assert updated.status_code == 200, updated.text
    assert updated.json()["years_experience"] == 12
    assert updated.json()["primary_crops"] == ["maize", "yam"]

    profile_id = updated.json()["id"]
    denied = client.post(f"{API}/farmers/{profile_id}/verify", headers=auth("farmer_amina"),
                         json={"status": "verified"})
    assert denied.status_code == 403

    verified = client.post(f"{API}/farmers/{profile_id}/verify", headers=auth("admin"),
                           json={"status": "verified", "note": "Documents checked"})
    assert verified.status_code == 200, verified.text
    assert verified.json()["verification_status"] == "verified"

    notes = db.execute(
        select(Notification).where(Notification.user_id == accounts["farmer_tunde"].id)
    ).scalars().all()
    assert any("erification" in n.title or "verified" in n.title.lower() for n in notes)


def test_staff_can_create_farmer_profile_for_another_user(client, auth, db):
    registered = client.post(f"{API}/auth/register", json={
        "role": "retailer", "full_name": "Trader Who Farms", "email": "trader.farmer@example.ng",
        "password": "StrongPass123!",
    })
    assert registered.status_code == 201
    user_id = registered.json()["user"]["id"]

    created = client.post(f"{API}/farmers", headers=auth("admin"),
                          json={"user_id": user_id, "farm_size_ha": 3.2, "primary_crops": ["okra"]})
    assert created.status_code == 201, created.text
    assert created.json()["user_id"] == user_id

    duplicate = client.post(f"{API}/farmers", headers=auth("admin"), json={"user_id": user_id})
    assert duplicate.status_code == 409


def test_farms_gps_and_coordinate_fallback(client, auth, db):
    fallback = client.post(f"{API}/farmers/me/farms", headers=auth("farmer_tunde"),
                           json={"name": "Fallback Farm", "state": "Kwara", "lga": "Asa", "size_ha": 2.5})
    assert fallback.status_code == 201, fallback.text
    body = fallback.json()
    assert body["latitude"] is not None and body["longitude"] is not None
    assert body["coordinates_source"] in {"state_lga_centroid", "provided"}

    explicit = client.post(f"{API}/farmers/me/farms", headers=auth("farmer_tunde"),
                           json={"name": "GPS Farm", "state": "Kwara", "latitude": 8.5, "longitude": 4.55})
    assert explicit.status_code == 201, explicit.text
    assert explicit.json()["latitude"] == 8.5
    assert explicit.json()["coordinates_source"] == "provided"

    unresolved = client.post(f"{API}/farmers/me/farms", headers=auth("farmer_tunde"),
                             json={"name": "Nowhere Farm", "state": "Atlantis"})
    assert unresolved.status_code == 422

    patched = client.patch(f"{API}/farmers/me/farms/{explicit.json()['id']}", headers=auth("farmer_tunde"),
                           json={"size_ha": 4.0, "soil_type": "loamy"})
    assert patched.status_code == 200
    assert patched.json()["size_ha"] == 4.0

    other = client.patch(f"{API}/farmers/me/farms/{explicit.json()['id']}", headers=auth("farmer_amina"),
                         json={"size_ha": 99})
    assert other.status_code == 404

    deleted = client.delete(f"{API}/farmers/me/farms/{explicit.json()['id']}", headers=auth("farmer_tunde"))
    assert deleted.status_code == 200
    assert db.get(Farm, explicit.json()["id"]) is None


def test_planting_records_and_farmer_analytics(client, auth, db):
    farm = client.post(f"{API}/farmers/me/farms", headers=auth("farmer_amina"),
                       json={"name": "Analytics Farm", "state": "Kwara", "lga": "Asa"}).json()
    crop_id = _tomato_id(client, auth)

    record = client.post(f"{API}/farmers/me/planting-records", headers=auth("farmer_amina"), json={
        "farm_id": farm["id"], "crop_id": crop_id, "season": "2026 dry",
        "planted_on": date.today().isoformat(),
        "expected_harvest_on": (date.today() + timedelta(days=60)).isoformat(),
        "area_ha": 1.5, "expected_yield_kg": 900, "status": "planted",
    })
    assert record.status_code == 201, record.text
    assert record.json()["crop_name"] == "tomato"
    assert record.json()["farm_name"] == "Analytics Farm"

    listed = client.get(f"{API}/farmers/me/planting-records", headers=auth("farmer_amina"))
    assert listed.status_code == 200
    assert listed.json()["meta"]["total"] >= 1

    # router.py mounts this module under /farmers, so the contract's
    # /planting-records/{id} is served as /farmers/planting-records/{id}.
    patched = client.patch(f"{API}/farmers/planting-records/{record.json()['id']}",
                           headers=auth("farmer_amina"),
                           json={"status": "growing", "actual_yield_kg": 0})
    assert patched.status_code == 200
    assert patched.json()["status"] == "growing"

    blocked_delete = client.delete(f"{API}/farmers/me/farms/{farm['id']}", headers=auth("farmer_amina"))
    assert blocked_delete.status_code == 409
    assert blocked_delete.json()["error"]["code"] == "farm_in_use"

    analytics = client.get(f"{API}/farmers/me/analytics", headers=auth("farmer_amina"))
    assert analytics.status_code == 200, analytics.text
    body = analytics.json()
    assert body["listings_total"] >= 2
    assert body["volume_listed_kg"] > 0
    assert body["completed_orders"] == 0
    assert body["revenue_ngn"] == 0.0
    assert body["farms_total"] >= 3
    assert body["verified"] is True
    assert "revenue_ngn" in body["sources"]


def test_cooperatives(client, auth, db):
    listed = client.get(f"{API}/farmers/cooperatives", headers=auth("farmer_amina"))
    assert listed.status_code == 200
    assert listed.json()["meta"]["total"] >= 1
    coop = listed.json()["items"][0]
    assert coop["farmers_count"] >= 1

    detail = client.get(f"{API}/farmers/cooperatives/{coop['id']}", headers=auth("farmer_amina"))
    assert detail.status_code == 200

    created = client.post(f"{API}/farmers/cooperatives", headers=auth("cooperative"), json={
        "name": "Offa Growers Union", "state": "Kwara", "lga": "Offa", "member_count": 12,
    })
    assert created.status_code == 201, created.text
    assert created.json()["name"] == "Offa Growers Union"
    assert created.json()["manager_id"]

    denied = client.post(f"{API}/farmers/cooperatives", headers=auth("farmer_amina"),
                         json={"name": "Rogue Coop", "state": "Kwara"})
    assert denied.status_code == 403


# --------------------------------------------------------------------------- #
# crops
# --------------------------------------------------------------------------- #
def test_crops_units_and_conversion(client, auth):
    crops = client.get(f"{API}/crops", headers=auth("farmer_amina"))
    assert crops.status_code == 200
    names = {c["name"] for c in crops.json()["items"]}
    assert {"tomato", "maize", "rice"} <= names

    tomato = client.get(f"{API}/crops/tomato", headers=auth("farmer_amina"))
    assert tomato.status_code == 200
    assert tomato.json()["default_unit"] == "crate"

    conversion = client.post(f"{API}/crops/convert", headers=auth("farmer_amina"), json={
        "quantity": 3, "from_unit": "crate", "to_unit": "kg", "crop_id": tomato.json()["id"],
    })
    assert conversion.status_code == 200, conversion.text
    body = conversion.json()
    assert body["quantity_kg"] == 60.0  # tomato crate = 20 kg (documented platform factor)
    assert body["converted_quantity"] == 60.0
    assert body["factor"] == 20.0
    assert body["provenance"]

    units = client.get(f"{API}/crops/units", headers=auth("farmer_amina"))
    assert units.status_code == 200
    assert {"kg", "crate", "bag_50"}.issubset({u["code"] for u in units.json()["items"]})

    created = client.post(f"{API}/crops", headers=auth("admin"), json={
        "name": "cocoyam", "category": "tuber", "default_unit": "kg", "default_shelf_life_days": 20,
    })
    assert created.status_code == 201, created.text
    updated = client.patch(f"{API}/crops/{created.json()['id']}", headers=auth("admin"),
                           json={"default_shelf_life_days": 25})
    assert updated.status_code == 200
    assert updated.json()["default_shelf_life_days"] == 25

    denied = client.post(f"{API}/crops", headers=auth("farmer_amina"),
                         json={"name": "sorrel", "category": "leafy"})
    assert denied.status_code == 403

    filters = client.get(f"{API}/crops/meta/filters", headers=auth("farmer_amina"))
    assert filters.status_code == 200
    assert filters.json()["grades"] == ["A", "B", "C", "D"]


# --------------------------------------------------------------------------- #
# listings: creation, search, detail
# --------------------------------------------------------------------------- #
def test_create_listing_normalises_units(client, auth, db):
    response = _create_listing(client, auth)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "active"
    assert body["crop_name"] == "tomato"
    assert body["quantity"] == 5
    assert body["quantity_kg"] == 100.0
    assert body["available_kg"] == 100.0
    assert body["price_per_kg"] == 900.0
    assert body["reference"].startswith("LST-")
    assert isinstance(body["risk_flags"], list)

    draft = _create_listing(client, auth, publish=False)
    assert draft.status_code == 201
    assert draft.json()["status"] == "draft"

    stored = db.get(ProduceListing, body["id"])
    assert stored is not None
    assert float(stored.quantity_kg) == 100.0


def test_marketplace_search_filters_and_sort(client, auth):
    _create_listing(client, auth)

    kwara = client.get(f"{API}/listings?state=Kwara", headers=auth("buyer_a"))
    assert kwara.status_code == 200
    assert kwara.json()["meta"]["total"] >= 4
    assert all(item["state"] == "Kwara" for item in kwara.json()["items"])
    assert all(item["status"] in {"active", "partially_reserved"} for item in kwara.json()["items"])

    tomatoes = client.get(f"{API}/listings?crop_name=tomato", headers=auth("buyer_a")).json()["items"]
    assert tomatoes and all(item["crop_name"] == "tomato" for item in tomatoes)

    cheap = client.get(f"{API}/listings?max_price=20000&crop_name=tomato", headers=auth("buyer_a")).json()["items"]
    assert all(item["unit_price"] is not None and item["unit_price"] <= 20000 for item in cheap)

    grade_a = client.get(f"{API}/listings?grade=A", headers=auth("buyer_a")).json()["items"]
    assert all(item["quality_grade"] == "A" for item in grade_a)

    search = client.get(f"{API}/listings?q=tomato", headers=auth("buyer_a")).json()["items"]
    assert search

    sorted_items = client.get(f"{API}/listings?sort=price_asc&crop_name=tomato",
                              headers=auth("buyer_a")).json()["items"]
    prices = [item["unit_price"] for item in sorted_items if item["unit_price"] is not None]
    assert prices == sorted(prices)

    bad_sort = client.get(f"{API}/listings?sort=chaos", headers=auth("buyer_a"))
    assert bad_sort.status_code == 422

    anonymous = client.get(f"{API}/listings?state=Kwara")
    assert anonymous.status_code == 200


def test_radius_search_uses_bounding_box_and_haversine(client, auth):
    _create_listing(client, auth)
    near = client.get(f"{API}/listings?lat=8.4966&lon=4.5421&radius_km=30&sort=distance",
                      headers=auth("buyer_a"))
    assert near.status_code == 200, near.text
    items = near.json()["items"]
    assert items, "expected listings within 30km of Ilorin West"
    assert all(item["distance_km"] is not None and item["distance_km"] <= 30 for item in items)
    distances = [item["distance_km"] for item in items]
    assert distances == sorted(distances)

    missing_coords = client.get(f"{API}/listings?radius_km=30", headers=auth("buyer_a"))
    assert missing_coords.status_code == 422


def test_listing_detail_views_and_owner_enforcement(client, auth, db):
    listing = _create_listing(client, auth).json()

    first = client.get(f"{API}/listings/{listing['id']}", headers=auth("buyer_a"))
    assert first.status_code == 200
    second = client.get(f"{API}/listings/{listing['id']}", headers=auth("buyer_a"))
    assert second.json()["views"] == first.json()["views"] + 1

    foreign_edit = client.patch(f"{API}/listings/{listing['id']}", headers=auth("farmer_tunde"),
                                json={"unit_price": 1000})
    assert foreign_edit.status_code == 403

    owner_edit = client.patch(f"{API}/listings/{listing['id']}", headers=auth("farmer_amina"),
                              json={"unit_price": 17500, "description": "Updated description"})
    assert owner_edit.status_code == 200, owner_edit.text
    assert owner_edit.json()["unit_price"] == 17500

    mine = client.get(f"{API}/listings/mine", headers=auth("farmer_amina"))
    assert mine.status_code == 200
    assert any(item["id"] == listing["id"] for item in mine.json()["items"])


def test_submit_and_staff_moderation_notifies_farmer(client, auth, db, accounts):
    draft = _create_listing(client, auth, publish=False).json()

    submitted = client.post(f"{API}/listings/{draft['id']}/submit", headers=auth("farmer_amina"))
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "pending_review"

    denied = client.post(f"{API}/listings/{draft['id']}/moderate", headers=auth("farmer_amina"),
                         json={"decision": "approve"})
    assert denied.status_code == 403

    approved = client.post(f"{API}/listings/{draft['id']}/moderate", headers=auth("support"),
                           json={"decision": "approve", "note": "Looks good"})
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "active"
    assert approved.json()["previous_status"] == "pending_review"

    notes = db.execute(
        select(Notification).where(Notification.user_id == accounts["farmer_amina"].id)
    ).scalars().all()
    assert any("isting" in n.title for n in notes)

    rejected_listing = _create_listing(client, auth, publish=False).json()
    client.post(f"{API}/listings/{rejected_listing['id']}/submit", headers=auth("farmer_amina"))
    rejected = client.post(f"{API}/listings/{rejected_listing['id']}/moderate", headers=auth("admin"),
                           json={"decision": "reject", "note": "Photo unclear"})
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["moderation_note"] == "Photo unclear"

    refreshed = client.post(f"{API}/listings/{draft['id']}/refresh", headers=auth("farmer_amina"),
                           params={"hours": 48})
    assert refreshed.status_code == 200
    assert refreshed.json()["extended_hours"] == 48


def test_listing_images_upload_and_delete(client, auth, db):
    listing = _create_listing(client, auth).json()

    upload = client.post(f"{API}/listings/{listing['id']}/images", headers=auth("farmer_amina"),
                         files={"file": ("produce.png", PNG, "image/png")})
    assert upload.status_code == 201, upload.text
    image = upload.json()
    assert image["url"].startswith("/uploads/")
    assert image["size_bytes"] == len(PNG)

    detail = client.get(f"{API}/listings/{listing['id']}", headers=auth("farmer_amina")).json()
    assert len(detail["photos"]) == 1
    assert detail["primary_photo_url"] == image["url"]
    assert db.get(ProduceImage, image["id"]) is not None

    listed = client.post(f"{API}/listings/{listing['id']}/images", headers=auth("farmer_tunde"),
                         files={"file": ("produce.png", PNG, "image/png")})
    assert listed.status_code == 403

    removed = client.delete(f"{API}/listings/{listing['id']}/images/{image['id']}",
                            headers=auth("farmer_amina"))
    assert removed.status_code == 200
    detail_after = client.get(f"{API}/listings/{listing['id']}", headers=auth("farmer_amina")).json()
    assert detail_after["photos"] == []
    assert detail_after["primary_photo_url"] is None


def test_duplicate_detection(client, auth):
    first = _create_listing(client, auth, quantity=5, unit_price=18000).json()
    second = _create_listing(client, auth, quantity=5.5, unit_price=18050).json()

    result = client.get(f"{API}/listings/duplicates/{second['id']}", headers=auth("farmer_amina"))
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["window_days"] == 7
    ids = [candidate["listing_id"] for candidate in body["candidates"]]
    assert first["id"] in ids
    top = next(c for c in body["candidates"] if c["listing_id"] == first["id"])
    assert top["similarity"] > 0.5
    assert any("same farmer" == reason for reason in top["reasons"])

    denied = client.get(f"{API}/listings/duplicates/{second['id']}", headers=auth("farmer_tunde"))
    assert denied.status_code == 403


def test_atomic_reservation_and_release(client, auth, db):
    listing = _create_listing(client, auth, quantity=1, unit="crate", quantity_kg=None) \
        if False else _create_listing(client, auth, quantity=1)
    listing = listing.json()
    assert listing["quantity_kg"] == 20.0

    first = client.post(f"{API}/listings/{listing['id']}/reserve", headers=auth("buyer_a"),
                        json={"quantity_kg": 8, "ttl_minutes": 30})
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["success"] is True
    assert body["remaining_kg"] == 12.0
    assert body["reserved_total_kg"] == 8.0
    assert body["reservation_id"]

    over = client.post(f"{API}/listings/{listing['id']}/reserve", headers=auth("buyer_b"),
                       json={"quantity_kg": 50})
    assert over.status_code == 409, over.text
    assert over.json()["error"]["code"] in {"insufficient_stock", "conflict"}

    db.expire_all()
    stored = db.get(ProduceListing, listing["id"])
    assert float(stored.quantity_reserved) == 8.0

    from app.services import inventory

    released = inventory.release(db, reservation_id=body["reservation_id"])
    db.commit()
    assert released["released"] == 1
    db.expire_all()
    assert float(db.get(ProduceListing, listing["id"]).quantity_reserved) == 0.0


def test_inventory_expire_stale_releases_stock(client, auth, db):
    from app.services import inventory

    listing = _create_listing(client, auth, quantity=2).json()
    result = inventory.reserve(db, listing["id"], 10, ttl_minutes=1)
    db.commit()
    assert result["success"] is True

    expired = inventory.expire_stale(db, now=utcnow() + timedelta(minutes=5))
    db.commit()
    assert expired["expired"] >= 1
    db.expire_all()
    assert float(db.get(ProduceListing, listing["id"]).quantity_reserved) == 0.0


def test_voice_listing_requires_confirmation(client, auth, db):
    before = client.get(f"{API}/listings/mine", headers=auth("farmer_amina")).json()["meta"]["total"]

    preview = client.post(f"{API}/listings/voice", headers=auth("farmer_amina"),
                          data={"transcript": "I have 20 crates of tomato at 18000 naira in Ilorin",
                                "confirm": "false"})
    assert preview.status_code == 200, preview.text
    extraction = preview.json()["extraction"]
    assert extraction["needs_confirmation"] is True
    assert extraction["fields"]["crop"]["value"] == "tomato"
    assert extraction["fields"]["quantity"]["value"] == 20
    assert extraction["fields"]["unit"]["value"] == "crate"
    assert extraction["fields"]["unit_price"]["value"] == 18000
    assert preview.json()["created"] is False
    assert client.get(f"{API}/listings/mine", headers=auth("farmer_amina")).json()["meta"]["total"] == before

    yoruba = client.post(f"{API}/listings/voice", headers=auth("farmer_amina"),
                         data={"transcript": "Mo ni tomati ni Ilorin", "confirm": "false"})
    assert yoruba.status_code == 200
    assert yoruba.json()["extraction"]["fields"]["crop"]["value"] == "tomato"

    audio_only = client.post(f"{API}/listings/voice", headers=auth("farmer_amina"),
                             files={"audio": ("note.webm", b"fake-audio", "audio/webm")})
    assert audio_only.status_code == 200
    assert audio_only.json()["extraction"]["needs_confirmation"] is True

    confirmed = client.post(f"{API}/listings/voice", headers=auth("farmer_amina"),
                            data={"transcript": "I have 20 crates of tomato at 18000 naira in Ilorin",
                                  "confirm": "true"})
    assert confirmed.status_code == 200, confirmed.text
    payload = confirmed.json()
    assert payload["created"] is True
    assert payload["listing"]["status"] == "draft"
    assert payload["listing"]["crop_name"] == "tomato"
    assert payload["listing"]["unit_price"] == 18000
    assert payload["listing"]["source_channel"] == "voice"


def test_listing_filter_metadata_and_expiry_helper(client, auth, db):
    meta = client.get(f"{API}/listings/meta/filters", headers=auth("farmer_amina"))
    assert meta.status_code == 200
    body = meta.json()
    assert body["crops"] and body["grades"] and "newest" in body["sort_options"]
    assert body["price_range_ngn"]["basis"].startswith("min/max")

    listing = _create_listing(client, auth).json()
    stored = db.get(ProduceListing, listing["id"])
    stored.expires_at = utcnow() - timedelta(hours=2)
    db.commit()

    from app.api.v1.routers.listings import expire_listings

    result = expire_listings(db)
    db.commit()
    assert result["expired"] >= 1
    db.expire_all()
    assert db.get(ProduceListing, listing["id"]).status == "expired"
