"""Demand, quotes-listing, matching API and inventory-helper tests."""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from app.models import DemandRequest, Match, Notification, Quote, User, utcnow

API = "/api/v1"


def _items(payload):
    return payload["items"] if isinstance(payload, dict) and "items" in payload else payload


def _demand_id(client, auth, reference: str) -> str:
    rows = client.get(f"{API}/demand", headers=auth("buyer_a")).json()["items"]
    for row in rows:
        if row["reference"] == reference:
            return row["id"]
    raise AssertionError(f"demand {reference} not visible")


def _tomato_id(client, auth) -> str:
    return client.get(f"{API}/crops?q=tomato", headers=auth("farmer_amina")).json()["items"][0]["id"]


def _listing_id(client, auth, reference: str = "LST-DEMO200") -> str:
    rows = client.get(f"{API}/listings?crop_name=tomato&sort=newest", headers=auth("farmer_amina")).json()["items"]
    for row in rows:
        if row["reference"] == reference:
            return row["id"]
    return rows[0]["id"]


# --------------------------------------------------------------------------- #
# demand CRUD
# --------------------------------------------------------------------------- #
def test_create_demand_converts_units(client, auth, db):
    created = client.post(f"{API}/demand", headers=auth("buyer_a"), json={
        "crop_id": _tomato_id(client, auth),
        "quantity": 5,
        "unit": "crate",
        "quality_grade_min": "B",
        "max_unit_price": 19000,
        "budget_min": 80000,
        "budget_max": 95000,
        "state": "Kwara",
        "lga": "Ilorin West",
        "required_by": (date.today() + timedelta(days=3)).isoformat(),
        "notes": "Need ripe tomatoes",
    })
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["reference"].startswith("DMD-")
    assert body["quantity_kg"] == 100.0  # 5 crates x 20 kg
    assert body["quantity_remaining_kg"] == 100.0
    assert body["status"] == "open"
    assert body["buyer_id"]
    assert body["latitude"] is not None  # resolved from state/LGA centroid

    stored = db.get(DemandRequest, body["id"])
    assert stored is not None and float(stored.quantity_kg) == 100.0

    bad_budget = client.post(f"{API}/demand", headers=auth("buyer_a"), json={
        "crop_id": _tomato_id(client, auth), "quantity": 1, "budget_min": 100, "budget_max": 50,
    })
    assert bad_budget.status_code == 422

    forbidden = client.post(f"{API}/demand", headers=auth("transporter"), json={
        "crop_id": _tomato_id(client, auth), "quantity": 1,
    })
    assert forbidden.status_code == 403


def test_demand_list_role_scoping(client, auth, accounts):
    buyer_view = client.get(f"{API}/demand", headers=auth("buyer_a")).json()["items"]
    assert buyer_view
    assert {row["buyer_id"] for row in buyer_view} == {accounts["buyer_a"].id}

    farmer_view = client.get(f"{API}/demand", headers=auth("farmer_amina")).json()["items"]
    assert farmer_view
    assert all(row["status"] in {"open", "matched"} for row in farmer_view)
    assert any(row["reference"] == "DMD-DEMOB100" for row in farmer_view)

    staff_view = client.get(f"{API}/demand", headers=auth("admin")).json()["items"]
    references = {row["reference"] for row in staff_view}
    assert {"DMD-DEMOA100", "DMD-DEMOB100"} <= references

    filtered = client.get(f"{API}/demand?status=open&state=Kwara", headers=auth("admin")).json()["items"]
    assert all(row["status"] == "open" and row["state"] == "Kwara" for row in filtered)

    invalid = client.get(f"{API}/demand?status=banana", headers=auth("admin"))
    assert invalid.status_code == 422

    mine = client.get(f"{API}/demand/mine", headers=auth("buyer_b")).json()["items"]
    assert {row["buyer_id"] for row in mine} == {accounts["buyer_b"].id}


def test_demand_update_close_and_ownership(client, auth):
    demand = client.post(f"{API}/demand", headers=auth("buyer_a"), json={
        "crop_id": _tomato_id(client, auth), "quantity": 10, "unit": "crate", "state": "Kwara",
    }).json()

    updated = client.patch(f"{API}/demand/{demand['id']}", headers=auth("buyer_a"),
                           json={"notes": "Bring to Mandate market", "quantity": 12})
    assert updated.status_code == 200, updated.text
    assert updated.json()["notes"] == "Bring to Mandate market"
    assert updated.json()["quantity_kg"] == 240.0

    denied = client.patch(f"{API}/demand/{demand['id']}", headers=auth("buyer_b"), json={"notes": "hijack"})
    assert denied.status_code == 403

    detail = client.get(f"{API}/demand/{demand['id']}", headers=auth("buyer_a"))
    assert detail.status_code == 200

    closed = client.post(f"{API}/demand/{demand['id']}/close", headers=auth("buyer_a"),
                         json={"status": "cancelled", "reason": "Sourced elsewhere"})
    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] == "cancelled"

    edit_closed = client.patch(f"{API}/demand/{demand['id']}", headers=auth("buyer_a"),
                               json={"notes": "too late"})
    assert edit_closed.status_code == 409

    forbidden = client.post(f"{API}/demand/{demand['id']}/close", headers=auth("farmer_amina"),
                            json={"status": "cancelled"})
    assert forbidden.status_code == 403


def test_recurring_demand_template(client, auth):
    demand = client.post(f"{API}/demand", headers=auth("buyer_a"), json={
        "crop_id": _tomato_id(client, auth), "quantity": 4, "unit": "crate",
        "required_by": (date.today() + timedelta(days=2)).isoformat(),
    }).json()

    recurrence = client.post(f"{API}/demand/{demand['id']}/recurring", headers=auth("buyer_a"),
                             json={"recurrence_rule": "every 2 weeks"})
    assert recurrence.status_code == 200, recurrence.text
    body = recurrence.json()
    assert body["is_recurring"] is True
    assert body["parsed"]["frequency"] == "week"
    assert body["parsed"]["interval"] == 2
    next_occurrence = date.fromisoformat(body["next_occurrence"])
    following = date.fromisoformat(body["following_occurrence"])
    assert next_occurrence > date.today()
    assert following > next_occurrence

    detail = client.get(f"{API}/demand/{demand['id']}", headers=auth("buyer_a")).json()
    assert detail["is_recurring"] is True
    assert detail["recurrence_rule"] == "every 2 weeks"
    assert detail["next_occurrence"] == body["next_occurrence"]

    bad_rule = client.post(f"{API}/demand/{demand['id']}/recurring", headers=auth("buyer_a"),
                           json={"recurrence_rule": "whenever"})
    assert bad_rule.status_code == 422


def test_demand_summary_aggregation(client, auth):
    summary = client.get(f"{API}/demand/meta/summary", headers=auth("buyer_a"))
    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert body["rows"]
    tomato = next(row for row in body["rows"] if row["crop_name"] == "tomato")
    assert tomato["demand_count"] >= 2
    assert tomato["quantity_kg"] > 0
    assert tomato["buyers"] >= 2
    assert body["totals"]["demand_count"] >= 2
    assert body["totals"]["quantity_kg"] == tomato["quantity_kg"]

    filtered = client.get(f"{API}/demand/meta/summary?state=Kwara", headers=auth("admin")).json()
    assert all(row["state"] == "Kwara" for row in filtered["rows"])


def test_demand_quotes_visibility(client, auth, db, accounts):
    demand_id = _demand_id(client, auth, "DMD-DEMOA100")

    quote = Quote(
        reference="QTE-DEMO0001", demand_id=demand_id, listing_id=None,
        buyer_id=accounts["buyer_a"].id, farmer_id=accounts["farmer_amina"].id,
        title=None if False else None,
    ) if False else Quote(
        reference="QTE-DEMO0001", demand_id=demand_id,
        buyer_id=accounts["buyer_a"].id, farmer_id=accounts["farmer_amina"].id,
        quantity=10, unit="crate", quantity_kg=200, unit_price=18500, total_amount=185000,
        currency="NGN", status="sent",
    )
    db.add(quote)
    db.commit()

    as_buyer = client.get(f"{API}/demand/{demand_id}/quotes", headers=auth("buyer_a"))
    assert as_buyer.status_code == 200, as_buyer.text
    assert [row["reference"] for row in as_buyer.json()["items"]] == ["QTE-DEMO0001"]

    as_farmer = client.get(f"{API}/demand/{demand_id}/quotes", headers=auth("farmer_amina"))
    assert as_farmer.status_code == 200
    assert len(as_farmer.json()["items"]) == 1

    as_other_buyer = client.get(f"{API}/demand/{demand_id}/quotes", headers=auth("buyer_b"))
    assert as_other_buyer.status_code == 403


def test_demand_matches_and_expiry_helper(client, auth, db):
    demand_id = _demand_id(client, auth, "DMD-DEMOA100")

    matches = client.get(f"{API}/demand/{demand_id}/matches", headers=auth("buyer_a"))
    assert matches.status_code == 200, matches.text
    rows = _items(matches.json())
    assert rows
    top = rows[0]
    assert top["score"] > 0
    assert "components" in top and "weights" in top
    assert top["explanation"]
    assert isinstance(top["blockers"], list)
    assert top["listing_id"]

    other_buyer = client.get(f"{API}/demand/{demand_id}/matches", headers=auth("buyer_b"))
    assert other_buyer.status_code == 403

    from app.api.v1.routers.demand import expire_demands

    demand = db.get(DemandRequest, demand_id)
    demand.required_by = date.today() - timedelta(days=1)
    demand.expires_at = utcnow() - timedelta(days=1)
    db.commit()
    result = expire_demands(db)
    db.commit()
    assert result["expired"] >= 1
    db.expire_all()
    assert db.get(DemandRequest, demand_id).status == "expired"


# --------------------------------------------------------------------------- #
# matching API
# --------------------------------------------------------------------------- #
def _run_for_demand(client, auth, account: str, demand_id: str, limit: int = 5):
    return client.post(f"{API}/matches/run", headers=auth(account),
                       json={"demand_id": demand_id, "limit": limit, "persist": True})


def test_run_matching_persists_and_is_idempotent(client, auth, db):
    demand_id = _demand_id(client, auth, "DMD-DEMOA100")

    first = _run_for_demand(client, auth, "buyer_a", demand_id)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["anchor"]["type"] == "demand"
    assert body["candidates_scored"] >= 1
    assert body["persisted"] is True
    match = body["matches"][0]
    assert match["id"]
    assert match["score"] > 0
    assert match["breakdown"]["components"]
    assert abs(sum(match["breakdown"]["weights"].values()) - 1.0) < 1e-6
    assert match["explanation"]

    second = _run_for_demand(client, auth, "buyer_a", demand_id)
    assert second.status_code == 200
    assert [m["id"] for m in second.json()["matches"]] == [m["id"] for m in body["matches"]]

    stored = db.execute(select(Match).where(Match.id == match["id"])).scalar_one()
    assert stored.score == match["score"]

    detail = client.get(f"{API}/matches/{match['id']}", headers=auth("buyer_a"))
    assert detail.status_code == 200
    assert detail.json()["status"] == "proposed"

    mine_buyer = client.get(f"{API}/matches", headers=auth("buyer_a")).json()["items"]
    assert any(row["id"] == match["id"] for row in mine_buyer)

    mine_farmer = client.get(f"{API}/matches", headers=auth("farmer_amina")).json()["items"]
    assert any(row["id"] == match["id"] for row in mine_farmer)

    outsider = client.get(f"{API}/matches/{match['id']}", headers=auth("farmer_tunde"))
    assert outsider.status_code == 403


def test_run_matching_permissions_and_listing_anchor(client, auth, db):
    demand_id = _demand_id(client, auth, "DMD-DEMOA100")

    farmer_denied = _run_for_demand(client, auth, "farmer_amina", demand_id)
    assert farmer_denied.status_code == 403
    assert farmer_denied.json()["error"]["code"] in {"missing_permission", "not_demand_owner"}

    listing_id = _listing_id(client, auth)
    staff_run = client.post(f"{API}/matches/run", headers=auth("admin"),
                            json={"listing_id": listing_id, "limit": 5})
    assert staff_run.status_code == 200, staff_run.text
    assert staff_run.json()["anchor"]["type"] == "listing"
    assert staff_run.json()["matches"]

    both = client.post(f"{API}/matches/run", headers=auth("admin"),
                       json={"listing_id": listing_id, "demand_id": demand_id})
    assert both.status_code == 422  # exactly one anchor is required

    missing = client.post(f"{API}/matches/run", headers=auth("admin"), json={"listing_id": "does-not-exist"})
    assert missing.status_code == 404


def test_accept_match_notifies_counterparty(client, auth, db, accounts):
    demand_id = _demand_id(client, auth, "DMD-DEMOA100")
    from sqlalchemy import func

    prior = int(db.execute(
        select(func.count()).select_from(Match).where(Match.demand_id == demand_id)
    ).scalar() or 0)
    assert prior == 0

    body = _run_for_demand(client, auth, "buyer_a", demand_id).json()
    match_id = body["matches"][0]["id"]

    accepted = client.post(f"{API}/matches/{match_id}/accept", headers=auth("buyer_a"),
                           json={"note": "Please confirm delivery window"})
    assert accepted.status_code == 200, accepted.text
    decision = accepted.json()
    assert decision["status"] == "accepted"
    assert decision["previous_status"] == "proposed"
    assert decision["notification_ids"]

    notes = db.execute(
        select(Notification).where(Notification.user_id == accounts["farmer_amina"].id,
                                   Notification.category == "matches")
    ).scalars().all()
    assert notes

    again = client.post(f"{API}/matches/{match_id}/accept", headers=auth("buyer_a"), json={})
    assert again.status_code == 409

    detail = client.get(f"{API}/matches/{match_id}", headers=auth("farmer_amina")).json()
    assert detail["status"] == "accepted"


def test_reject_match_and_party_checks(client, auth, db, accounts):
    demand_id = _demand_id(client, auth, "DMD-DEMOA100")
    body = _run_for_demand(client, auth, "buyer_a", demand_id).json()
    match_id = body["matches"][0]["id"]

    outsider = client.post(f"{API}/matches/{match_id}/reject", headers=auth("farmer_tunde"), json={})
    assert outsider.status_code == 403

    rejected = client.post(f"{API}/matches/{match_id}/reject", headers=auth("farmer_amina"),
                           json={"note": "Stock already committed"})
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"

    buyer_notes = db.execute(
        select(Notification).where(Notification.user_id == accounts["buyer_a"].id,
                                   Notification.category == "matches")
    ).scalars().all()
    assert buyer_notes

    audit_rows = client.get(f"{API}/matches?status=rejected", headers=auth("buyer_a")).json()["items"]
    assert any(row["id"] == match_id for row in audit_rows)


def test_matching_weights_endpoint(client, auth):
    weights = client.get(f"{API}/matches/weights", headers=auth("farmer_amina"))
    assert weights.status_code == 200
    body = weights.json()
    assert set(body["weights"]) == {"crop", "quantity", "distance", "price", "quality", "timing", "reliability"}
    assert abs(body["sum"] - 1.0) < 1e-6
    assert set(body["descriptions"]) == set(body["weights"])
    assert body["max_distance_km"] > 0


def test_listing_match_preview(client, auth):
    listing_id = _listing_id(client, auth)
    preview = client.get(f"{API}/listings/{listing_id}/matches", headers=auth("farmer_amina"))
    assert preview.status_code == 200, preview.text
    rows = _items(preview.json())
    assert rows
    assert rows[0]["demand_id"]
    assert rows[0]["score"] > 0

    denied = client.get(f"{API}/listings/{listing_id}/matches", headers=auth("farmer_tunde"))
    assert denied.status_code == 403
