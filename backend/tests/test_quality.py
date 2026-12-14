"""Quality assessment tests: heuristic labelling, persistence, validation, guide."""
from __future__ import annotations

import io

from PIL import Image, ImageDraw
from sqlalchemy import select

from app.models import Crop, ProduceListing, QualityAssessment
from app.services import units as unit_service

BASE = "/api/v1"


def _png_bytes(*, size=(900, 700), base=(205, 45, 35), patterned=True) -> bytes:
    image = Image.new("RGB", size, base)
    if patterned:
        draw = ImageDraw.Draw(image)
        for step in range(0, size[0], 30):
            draw.ellipse([step, int(size[1] * 0.12), step + 130, int(size[1] * 0.6)],
                         fill=(235, 70 + (step % 90), 55))
        draw.rectangle([0, int(size[1] * 0.72), size[0], size[1]], fill=(40, 110, 45))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _assess(client, auth, listing_id: str, data: bytes, filename: str = "produce.png"):
    return client.post(
        f"{BASE}/quality/assess",
        data={"listing_id": listing_id},
        files={"image": (filename, data, "image/png")},
        headers=auth("farmer_amina"),
    )


def _new_listing(db, accounts, *, reference: str, grade: str) -> ProduceListing:
    crop = db.execute(select(Crop).where(Crop.name == "tomato")).scalar_one()
    factor, _ = unit_service.kg_per_unit(db, "crate", crop.id, crop.name)
    listing = ProduceListing(
        reference=reference, farmer_id=accounts["farmer_amina"].id, crop_id=crop.id,
        crop_name="tomato", quantity=10, unit="crate", quantity_kg=round(10 * factor, 3),
        unit_price=18000, quality_grade=grade, status="active", state="Kwara", lga="Asa",
        is_demo=True,
    )
    db.add(listing)
    db.commit()
    return listing


def test_heuristic_assessment_is_labelled_persisted_and_deterministic(client, db, auth):
    payload = _png_bytes()
    first = _assess(client, auth, "LST-DEMO200", payload)
    assert first.status_code == 201, first.text
    body = first.json()

    assert body["provider"] == "heuristic"
    assert body["is_estimate"] is True
    assert body["method"] == "visual_estimate_heuristic"
    assert 0.0 < body["confidence"] <= 0.60
    assert body["grade_suggestion"] in {"A", "B", "C", "D"}
    assert body["is_certified_inspection"] is False
    assert "not a certified inspection" in body["disclosure"]
    assert body["findings"] and all(isinstance(item, str) for item in body["findings"])
    indicators = body["visible_indicators"]
    assert indicators["width"] == 900 and indicators["height"] == 700
    assert indicators["format"] == "png" and indicators["size_bytes"] == len(payload)
    assert indicators["provider"] == "heuristic"
    assert body["listing_grade"] == "A"
    assert body["inspection_recommendation"]
    stored = db.get(QualityAssessment, body["id"])
    assert stored is not None
    assert stored.method == "visual_estimate_heuristic"
    assert stored.visible_indicators["provider"] == "heuristic"
    assert stored.listing_id == body["listing_id"]

    second = _assess(client, auth, "LST-DEMO200", payload)
    assert second.status_code == 201
    repeat = second.json()
    assert repeat["confidence"] == body["confidence"]
    assert repeat["grade_suggestion"] == body["grade_suggestion"]
    assert repeat["visible_indicators"]["quality_score"] == indicators["quality_score"]

    listed = client.get(f"{BASE}/quality/assessments?listing_id={body['listing_id']}",
                        headers=auth("farmer_amina"))
    assert listed.status_code == 200
    assert listed.json()["meta"]["total"] == 2
    assert listed.json()["items"][0]["listing_id"] == body["listing_id"]

    detail = client.get(f"{BASE}/quality/assessments/{body['id']}", headers=auth("farmer_amina"))
    assert detail.status_code == 200
    assert detail.json()["id"] == body["id"]
    assert client.get(f"{BASE}/quality/assessments/does-not-exist",
                      headers=auth("farmer_amina")).status_code == 404


def test_assess_validation_requires_listing_and_image(client, auth):
    no_image = client.post(f"{BASE}/quality/assess", json={"listing_id": "LST-DEMO200"},
                           headers=auth("farmer_amina"))
    assert no_image.status_code == 422
    assert no_image.json()["error"]["code"] == "image_required"

    no_listing = client.post(f"{BASE}/quality/assess", data={},
                             files={"image": ("x.png", _png_bytes(), "image/png")},
                             headers=auth("farmer_amina"))
    assert no_listing.status_code == 422
    assert no_listing.json()["error"]["code"] == "listing_id_required"

    unknown = _assess(client, auth, "LST-NOT-THERE", _png_bytes())
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "listing_not_found"

    empty = client.post(f"{BASE}/quality/assess", data={"listing_id": "LST-DEMO200"},
                        files={"image": ("empty.png", b"", "image/png")},
                        headers=auth("farmer_amina"))
    assert empty.status_code == 422
    assert empty.json()["error"]["code"] == "image_empty"


def test_assess_rejects_unreadable_image(client, db, auth):
    before = db.execute(select(QualityAssessment)).scalars().all()
    response = _assess(client, auth, "LST-DEMO200", b"this is not an image")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_image"
    assert db.execute(select(QualityAssessment)).scalars().all() == before


def test_low_information_image_flags_damage(client, auth):
    flat = _png_bytes(size=(320, 240), base=(128, 128, 128), patterned=False)
    response = _assess(client, auth, "LST-DEMO200", flat, filename="flat.png")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["visible_indicators"]["contrast"] == 0.0
    assert body["damage_detected"] is True
    assert body["damage_notes"]
    assert body["recommend_inspection"] is True
    assert body["confidence"] < 0.60
    joined = " ".join(body["findings"]).lower()
    assert "contrast" in joined and "saturation" in joined


def test_listing_grade_never_raised_by_visual_estimate(client, db, auth, accounts):
    low_grade = _new_listing(db, accounts, reference="TST-GRADE-D", grade="D")
    response = _assess(client, auth, low_grade.id, _png_bytes())
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["listing_grade"] == "D"
    assert body["grade_suggestion"] == "D"
    assert body["grade_agreement"] == "agrees_with_listing_grade"
    assert any("never" in finding and "certified inspection" in finding for finding in body["findings"])


def test_guide_is_public_and_built_from_crop_grade_scale(client, db):
    public = client.get(f"{BASE}/quality/guide")
    assert public.status_code == 200, public.text
    body = public.json()
    assert set(body["grades"]) == {"A", "B", "C", "D"}
    assert "crops.grade_scale" in body["source"]
    assert body["grades"]["A"]["crops"], "grade rows should record which crops use them"
    assert body["certification_note"] and body["shelf_life_basis"]
    assert body["methods"]

    tomato = db.execute(select(Crop).where(Crop.name == "tomato")).scalar_one()
    tomato.grade_scale = ["A", "B", "C", "D", "E"]
    db.commit()
    changed = client.get(f"{BASE}/quality/guide")
    assert changed.status_code == 200
    assert "E" in changed.json()["grades"]
    assert changed.json()["grade_order"][:4] == ["A", "B", "C", "D"]


def test_assess_from_image_url_json_body(client, auth, tmp_path):
    path = tmp_path / "tomato.png"
    path.write_bytes(_png_bytes(size=(640, 480)))
    response = client.post(
        f"{BASE}/quality/assess",
        json={"listing_id": "LST-DEMOPE1", "image_url": f"file://{path}"},
        headers=auth("farmer_amina"),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["image_url"] == f"file://{path}"
    assert body["crop_name"] == "pepper"
    assert body["provider"] == "heuristic"
    assert body["visible_indicators"]["width"] == 640

    filtered = client.get(f"{BASE}/quality/assessments?listing_id={body['listing_id']}",
                          headers=auth("farmer_amina"))
    assert filtered.status_code == 200
    assert filtered.json()["meta"]["total"] == 1
    assert filtered.json()["items"][0]["id"] == body["id"]
