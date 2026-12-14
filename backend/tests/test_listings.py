"""Listing marketplace tests: creation, search, moderation, reservations, voice, expiry.

Every test runs against a freshly re-created + re-seeded database (``conftest``)
so the seeded demo listing ``LST-DEMO200`` (200 crates of tomato for farmer_amina)
is always present and assertions about totals stay deterministic.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select

from app.api.v1.routers.listings import expire_listings
from app.constants import (
    LISTING_ACTIVE,
    LISTING_DRAFT,
    LISTING_EXPIRED,
    LISTING_PARTIALLY_RESERVED,
    LISTING_PENDING,
    LISTING_REJECTED,
    LISTING_RESERVED,
    LISTING_SOLD,
)
from app.models import AuditLog, Crop, Match, Notification, ProduceImage, ProduceListing, utcnow

API = "/api/v1"
LISTINGS = f"{API}/listings"
DEMO_REF = "LST-DEMO200"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _crop(db, name: str) -> Crop:
    return db.execute(select(Crop).where(Crop.name == name)).scalar_one()


def _listing(db, reference: str = DEMO_REF) -> ProduceListing:
    db.expire_all()
    return db.execute(select(ProduceListing).where(ProduceListing.reference == reference)).scalar_one()


def _create(client, auth, db, **overrides) -> dict:
    payload = {
        "crop_id": _crop(db, "tomato").id,
        "quantity": 25,
        "unit": "crate",
        "unit_price": 17500,
        "quality_grade": "A",
        "state": "Kwara",
        "lga": "Asa",
        "description": "Fresh tomato crates ready for pickup",
        "publish": False,
    }
    payload.update(overrides)
    response = client.post(LISTINGS, json=payload, headers=auth("farmer_amina"))
    assert response.status_code == 201, response.text
    return response.json()


def _aware(value: datetime | None) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


# --------------------------------------------------------------------------- #
# creation
# --------------------------------------------------------------------------- #
def test_create_listing_draft_converts_units_and_derives_expiry(client, auth, db):
    body = _create(client, auth, db)

    assert body["reference"].startswith("LST-")
    assert body["status"] == LISTING_DRAFT
    assert body["currency"] == "NGN"
    assert body["quantity"] == 25
    assert body["unit"] == "crate"
    # 1 tomato crate is configured as 20 kg (platform crop-unit configuration).
    assert body["quantity_kg"] == 500
    assert body["quantity_reserved"] == 0
    assert body["available_kg"] == 500
    assert body["price_per_kg"] == 875.0  # 17,500 NGN per 20 kg crate
    assert body["state"] == "Kwara" and body["lga"] == "Asa"
    assert body["latitude"] is not None and body["longitude"] is not None
    assert body["farmer_id"]
    assert body["is_demo"] is False

    expires = _aware(datetime.fromisoformat(body["expires_at"]))
    hours = (expires - utcnow()).total_seconds() / 3600
    # tomato perishability is 96 h of platform configuration -> default lifetime
    assert 90 <= hours <= 97

    stored = _listing(db, body["reference"])
    assert stored.status == LISTING_DRAFT
    assert stored.crop_name == "tomato"
    assert stored.source_channel == "web"


def test_create_listing_publish_true_is_sellable_and_searchable(client, auth, db):
    body = _create(client, auth, db, quantity=40, unit_price=19000, publish=True)
    assert body["status"] == LISTING_ACTIVE

    response = client.get(LISTINGS, params={"q": body["reference"]})
    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [body["id"]]


def test_create_listing_requires_seller_permission(client, auth, db):
    payload = {"crop_id": _crop(db, "tomato").id, "quantity": 5, "unit": "kg"}
    response = client.post(LISTINGS, json=payload, headers=auth("buyer_a"))
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "missing_permission"


def test_create_listing_validation_failures(client, auth, db):
    tomato = _crop(db, "tomato").id

    zero_quantity = client.post(LISTINGS, json={"crop_id": tomato, "quantity": 0},
                               headers=auth("farmer_amina"))
    assert zero_quantity.status_code == 422
    assert zero_quantity.json()["error"]["code"] == "validation_error"

    unknown_crop = client.post(LISTINGS, json={"crop_id": "does-not-exist", "quantity": 10},
                               headers=auth("farmer_amina"))
    assert unknown_crop.status_code == 404
    assert unknown_crop.json()["error"]["code"] == "crop_not_found"

    inverted_window = client.post(
        LISTINGS,
        json={"crop_id": tomato, "quantity": 10, "available_from": "2026-12-20",
              "available_until": "2026-12-15"},
        headers=auth("farmer_amina"),
    )
    assert inverted_window.status_code == 422
    assert inverted_window.json()["error"]["code"] == "validation_error"

    bad_grade = client.post(LISTINGS, json={"crop_id": tomato, "quantity": 10, "quality_grade": "Z"},
                            headers=auth("farmer_amina"))
    assert bad_grade.status_code == 422


# --------------------------------------------------------------------------- #
# ownership
# --------------------------------------------------------------------------- #
def test_update_and_delete_are_owner_scoped(client, auth, db):
    listing = _listing(db)

    forbidden_update = client.patch(f"{LISTINGS}/{listing.id}", json={"unit_price": 1000},
                                   headers=auth("farmer_tunde"))
    assert forbidden_update.status_code == 403
    assert forbidden_update.json()["error"]["code"] == "not_listing_owner"

    forbidden_delete = client.delete(f"{LISTINGS}/{listing.id}", headers=auth("farmer_tunde"))
    assert forbidden_delete.status_code == 403

    ok_update = client.patch(f"{LISTINGS}/{listing.id}", json={"unit_price": 20000,
                                                              "description": "Updated by owner"},
                             headers=auth("farmer_amina"))
    assert ok_update.status_code == 200, ok_update.text
    assert ok_update.json()["unit_price"] == 20000
    assert _listing(db).unit_price == 20000

    created = _create(client, auth, db)
    deleted = client.delete(f"{LISTINGS}/{created['id']}", headers=auth("farmer_amina"))
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    remaining = db.execute(
        select(func.count()).select_from(ProduceListing).where(ProduceListing.id == created["id"])
    ).scalar()
    assert remaining == 0


def test_quantity_below_reserved_is_rejected(client, auth, db):
    listing = _listing(db)
    token = auth("buyer_a")
    reserve = client.post(f"{LISTINGS}/{listing.id}/reserve", json={"quantity_kg": 1000}, headers=token)
    assert reserve.status_code == 200, reserve.text

    shrink = client.patch(f"{LISTINGS}/{listing.id}", json={"quantity": 10, "unit": "crate"},
                          headers=auth("farmer_amina"))
    assert shrink.status_code == 422
    assert shrink.json()["error"]["code"] == "quantity_below_reserved"


# --------------------------------------------------------------------------- #
# public search
# --------------------------------------------------------------------------- #
def test_search_plain_returns_seeded_demo_listing(client):
    response = client.get(LISTINGS)
    assert response.status_code == 200
    body = response.json()
    assert body["meta"]["total"] >= 4
    references = {item["reference"] for item in body["items"]}
    assert DEMO_REF in references
    demo = next(item for item in body["items"] if item["reference"] == DEMO_REF)
    assert demo["crop_name"] == "tomato"
    assert demo["state"] == "Kwara"
    assert demo["quantity_kg"] == 4000
    assert demo["available_kg"] == 4000
    assert demo["farmer_name"]
    assert demo["currency"] == "NGN"


def test_search_crop_state_and_text_filters(client, db):
    crop_id = _crop(db, "tomato").id

    by_crop = client.get(LISTINGS, params={"crop_id": crop_id})
    assert by_crop.status_code == 200
    items = by_crop.json()["items"]
    assert items and all(item["crop_id"] == crop_id for item in items)
    assert DEMO_REF in {item["reference"] for item in items}

    by_state = client.get(LISTINGS, params={"crop_id": crop_id, "state": "kwara"})
    assert by_state.status_code == 200
    assert DEMO_REF in {item["reference"] for item in by_state.json()["items"]}

    other_state = client.get(LISTINGS, params={"state": "Lagos"})
    assert other_state.status_code == 200
    assert other_state.json()["items"] == []
    assert other_state.json()["meta"]["total"] == 0

    by_lga = client.get(LISTINGS, params={"lga": "Ilorin South"})
    assert {item["reference"] for item in by_lga.json()["items"]} == {"LST-DEMOMA1", "LST-DEMOON1"}

    by_text = client.get(LISTINGS, params={"q": "tomato"})
    assert DEMO_REF in {item["reference"] for item in by_text.json()["items"]}

    no_match = client.get(LISTINGS, params={"q": "sorghum-seed-xyz"})
    assert no_match.json()["meta"]["total"] == 0


def test_search_grade_price_and_farmer_filters(client, auth, db, accounts):
    by_grade = client.get(LISTINGS, params={"grade": "A"})
    assert by_grade.status_code == 200
    assert all(item["quality_grade"] == "A" for item in by_grade.json()["items"])
    assert DEMO_REF in {item["reference"] for item in by_grade.json()["items"]}

    expensive = client.get(LISTINGS, params={"min_price": 50000})
    assert {item["reference"] for item in expensive.json()["items"]} == {"LST-DEMOMA1", "LST-DEMOON1"}

    cheap = client.get(LISTINGS, params={"max_price": 2000})
    assert {item["reference"] for item in cheap.json()["items"]} == {"LST-DEMOPE1"}

    by_farmer = client.get(LISTINGS, params={"farmer_id": accounts["farmer_amina"].id})
    assert {item["reference"] for item in by_farmer.json()["items"]} == {DEMO_REF, "LST-DEMOPE1"}

    draft = _create(client, auth, db)
    drafts = client.get(LISTINGS, params={"status": LISTING_DRAFT})
    assert draft["id"] in {item["id"] for item in drafts.json()["items"]}
    # a draft is not part of the default (sellable) marketplace listing
    default = client.get(LISTINGS)
    assert draft["id"] not in {item["id"] for item in default.json()["items"]}


def test_search_pagination_envelope(client):
    first = client.get(LISTINGS, params={"per_page": 2, "page": 1})
    assert first.status_code == 200
    body = first.json()
    assert len(body["items"]) == 2
    assert body["meta"]["page"] == 1
    assert body["meta"]["per_page"] == 2
    assert body["meta"]["total"] >= 4
    assert body["meta"]["pages"] >= 2
    assert body["meta"]["has_next"] is True
    assert body["meta"]["has_prev"] is False

    second = client.get(LISTINGS, params={"per_page": 2, "page": 2})
    second_body = second.json()
    assert len(second_body["items"]) == 2
    assert second_body["meta"]["has_prev"] is True
    assert {i["id"] for i in body["items"]}.isdisjoint({i["id"] for i in second_body["items"]})


def test_search_radius_and_distance_sort(client):
    asa_lat, asa_lon = 8.3167, 4.4833  # KWARA_LGAS["Asa"]
    response = client.get(LISTINGS, params={"radius_km": 5, "lat": asa_lat, "lon": asa_lon,
                                            "sort": "distance"})
    assert response.status_code == 200
    items = response.json()["items"]
    assert items
    references = {item["reference"] for item in items}
    assert DEMO_REF in references
    assert "LST-DEMOMA1" not in references  # Ilorin South is ~15 km away
    assert all(item["distance_km"] is not None and item["distance_km"] <= 5 for item in items)
    distances = [item["distance_km"] for item in items]
    assert distances == sorted(distances)


def test_search_rejects_bad_sort_and_incomplete_geo(client):
    bad_sort = client.get(LISTINGS, params={"sort": "cheapest"})
    assert bad_sort.status_code == 422
    assert bad_sort.json()["error"]["code"] == "invalid_sort"

    radius_without_coords = client.get(LISTINGS, params={"radius_km": 10})
    assert radius_without_coords.status_code == 422
    assert radius_without_coords.json()["error"]["code"] == "radius_requires_coordinates"

    distance_without_coords = client.get(LISTINGS, params={"sort": "distance"})
    assert distance_without_coords.status_code == 422
    assert distance_without_coords.json()["error"]["code"] == "distance_requires_coordinates"


def test_meta_filters_and_mine(client, auth, db, accounts):
    meta = client.get(f"{LISTINGS}/meta/filters")
    assert meta.status_code == 200
    body = meta.json()
    assert any(c["name"] == "tomato" for c in body["crops"])
    assert body["grades"] == ["A", "B", "C", "D"]
    assert "Kwara" in body["states"]
    assert "distance" in body["sort_options"]
    assert body["price_range_ngn"]["max"] >= body["price_range_ngn"]["min"]

    mine = client.get(f"{LISTINGS}/mine", headers=auth("farmer_amina"))
    assert mine.status_code == 200
    references = {item["reference"] for item in mine.json()["items"]}
    assert DEMO_REF in references
    assert "LST-DEMOMA1" not in references

    other = client.get(f"{LISTINGS}/mine", headers=auth("farmer_tunde"))
    assert DEMO_REF not in {item["reference"] for item in other.json()["items"]}

    unauthorized = client.get(f"{LISTINGS}/mine")
    assert unauthorized.status_code == 401


def test_listing_detail_increments_views(client, db):
    listing = _listing(db)
    before = listing.views or 0
    response = client.get(f"{LISTINGS}/{listing.id}")
    assert response.status_code == 200
    assert response.json()["views"] == before + 1

    missing = client.get(f"{LISTINGS}/00000000-0000-0000-0000-000000000000")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "listing_not_found"


# --------------------------------------------------------------------------- #
# images
# --------------------------------------------------------------------------- #
def test_image_upload_and_delete(client, auth, db):
    listing = _listing(db)
    files = {"file": ("tomato.jpg", b"\xff\xd8\xff\xe0" + b"0" * 128, "image/jpeg")}
    uploaded = client.post(f"{LISTINGS}/{listing.id}/images", files=files, headers=auth("farmer_amina"))
    assert uploaded.status_code == 201, uploaded.text
    image = uploaded.json()
    assert image["url"].startswith("/uploads/listings/")
    assert image["content_type"] == "image/jpeg"
    assert image["size_bytes"] == 132

    detail = client.get(f"{LISTINGS}/{listing.id}")
    assert len(detail.json()["photos"]) == 1
    assert detail.json()["primary_photo_url"] == image["url"]

    db.expire_all()
    assert db.execute(
        select(func.count()).select_from(ProduceImage).where(ProduceImage.listing_id == listing.id)
    ).scalar() == 1

    removed = client.delete(f"{LISTINGS}/{listing.id}/images/{image['id']}", headers=auth("farmer_amina"))
    assert removed.status_code == 200
    assert removed.json()["deleted"] is True
    assert client.get(f"{LISTINGS}/{listing.id}").json()["photos"] == []


def test_image_upload_validates_type_and_owner(client, auth, db):
    listing = _listing(db)
    bad_type = client.post(
        f"{LISTINGS}/{listing.id}/images",
        files={"file": ("notes.txt", b"not an image", "text/plain")},
        headers=auth("farmer_amina"),
    )
    assert bad_type.status_code == 422

    not_owner = client.post(
        f"{LISTINGS}/{listing.id}/images",
        files={"file": ("tomato.png", b"\x89PNG\r\n\x1a\n" + b"0" * 32, "image/png")},
        headers=auth("farmer_tunde"),
    )
    assert not_owner.status_code == 403


# --------------------------------------------------------------------------- #
# moderation & submit
# --------------------------------------------------------------------------- #
def test_submit_then_moderate_approve_notifies_farmer(client, auth, db, accounts):
    created = _create(client, auth, db)

    submitted = client.post(f"{LISTINGS}/{created['id']}/submit", headers=auth("farmer_amina"))
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == LISTING_PENDING

    farmer_moderation = client.post(f"{LISTINGS}/{created['id']}/moderate",
                                    json={"decision": "approve"}, headers=auth("farmer_amina"))
    assert farmer_moderation.status_code == 403

    moderated = client.post(f"{LISTINGS}/{created['id']}/moderate",
                            json={"decision": "approve", "note": "Verified photos and grade"},
                            headers=auth("support"))
    assert moderated.status_code == 200, moderated.text
    body = moderated.json()
    assert body["status"] == LISTING_ACTIVE
    assert body["previous_status"] == LISTING_PENDING
    assert body["moderation_note"] == "Verified photos and grade"
    assert body["moderated_by"] == accounts["support"].id

    db.expire_all()
    notifications = db.execute(
        select(Notification).where(Notification.user_id == accounts["farmer_amina"].id,
                                   Notification.template == "listing.moderated")
    ).scalars().all()
    assert notifications, "farmer must be notified of the moderation decision"
    assert any(created["id"] in (n.payload or {}).get("listing_id", "") for n in notifications)


def test_moderate_reject_sets_rejected_and_reason(client, auth, db):
    created = _create(client, auth, db)
    client.post(f"{LISTINGS}/{created['id']}/submit", headers=auth("farmer_amina"))

    missing_reason = client.post(f"{LISTINGS}/{created['id']}/moderate",
                                 json={"decision": "reject"}, headers=auth("support"))
    assert missing_reason.status_code == 422
    assert missing_reason.json()["error"]["code"] == "moderation_reason_required"

    rejected = client.post(f"{LISTINGS}/{created['id']}/moderate",
                           json={"decision": "reject", "note": "Duplicate of LST-DEMO200",
                                 "risk_flags": ["duplicate"]},
                           headers=auth("admin"))
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == LISTING_REJECTED
    stored = _listing(db, created["reference"])
    assert stored.status == LISTING_REJECTED
    assert stored.moderation_note == "Duplicate of LST-DEMO200"
    assert stored.risk_flags == ["duplicate"]


def test_submit_status_transitions_follow_constants(client, auth, db):
    listing = _listing(db)  # seeded active listing
    conflict = client.post(f"{LISTINGS}/{listing.id}/submit", headers=auth("farmer_amina"))
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "invalid_status_transition"

    created = _create(client, auth, db)
    illegal_patch = client.patch(f"{LISTINGS}/{created['id']}", json={"status": LISTING_SOLD},
                                 headers=auth("farmer_amina"))
    assert illegal_patch.status_code == 409
    assert illegal_patch.json()["error"]["code"] == "invalid_status_transition"
    assert illegal_patch.json()["error"]["details"]["from"] == LISTING_DRAFT

    unknown = client.patch(f"{LISTINGS}/{created['id']}", json={"status": "submitted"},
                           headers=auth("farmer_amina"))
    assert unknown.status_code == 422
    assert unknown.json()["error"]["code"] == "invalid_status"


# --------------------------------------------------------------------------- #
# reservations
# --------------------------------------------------------------------------- #
def test_reserve_partial_then_over_reservation_is_conflict(client, auth, db):
    listing = _listing(db)
    buyer = auth("buyer_a")

    first = client.post(f"{LISTINGS}/{listing.id}/reserve", json={"quantity_kg": 1000, "ttl_minutes": 30},
                        headers=buyer)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["success"] is True
    assert body["quantity_kg"] == 1000
    assert body["reserved_total_kg"] == 1000
    assert body["remaining_kg"] == 3000
    assert body["reservation_id"]
    assert body["expires_at"]

    db.expire_all()
    stored = _listing(db)
    assert stored.quantity_reserved == 1000
    assert stored.quantity_kg == 4000
    assert stored.status == LISTING_PARTIALLY_RESERVED

    # Atomic conditional UPDATE: 4000 - 1000 = 3000 kg remain, so 3001 kg must fail.
    over = client.post(f"{LISTINGS}/{listing.id}/reserve", json={"quantity_kg": 3001}, headers=buyer)
    assert over.status_code == 409, over.text
    error = over.json()["error"]
    assert error["code"] == "insufficient_stock"
    assert error["details"]["remaining_kg"] == 3000
    assert error["details"]["requested_kg"] == 3001

    db.expire_all()
    assert _listing(db).quantity_reserved == 1000  # failed reservation changed nothing

    exact = client.post(f"{LISTINGS}/{listing.id}/reserve", json={"quantity_kg": 3000}, headers=buyer)
    assert exact.status_code == 200
    assert exact.json()["remaining_kg"] == 0

    db.expire_all()
    stored = _listing(db)
    assert stored.quantity_reserved == stored.quantity_kg == 4000
    assert stored.status == LISTING_RESERVED

    sold_out = client.post(f"{LISTINGS}/{listing.id}/reserve", json={"quantity_kg": 1}, headers=buyer)
    assert sold_out.status_code == 409


def test_expired_listing_cannot_be_reserved_and_refresh_extends(client, auth, db):
    listing = _listing(db)
    past = utcnow() - timedelta(hours=2)
    listing.expires_at = past
    db.commit()

    blocked = client.post(f"{LISTINGS}/{listing.id}/reserve", json={"quantity_kg": 100},
                          headers=auth("buyer_a"))
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "listing_expired"

    refreshed = client.post(f"{LISTINGS}/{listing.id}/refresh", params={"hours": 24},
                            headers=auth("farmer_amina"))
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["extended_hours"] == 24
    new_expiry = _aware(datetime.fromisoformat(refreshed.json()["expires_at"]))
    assert new_expiry > utcnow() + timedelta(hours=20)

    allowed = client.post(f"{LISTINGS}/{listing.id}/reserve", json={"quantity_kg": 100},
                          headers=auth("buyer_a"))
    assert allowed.status_code == 200


def test_expire_listings_job_hides_and_blocks_listing(client, auth, db):
    listing = _listing(db)
    listing.expires_at = utcnow() - timedelta(minutes=5)
    db.commit()

    result = expire_listings(db)
    db.commit()
    assert result["expired"] >= 1
    db.expire_all()
    assert _listing(db).status == LISTING_EXPIRED

    search = client.get(LISTINGS)
    assert DEMO_REF not in {item["reference"] for item in search.json()["items"]}

    blocked = client.post(f"{LISTINGS}/{listing.id}/reserve", json={"quantity_kg": 10},
                          headers=auth("buyer_a"))
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "listing_expired"


# --------------------------------------------------------------------------- #
# duplicates & matches
# --------------------------------------------------------------------------- #
def test_duplicate_detection_scores_overlapping_listing(client, auth, db):
    twin = _create(client, auth, db, quantity=210, unit_price=18000, publish=True,
                   available_from=date.today().isoformat(),
                   available_until=(date.today() + timedelta(days=3)).isoformat())

    response = client.get(f"{LISTINGS}/duplicates/{_listing(db).id}", headers=auth("support"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["rule"]
    assert body["listing_id"]
    candidate_ids = {c["listing_id"] for c in body["candidates"]}
    assert twin["id"] in candidate_ids
    candidate = next(c for c in body["candidates"] if c["listing_id"] == twin["id"])
    assert 0.5 < candidate["similarity"] <= 1.0
    assert "same farmer" in candidate["reasons"]
    assert any("quantity" in reason for reason in candidate["reasons"])
    assert candidate["reference"] == twin["reference"]

    # An unrelated listing (different farmer) is not a duplicate candidate.
    assert all(c["listing_id"] != _listing(db, "LST-DEMOMA1").id for c in body["candidates"])


def test_duplicates_require_owner_or_staff(client, auth, db):
    listing = _listing(db)
    assert client.get(f"{LISTINGS}/duplicates/{listing.id}").status_code == 401
    assert client.get(f"{LISTINGS}/duplicates/{listing.id}", headers=auth("farmer_tunde")).status_code == 403
    assert client.get(f"{LISTINGS}/duplicates/{listing.id}", headers=auth("farmer_amina")).status_code == 200


def test_matches_are_ranked_persisted_and_explained(client, auth, db):
    listing = _listing(db)
    response = client.get(f"{LISTINGS}/{listing.id}/matches", params={"limit": 5},
                          headers=auth("farmer_amina"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body.keys()) == {"items", "meta", "filters"}
    assert body["items"], "seeded tomato demand should produce at least one match"
    first = body["items"][0]
    assert first["listing_id"] == listing.id
    assert first["demand_id"]
    assert first["match_id"]
    assert 0.0 <= first["score"] <= 100.0
    assert first["explanation"] and "Compatibility" in first["explanation"]
    assert first["weights"]
    assert isinstance(first["feasible"], bool)
    assert first["status"] in {"proposed", "rejected"}
    assert body["filters"]["persisted"] == len(body["items"])

    db.expire_all()
    persisted = db.execute(select(Match).where(Match.listing_id == listing.id)).scalars().all()
    assert len(persisted) == len(body["items"])

    # Re-running updates the same rows instead of duplicating them.
    again = client.get(f"{LISTINGS}/{listing.id}/matches", params={"limit": 5}, headers=auth("farmer_amina"))
    assert again.status_code == 200
    db.expire_all()
    assert db.execute(select(func.count()).select_from(Match)
                      .where(Match.listing_id == listing.id)).scalar() == len(persisted)

    assert client.get(f"{LISTINGS}/{listing.id}/matches", headers=auth("farmer_tunde")).status_code == 403


def test_available_quantity_tracks_reservations(client, auth, db):
    listing = _listing(db)
    reserved = client.post(f"{LISTINGS}/{listing.id}/reserve", json={"quantity_kg": 500},
                           headers=auth("buyer_b"))
    assert reserved.status_code == 200

    detail = client.get(f"{LISTINGS}/{listing.id}").json()
    assert detail["quantity"] == 200
    assert detail["unit"] == "crate"
    assert detail["quantity_kg"] == 4000
    assert detail["quantity_reserved"] == 500
    assert detail["available_kg"] == 3500
    assert detail["status"] == LISTING_PARTIALLY_RESERVED


def test_audit_trail_records_every_listing_mutation(client, auth, db):
    created = _create(client, auth, db)
    client.post(f"{LISTINGS}/{created['id']}/submit", headers=auth("farmer_amina"))
    client.post(f"{LISTINGS}/{created['id']}/moderate", json={"decision": "approve"},
                headers=auth("support"))
    client.post(f"{LISTINGS}/{created['id']}/reserve", json={"quantity_kg": 100},
                headers=auth("buyer_a"))
    client.patch(f"{LISTINGS}/{created['id']}", json={"unit_price": 16500}, headers=auth("farmer_amina"))

    db.expire_all()
    actions = db.execute(
        select(AuditLog.action).where(AuditLog.entity_id == created["id"])
    ).scalars().all()
    assert {"listing.created", "listing.submitted", "listing.moderated_approve",
            "listing.reserved", "listing.updated"}.issubset(set(actions))


# --------------------------------------------------------------------------- #
# voice intake
# --------------------------------------------------------------------------- #
def test_voice_transcript_returns_heuristic_extraction_without_persisting(client, auth, db):
    before = db.execute(select(func.count()).select_from(ProduceListing)).scalar()
    transcript = ("I have 50 crates of tomato grade A at 18000 naira in Asa, Kwara, "
                  "harvest in 5 days")
    response = client.post(f"{LISTINGS}/voice", data={"transcript": transcript},
                           headers=auth("farmer_amina"))
    assert response.status_code == 200, response.text
    body = response.json()
    extraction = body["extraction"]
    assert body["created"] is False
    assert body["listing"] is None
    assert body["provider"] == "heuristic"
    assert extraction["provider"] == "heuristic"
    assert extraction["needs_confirmation"] is True
    assert extraction["extractor"] == "deterministic_rule_based"
    assert extraction["transcript"] == transcript

    fields = extraction["fields"]
    assert fields["crop"]["value"] == "tomato"
    assert fields["quantity"]["value"] == 50
    assert fields["unit"]["value"] == "crate"
    assert fields["unit_price"]["value"] == 18000
    assert fields["quality_grade"]["value"] == "A"
    assert fields["state"]["value"] == "Kwara"
    assert fields["lga"]["value"] == "Asa"
    assert fields["harvest_date"]["value"] == (date.today() + timedelta(days=5)).isoformat()
    assert "harvest_date" in body["confirmation_required_fields"]
    assert extraction["missing_fields"] == []
    assert any("deterministic rule-based heuristic" in note for note in extraction["notes"])

    db.expire_all()
    after = db.execute(select(func.count()).select_from(ProduceListing)).scalar()
    assert after == before, "voice intake must never persist a listing without confirmation"


def test_voice_detects_yoruba_crop_words(client, auth):
    response = client.post(f"{LISTINGS}/voice", data={"transcript": "Mo ni kereji tomati 30 crates"},
                           headers=auth("farmer_amina"))
    assert response.status_code == 200, response.text
    extraction = response.json()["extraction"]
    assert extraction["fields"]["crop"]["value"] == "tomato"
    assert extraction["fields"]["crop"]["source"].endswith(":yo")
    assert extraction["language"] == "yo"
    assert extraction["fields"]["quantity"]["value"] == 30


def test_voice_audio_only_is_labelled_heuristic_without_stt(client, auth):
    response = client.post(
        f"{LISTINGS}/voice",
        files={"audio": ("note.ogg", b"OggS" + b"0" * 64, "audio/ogg")},
        headers=auth("farmer_amina"),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["provider"] == "heuristic"
    assert body["extraction"]["needs_confirmation"] is True
    assert body["created"] is False
    assert "crop" in body["extraction"]["missing_fields"]
    assert any("speech-to-text" in note for note in body["extraction"]["notes"])


def test_voice_requires_input_and_seller_permission(client, auth):
    empty = client.post(f"{LISTINGS}/voice", data={"transcript": ""}, headers=auth("farmer_amina"))
    assert empty.status_code == 422
    assert empty.json()["error"]["code"] == "missing_voice_input"

    no_body = client.post(f"{LISTINGS}/voice", headers=auth("farmer_amina"))
    assert no_body.status_code == 422

    forbidden = client.post(f"{LISTINGS}/voice", data={"transcript": "20 kg of pepper"},
                            headers=auth("buyer_a"))
    assert forbidden.status_code == 403


def test_voice_confirm_creates_explicit_draft(client, auth, db):
    response = client.post(
        f"{LISTINGS}/voice",
        data={"transcript": "40 crates of tomato at 17000 naira in Ilorin West, Kwara",
              "confirm": "true"},
        headers=auth("farmer_amina"),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] is True
    assert body["listing"]["status"] == LISTING_DRAFT
    assert body["listing"]["source_channel"] == "voice"
    assert body["listing"]["quantity"] == 40
    assert body["listing"]["quantity_kg"] == 800
    db.expire_all()
    stored = _listing(db, body["listing"]["reference"])
    assert stored.source_channel == "voice"
    assert stored.unit_price == 17000
