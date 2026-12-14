"""Demand request domain tests: create/patch/close, ownership, validation, filters,
aggregation, recurrence templates and the explainable demand-side match preview."""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from app.models import AuditLog, Crop, DemandRequest, Match
from app.services.matching import WEIGHTS

API = "/api/v1"


def _tomato(db) -> Crop:
    db.rollback()
    return db.execute(select(Crop).where(Crop.name == "tomato")).scalar_one()


def _demand(db, reference: str) -> DemandRequest:
    db.rollback()
    return db.execute(select(DemandRequest).where(DemandRequest.reference == reference)).scalar_one()


def _fresh(db):
    db.rollback()


def test_create_demand_converts_units_and_opens(client, auth, accounts, db):
    tomato = _tomato(db)
    required_by = date.today() + timedelta(days=4)
    response = client.post(
        f"{API}/demand",
        headers=auth("buyer_a"),
        json={
            "crop_id": tomato.id,
            "quantity": 50,
            "unit": "crate",
            "quality_grade_min": "b",
            "max_unit_price": 19000,
            "budget_min": 900000,
            "budget_max": 1000000,
            "delivery_address": "Mandate Market, Ilorin",
            "required_by": required_by.isoformat(),
            "notes": "Weekly restaurant supply",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["reference"].startswith("DMD-")
    assert body["buyer_id"] == accounts["buyer_a"].id
    assert body["buyer_name"] == "Grace Nnamdi"
    assert body["crop_id"] == tomato.id
    assert body["quantity"] == 50.0
    assert body["unit"] == "crate"
    assert body["quantity_kg"] == 1000.0  # 50 crates x 20 kg (documented tomato crate factor)
    assert body["quantity_remaining_kg"] == 1000.0
    assert body["quality_grade_min"] == "B"
    assert body["status"] == "open"
    assert body["currency"] == "NGN"
    assert body["state"] == "Kwara"
    assert body["required_by"] == required_by.isoformat()
    assert body["expires_at"] is not None

    _fresh(db)
    row = db.execute(select(DemandRequest).where(DemandRequest.id == body["id"])).scalar_one()
    assert row.status == "open" and row.quantity_kg == 1000.0
    audit_row = db.execute(
        select(AuditLog).where(AuditLog.action == "demand.created", AuditLog.entity_id == body["id"])
    ).scalar_one_or_none()
    assert audit_row is not None and audit_row.actor_id == accounts["buyer_a"].id


def test_create_demand_rejects_unknown_crop_and_bad_quantities(client, auth, db):
    tomato = _tomato(db)
    unknown = client.post(f"{API}/demand", headers=auth("buyer_a"),
                          json={"crop_id": "00000000-0000-0000-0000-000000000000", "quantity": 10})
    assert unknown.status_code == 404, unknown.text
    assert unknown.json()["error"]["code"] == "crop_not_found"

    for bad in (0, -5):
        response = client.post(f"{API}/demand", headers=auth("buyer_a"),
                               json={"crop_id": tomato.id, "quantity": bad})
        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "validation_error"

    grade = client.post(f"{API}/demand", headers=auth("buyer_a"),
                        json={"crop_id": tomato.id, "quantity": 5, "quality_grade_min": "Z"})
    assert grade.status_code == 422


def test_create_demand_rejects_invalid_window_budget_and_recurrence(client, auth, db):
    tomato = _tomato(db)
    base = {"crop_id": tomato.id, "quantity": 10, "unit": "kg"}

    past = client.post(f"{API}/demand", headers=auth("buyer_a"),
                       json={**base, "required_by": (date.today() - timedelta(days=1)).isoformat()})
    assert past.status_code == 422, past.text
    assert "required_by" in past.text

    budget = client.post(f"{API}/demand", headers=auth("buyer_a"),
                         json={**base, "budget_min": 50000, "budget_max": 1000})
    assert budget.status_code == 422, budget.text

    no_rule = client.post(f"{API}/demand", headers=auth("buyer_a"), json={**base, "is_recurring": True})
    assert no_rule.status_code == 422, no_rule.text
    assert no_rule.json()["error"]["code"] == "invalid_recurrence"

    bad_rule = client.post(f"{API}/demand", headers=auth("buyer_a"),
                           json={**base, "is_recurring": True, "recurrence_rule": "someday soon"})
    assert bad_rule.status_code == 422, bad_rule.text
    assert bad_rule.json()["error"]["code"] == "invalid_recurrence"


def test_list_demands_scoping_filters_and_page_envelope(client, auth, db):
    tomato = _tomato(db)
    own = client.get(f"{API}/demand", headers=auth("buyer_a"))
    assert own.status_code == 200, own.text
    own_body = own.json()
    assert set(own_body) >= {"items", "meta", "filters"}
    assert own_body["meta"]["total"] == 1
    assert own_body["filters"]["scope"] == "own"
    assert set(own_body["meta"]) >= {"page", "per_page", "total", "pages", "has_next", "has_prev"}

    every = client.get(f"{API}/demand", headers=auth("admin"))
    assert every.status_code == 200
    assert every.json()["meta"]["total"] == 2
    assert every.json()["filters"]["scope"] == "all"

    by_crop = client.get(f"{API}/demand?crop_id={tomato.id}&state=kwara", headers=auth("admin"))
    assert by_crop.status_code == 200
    assert by_crop.json()["meta"]["total"] == 2

    open_only = client.get(f"{API}/demand?status=open", headers=auth("admin"))
    assert open_only.json()["meta"]["total"] == 2

    window = client.get(f"{API}/demand?required_before={(date.today() + timedelta(days=30)).isoformat()}",
                        headers=auth("admin"))
    assert window.json()["meta"]["total"] == 2
    far = client.get(f"{API}/demand?required_before={date.today().isoformat()}", headers=auth("admin"))
    assert far.json()["meta"]["total"] == 0

    invalid = client.get(f"{API}/demand?status=bogus", headers=auth("admin"))
    assert invalid.status_code == 422, invalid.text
    assert invalid.json()["error"]["code"] == "invalid_status"


def test_buyer_cannot_read_or_mutate_another_buyers_demand(client, auth, db):
    demand = _demand(db, "DMD-DEMOA100")

    read = client.get(f"{API}/demand/{demand.id}", headers=auth("buyer_b"))
    assert read.status_code == 403, read.text
    assert read.json()["error"]["code"] == "not_demand_owner"

    patch = client.patch(f"{API}/demand/{demand.id}", headers=auth("buyer_b"), json={"notes": "hijack"})
    assert patch.status_code == 403

    close = client.post(f"{API}/demand/{demand.id}/close", headers=auth("buyer_b"), json={"status": "cancelled"})
    assert close.status_code == 403

    seller_view = client.get(f"{API}/demand/{demand.id}", headers=auth("farmer_amina"))
    assert seller_view.status_code == 200, seller_view.text
    assert seller_view.json()["reference"] == "DMD-DEMOA100"

    staff_view = client.get(f"{API}/demand/{demand.id}", headers=auth("admin"))
    assert staff_view.status_code == 200

    by_reference = client.get(f"{API}/demand/DMD-DEMOA100", headers=auth("buyer_a"))
    assert by_reference.status_code == 200
    assert by_reference.json()["id"] == demand.id


def test_patch_demand_recomputes_kg_and_validates_status(client, auth, db):
    demand = _demand(db, "DMD-DEMOA100")
    response = client.patch(f"{API}/demand/{demand.id}", headers=auth("buyer_a"),
                            json={"quantity": 120, "unit": "crate",
                                  "required_by": (date.today() + timedelta(days=6)).isoformat()})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["quantity"] == 120.0
    assert body["quantity_kg"] == 2400.0
    assert body["quantity_remaining_kg"] == 2400.0

    bad_status = client.patch(f"{API}/demand/{demand.id}", headers=auth("buyer_a"), json={"status": "banana"})
    assert bad_status.status_code == 422, bad_status.text
    assert bad_status.json()["error"]["code"] == "invalid_status"

    bad_qty = client.patch(f"{API}/demand/{demand.id}", headers=auth("buyer_a"), json={"quantity": 0})
    assert bad_qty.status_code == 422

    bad_budget = client.patch(f"{API}/demand/{demand.id}", headers=auth("buyer_a"),
                              json={"budget_min": 900000, "budget_max": 1000})
    assert bad_budget.status_code == 422

    _fresh(db)
    assert _demand(db, "DMD-DEMOA100").quantity_kg == 2400.0


def test_close_demand_lifecycle_and_locked_after_close(client, auth, db):
    demand = _demand(db, "DMD-DEMOA100")
    first = client.post(f"{API}/demand/{demand.id}/close", headers=auth("buyer_a"),
                        json={"status": "cancelled", "reason": "Sourced locally"})
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "cancelled"

    again = client.post(f"{API}/demand/{demand.id}/close", headers=auth("buyer_a"), json={"status": "cancelled"})
    assert again.status_code == 409, again.text
    assert again.json()["error"]["code"] == "already_closed"

    locked = client.patch(f"{API}/demand/{demand.id}", headers=auth("buyer_a"), json={"notes": "late edit"})
    assert locked.status_code == 409, locked.text
    assert locked.json()["error"]["code"] == "invalid_status_transition"

    fulfil = _demand(db, "DMD-DEMOB100")
    done = client.post(f"{API}/demand/{fulfil.id}/close", headers=auth("buyer_b"), json={"status": "fulfilled"})
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "fulfilled"
    assert done.json()["quantity_remaining_kg"] == 0.0

    invalid = client.post(f"{API}/demand/{demand.id}/close", headers=auth("buyer_a"), json={"status": "open"})
    assert invalid.status_code == 422

    _fresh(db)
    audit_row = db.execute(
        select(AuditLog).where(AuditLog.action == "demand.cancelled", AuditLog.entity_id == demand.id)
    ).scalar_one_or_none()
    assert audit_row is not None


def test_recurring_template_create_and_list(client, auth, db):
    tomato = _tomato(db)
    required_by = date.today() + timedelta(days=3)
    created = client.post(f"{API}/demand", headers=auth("buyer_a"),
                          json={"crop_id": tomato.id, "quantity": 20, "unit": "crate",
                                "is_recurring": True, "recurrence_rule": "weekly",
                                "required_by": required_by.isoformat()})
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["is_recurring"] is True
    assert body["recurrence_rule"] == "weekly"
    assert body["next_occurrence"] == (required_by + timedelta(days=7)).isoformat()

    template = client.post(f"{API}/demand/{body['id']}/recurring", headers=auth("buyer_a"),
                           json={"recurrence_rule": "every 3 days"})
    assert template.status_code == 200, template.text
    parsed = template.json()
    assert parsed["parsed"]["frequency"] == "day"
    assert parsed["parsed"]["interval"] == 3
    assert parsed["next_occurrence"] == (required_by + timedelta(days=3)).isoformat()
    assert parsed["following_occurrence"] == (required_by + timedelta(days=6)).isoformat()

    mine = client.get(f"{API}/demand/recurring", headers=auth("buyer_a"))
    assert mine.status_code == 200, mine.text
    assert mine.json()["meta"]["total"] == 1
    assert mine.json()["items"][0]["id"] == body["id"]
    assert mine.json()["filters"]["scope"] == "own"

    other = client.get(f"{API}/demand/recurring", headers=auth("buyer_b"))
    assert other.status_code == 200
    assert other.json()["meta"]["total"] == 0

    staff = client.get(f"{API}/demand/recurring", headers=auth("admin"))
    assert staff.status_code == 200
    assert staff.json()["meta"]["total"] == 1
    assert staff.json()["filters"]["scope"] == "all"

    invalid = client.post(f"{API}/demand/{body['id']}/recurring", headers=auth("buyer_a"),
                          json={"recurrence_rule": "someday"})
    assert invalid.status_code == 422, invalid.text
    assert invalid.json()["error"]["code"] == "invalid_recurrence"

    foreign = client.post(f"{API}/demand/{body['id']}/recurring", headers=auth("buyer_b"),
                          json={"recurrence_rule": "daily"})
    assert foreign.status_code == 403


def test_demand_summary_aggregates_open_demand_from_queries(client, auth, db):
    response = client.get(f"{API}/demand/meta/summary", headers=auth("admin"))
    assert response.status_code == 200, response.text
    body = response.json()
    tomato_row = next(
        (row for row in body["rows"] if row["crop_name"] == "tomato" and row["state"] == "Kwara"), None
    )
    assert tomato_row is not None
    assert tomato_row["demand_count"] == 2
    assert tomato_row["quantity_kg"] == 4000.0  # 2 x 100 crates x 20 kg
    assert tomato_row["remaining_kg"] == 4000.0
    assert tomato_row["buyers"] == 2
    assert tomato_row["earliest_required_by"] is not None

    assert body["totals"]["demand_count"] == 2
    assert body["totals"]["quantity_kg"] == 4000.0
    assert body["totals"]["crops"] >= 1
    assert body["totals"]["states"] >= 1

    empty = client.get(f"{API}/demand/meta/summary?state=Oyo", headers=auth("admin"))
    assert empty.status_code == 200
    assert empty.json()["totals"]["demand_count"] == 0
    assert empty.json()["rows"] == []

    tomato = _tomato(db)
    by_crop = client.get(f"{API}/demand/meta/summary?crop_id={tomato.id}", headers=auth("admin"))
    assert by_crop.json()["totals"]["demand_count"] == 2

    demand = _demand(db, "DMD-DEMOA100")
    closed = client.post(f"{API}/demand/{demand.id}/close", headers=auth("buyer_a"), json={"status": "cancelled"})
    assert closed.status_code == 200, closed.text

    after = client.get(f"{API}/demand/meta/summary", headers=auth("admin")).json()
    row = next(row for row in after["rows"] if row["crop_name"] == "tomato" and row["state"] == "Kwara")
    assert row["demand_count"] == 1
    assert row["quantity_kg"] == 2000.0
    assert row["buyers"] == 1
    assert after["totals"]["demand_count"] == 1


def test_demand_match_preview_is_explainable_and_scoped(client, auth, db):
    demand = _demand(db, "DMD-DEMOA100")
    response = client.get(f"{API}/demand/{demand.id}/matches", headers=auth("buyer_a"))
    assert response.status_code == 200, response.text
    payload = response.json()
    assert set(payload) >= {"items", "meta", "filters"}
    assert payload["meta"]["total"] >= 1
    assert payload["filters"]["persisted"] is False
    items = payload["items"]
    assert len(items) >= 1
    top = items[0]
    assert top["listing_reference"] == "LST-DEMO200"
    assert top["match_id"] is None  # preview only; /matches/run persists
    assert isinstance(top["score"], (int, float)) and top["score"] > 0
    assert set(top["components"]) == set(WEIGHTS)
    assert top["weights"] == WEIGHTS
    assert "Compatibility" in top["explanation"]
    assert "Weighted contributions" in top["explanation"]
    assert top["feasible"] is True
    assert top["distance_km"] is not None

    limited = client.get(f"{API}/demand/{demand.id}/matches?limit=1", headers=auth("buyer_a"))
    assert len(limited.json()["items"]) == 1
    assert limited.json()["meta"]["per_page"] == 1

    too_high = client.get(f"{API}/demand/{demand.id}/matches?min_score=101", headers=auth("buyer_a"))
    assert too_high.status_code == 422

    forbidden = client.get(f"{API}/demand/{demand.id}/matches", headers=auth("buyer_b"))
    assert forbidden.status_code == 403

    seller = client.get(f"{API}/demand/{demand.id}/matches", headers=auth("farmer_amina"))
    assert seller.status_code == 200

    _fresh(db)
    assert db.execute(select(Match)).scalars().all() == []
