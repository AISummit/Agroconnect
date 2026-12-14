"""Crop catalogue, unit configuration and unit-conversion API tests.

Conversion factors must come from the ``units`` / ``crop_units`` tables, so the
tests pin the seeded tomato basket override (50 kg) against the platform
default basket (25 kg) to prove the database factor wins.
"""
from __future__ import annotations

import uuid

from sqlalchemy import select

from app.models import AuditLog, Crop, CropUnit, Unit

BASE = "/api/v1"


def _crop(db, name: str) -> Crop:
    db.rollback()
    return db.execute(select(Crop).where(Crop.name == name)).scalar_one()


# --------------------------------------------------------------------------- #
# catalogue
# --------------------------------------------------------------------------- #
def test_list_crops_returns_seeded_catalogue_with_filters(client):
    response = client.get(f"{BASE}/crops", params={"per_page": 50})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["meta"]["total"] >= 16
    names = {item["name"] for item in body["items"]}
    assert {"tomato", "maize", "yam", "cassava"} <= names
    assert all(item["is_active"] is True for item in body["items"])
    assert all(item["default_unit"] for item in body["items"])

    vegetables = client.get(f"{BASE}/crops", params={"category": "vegetable", "per_page": 50})
    assert vegetables.status_code == 200
    assert vegetables.json()["meta"]["total"] >= 4
    assert {item["category"] for item in vegetables.json()["items"]} == {"vegetable"}

    search = client.get(f"{BASE}/crops", params={"q": "tom"})
    assert search.status_code == 200
    assert [item["name"] for item in search.json()["items"]] == ["tomato"]

    december = client.get(f"{BASE}/crops", params={"season_month": 12, "per_page": 50})
    assert december.status_code == 200
    assert december.json()["meta"]["total"] >= 1
    assert all(12 in item["season_months"] for item in december.json()["items"])
    assert december.json()["filters"]["season_month"] == 12


def test_list_crops_paginates_with_correct_meta(client):
    first = client.get(f"{BASE}/crops", params={"per_page": 5, "page": 1})
    second = client.get(f"{BASE}/crops", params={"per_page": 5, "page": 2})
    assert first.status_code == 200 and second.status_code == 200
    meta = first.json()["meta"]
    assert meta["per_page"] == 5
    assert meta["pages"] == -(-meta["total"] // 5)
    assert meta["has_next"] is True
    assert meta["has_prev"] is False
    assert len(first.json()["items"]) == 5
    assert second.json()["meta"]["has_prev"] is True
    ids_first = {item["id"] for item in first.json()["items"]}
    ids_second = {item["id"] for item in second.json()["items"]}
    assert ids_first.isdisjoint(ids_second)
    assert first.json()["items"][0]["name"] < second.json()["items"][0]["name"]


def test_crop_detail_by_id_and_name_and_unknown(client, db):
    tomato = _crop(db, "tomato")
    by_id = client.get(f"{BASE}/crops/{tomato.id}")
    assert by_id.status_code == 200
    assert by_id.json()["name"] == "tomato"
    assert by_id.json()["default_unit"] == "crate"

    by_name = client.get(f"{BASE}/crops/MAIZE")
    assert by_name.status_code == 200
    assert by_name.json()["name"] == "maize"

    unknown = client.get(f"{BASE}/crops/{uuid.uuid4()}")
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "crop_not_found"


def test_create_crop_is_admin_only_and_audited(client, auth, db):
    payload = {
        "name": "Sesame White",
        "category": "grain",
        "default_unit": "bag_50",
        "default_shelf_life_days": 120,
        "season_months": [10, 11, 12],
        "description": "Hulled white sesame",
    }
    denied = client.post(f"{BASE}/crops", headers=auth("farmer_amina"), json=payload)
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "missing_permission"

    created = client.post(f"{BASE}/crops", headers=auth("admin"), json=payload)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["name"] == "sesame white"
    assert body["perishability_hours"] == 120 * 24
    assert body["grade_scale"] == ["A", "B", "C", "D"]

    duplicate = client.post(f"{BASE}/crops", headers=auth("admin"), json=payload)
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "crop_exists"

    unknown_unit = client.post(
        f"{BASE}/crops",
        headers=auth("admin"),
        json={"name": "Mystery Crop", "category": "other", "default_unit": "oxcart"},
    )
    assert unknown_unit.status_code == 422
    assert unknown_unit.json()["error"]["code"] == "unit_not_found"
    assert "oxcart" in unknown_unit.json()["error"]["details"]["units"]

    too_short = client.post(
        f"{BASE}/crops", headers=auth("admin"), json={"name": "x", "category": "other"}
    )
    assert too_short.status_code == 422

    db.rollback()
    row = db.execute(select(Crop).where(Crop.name == "sesame white")).scalar_one()
    assert row.default_unit == "bag_50"
    audit_row = db.execute(
        select(AuditLog).where(AuditLog.action == "crop.created", AuditLog.entity_id == row.id)
    ).scalar_one()
    assert audit_row.actor_role == "admin"


def test_update_crop_is_admin_only_and_validates(client, auth, db):
    crop = _crop(db, "okra")
    denied = client.patch(f"{BASE}/crops/{crop.id}", headers=auth("farmer_amina"), json={"default_shelf_life_days": 5})
    assert denied.status_code == 403

    updated = client.patch(
        f"{BASE}/crops/{crop.id}",
        headers=auth("admin"),
        json={"default_shelf_life_days": 4, "grade_scale": ["A", "B"], "is_active": False},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["default_shelf_life_days"] == 4
    assert updated.json()["grade_scale"] == ["A", "B"]
    assert updated.json()["is_active"] is False

    clash = client.patch(f"{BASE}/crops/{crop.id}", headers=auth("admin"), json={"name": "tomato"})
    assert clash.status_code == 409
    assert clash.json()["error"]["code"] == "crop_exists"

    bad_unit = client.patch(f"{BASE}/crops/{crop.id}", headers=auth("admin"), json={"default_unit": "wheelbarrow"})
    assert bad_unit.status_code == 422
    assert bad_unit.json()["error"]["code"] == "unit_not_found"

    unknown = client.patch(f"{BASE}/crops/{uuid.uuid4()}", headers=auth("admin"), json={"is_active": False})
    assert unknown.status_code == 404

    db.rollback()
    row = db.execute(select(Crop).where(Crop.id == crop.id)).scalar_one()
    assert row.default_shelf_life_days == 4
    assert row.is_active is False


# --------------------------------------------------------------------------- #
# units
# --------------------------------------------------------------------------- #
def test_list_units_exposes_nigerian_conventions(client):
    response = client.get(f"{BASE}/crops/units", params={"per_page": 50})
    assert response.status_code == 200, response.text
    body = response.json()
    codes = {item["code"]: item for item in body["items"]}
    assert {"kg", "crate", "bag_100", "bag_50", "basket", "tuber"} <= set(codes)
    assert codes["crate"]["kilograms"] == 20.0
    assert codes["bag_100"]["kilograms"] == 100.0
    assert codes["basket"]["kilograms"] == 25.0
    assert codes["tuber"]["kilograms"] == 2.5
    assert codes["kg"]["is_standard"] is True
    assert body["meta"]["total"] == len(body["items"]) or body["meta"]["total"] >= 10


def test_create_unit_is_admin_only_and_supports_crop_override(client, auth, db):
    payload = {"code": "sack_120", "label": "120 kg sack", "kilograms": 120, "category": "weight"}
    denied = client.post(f"{BASE}/crops/units", headers=auth("farmer_amina"), json=payload)
    assert denied.status_code == 403

    created = client.post(f"{BASE}/crops/units", headers=auth("admin"), json=payload)
    assert created.status_code == 201, created.text
    assert created.json()["code"] == "sack_120"
    assert created.json()["kilograms"] == 120.0

    duplicate = client.post(f"{BASE}/crops/units", headers=auth("admin"), json=payload)
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "unit_exists"

    tomato = _crop(db, "tomato")
    override = client.post(
        f"{BASE}/crops/units",
        headers=auth("admin"),
        json={"code": "sack_120", "label": "120 kg sack", "kilograms": 120,
              "crop_id": tomato.id, "source_note": "Tomato harvest sack (field weighed)"},
    )
    assert override.status_code == 201, override.text

    invalid = client.post(
        f"{BASE}/crops/units", headers=auth("admin"), json={"code": "zero_bag", "label": "Zero", "kilograms": 0}
    )
    assert invalid.status_code == 422

    unknown_crop = client.post(
        f"{BASE}/crops/units",
        headers=auth("admin"),
        json={"code": "crate", "label": "Crate", "kilograms": 21, "crop_id": str(uuid.uuid4())},
    )
    assert unknown_crop.status_code == 404
    assert unknown_crop.json()["error"]["code"] == "crop_not_found"

    db.rollback()
    unit_row = db.execute(select(Unit).where(Unit.code == "sack_120")).scalar_one()
    assert unit_row.kilograms == 120.0
    crop_unit = db.execute(
        select(CropUnit).where(CropUnit.crop_id == tomato.id, CropUnit.unit_code == "sack_120")
    ).scalar_one()
    assert crop_unit.kg_per_unit == 120.0
    assert "Tomato harvest sack" in crop_unit.source_note
    assert db.execute(
        select(AuditLog).where(AuditLog.action == "crop.unit_created", AuditLog.entity_id == unit_row.id)
    ).scalar_one()


# --------------------------------------------------------------------------- #
# conversion
# --------------------------------------------------------------------------- #
def test_convert_uses_crop_specific_database_factor(client, db):
    tomato = _crop(db, "tomato")
    with_crop = client.post(
        f"{BASE}/crops/convert",
        json={"quantity": 2, "from_unit": "basket", "to_unit": "kg", "crop_id": tomato.id},
    )
    assert with_crop.status_code == 200, with_crop.text
    body = with_crop.json()
    # crop_units seed: tomato basket = 50 kg, not the 25 kg platform default
    assert body["kg_per_from_unit"] == 50.0
    assert body["quantity_kg"] == 100.0
    assert body["converted_quantity"] == 100.0
    assert body["crop_name"] == "tomato"
    assert "crop_units" in body["provenance"]["resolver"]
    assert body["source"] == "app.services.units.kg_per_unit"

    platform = client.post(
        f"{BASE}/crops/convert", json={"quantity": 2, "from_unit": "basket", "to_unit": "kg"}
    )
    assert platform.status_code == 200
    assert platform.json()["kg_per_from_unit"] == 25.0
    assert platform.json()["quantity_kg"] == 50.0
    assert platform.json()["crop_id"] is None

    reverse = client.post(
        f"{BASE}/crops/convert",
        json={"quantity": 20, "from_unit": "crate", "to_unit": "kg", "crop_id": tomato.id},
    )
    assert reverse.status_code == 200
    assert reverse.json()["quantity_kg"] == 400.0
    assert reverse.json()["factor"] == 20.0


def test_convert_supports_unit_shaped_as_target(client, db):
    tomato = _crop(db, "tomato")
    response = client.post(
        f"{BASE}/crops/convert",
        json={"quantity": 100, "from_unit": "kg", "to_unit": "crate", "crop_id": tomato.id},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["quantity_kg"] == 100.0
    assert body["converted_quantity"] == 5.0
    assert body["kg_per_to_unit"] == 20.0


def test_convert_rejects_unknown_crop_unknown_unit_and_nonpositive_quantity(client, db):
    tomato = _crop(db, "tomato")

    unknown_crop = client.post(
        f"{BASE}/crops/convert",
        json={"quantity": 1, "from_unit": "crate", "to_unit": "kg", "crop_id": str(uuid.uuid4())},
    )
    assert unknown_crop.status_code == 404
    assert unknown_crop.json()["error"]["code"] == "crop_not_found"

    unknown_unit = client.post(
        f"{BASE}/crops/convert", json={"quantity": 1, "from_unit": "oxcart", "to_unit": "kg"}
    )
    assert unknown_unit.status_code == 422
    assert unknown_unit.json()["error"]["code"] == "unit_not_found"

    zero = client.post(
        f"{BASE}/crops/convert",
        json={"quantity": 0, "from_unit": "crate", "to_unit": "kg", "crop_id": tomato.id},
    )
    assert zero.status_code == 422
    assert zero.json()["error"]["code"] == "validation_error"

    negative = client.post(
        f"{BASE}/crops/convert", json={"quantity": -8, "from_unit": "kg", "to_unit": "kg"}
    )
    assert negative.status_code == 422

    missing_field = client.post(f"{BASE}/crops/convert", json={"quantity": 5, "from_unit": "kg"})
    assert missing_field.status_code == 422


def test_filter_metadata_matches_catalogue(client, db):
    response = client.get(f"{BASE}/crops/meta/filters")
    assert response.status_code == 200, response.text
    body = response.json()
    crop_names = {crop["name"] for crop in body["crops"]}
    assert "tomato" in crop_names
    assert "vegetable" in body["categories"]
    assert {"crate", "bag_100", "basket", "tuber", "kg"} <= set(body["units"])
    assert "A" in body["grades"]
    assert "Kwara" in body["states"]
    assert "created_at" in body["sort_options"]
