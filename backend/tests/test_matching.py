"""Matching domain tests: explainable weights, run/rank/persist from both anchors, limits,
ownership scoping, decisions (accept/reject), notifications and duplicate-run idempotency."""
from __future__ import annotations

from sqlalchemy import func, select

from app.models import AuditLog, DemandRequest, Match, Notification, Order
from app.services.matching import WEIGHTS

API = "/api/v1"


def _fresh(db):
    db.rollback()


def _demand(db, reference: str) -> DemandRequest:
    db.rollback()
    return db.execute(select(DemandRequest).where(DemandRequest.reference == reference)).scalar_one()


def _run(client, auth, account="buyer_a", **body):
    return client.post(f"{API}/matches/run", headers=auth(account), json=body)


def test_weights_endpoint_explains_shared_contract(client, auth):
    response = client.get(f"{API}/matches/weights", headers=auth("buyer_a"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["weights"] == WEIGHTS
    assert abs(body["sum"] - 1.0) < 1e-6
    assert set(body["descriptions"]) == set(WEIGHTS)
    assert body["source"].startswith("app.services.matching.WEIGHTS")
    assert body["min_score"] > 0
    assert body["max_distance_km"] == 500.0


def test_run_from_listing_ranks_and_persists_seeded_records(client, auth, accounts, db):
    response = _run(client, auth, listing_id="LST-DEMO200", limit=10)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["anchor"] == {"type": "listing", "id": body["anchor"]["id"], "reference": "LST-DEMO200"}
    assert body["persisted"] is True
    assert body["candidates_scored"] == 2
    assert body["weights"] == WEIGHTS

    matches = body["matches"]
    assert len(matches) == 2
    references = [m["demand_reference"] for m in matches]
    assert references == ["DMD-DEMOA100", "DMD-DEMOB100"]  # nearer demand ranks first
    first, second = matches
    assert first["score"] > second["score"]  # explainable difference between the two buyers
    for item in matches:
        assert item["id"] is not None
        assert item["listing_reference"] == "LST-DEMO200"
        assert item["status"] == "proposed"
        assert item["feasible"] is True
        assert set(item["components"]) == set(WEIGHTS)
        assert item["breakdown"]["weights"] == WEIGHTS
        assert item["breakdown"]["feasible"] is True
        assert "Compatibility" in item["explanation"]
        assert "Weighted contributions" in item["explanation"]
        assert item["distance_km"] is not None
        assert item["farmer_id"] == accounts["farmer_amina"].id
    # The distance component (the only differing one here) is what separates the scores.
    assert first["components"]["distance"] > second["components"]["distance"]
    assert first["distance_km"] < second["distance_km"]

    _fresh(db)
    rows = db.execute(select(Match)).scalars().all()
    assert len(rows) == 2
    assert all(row.breakdown.get("components") for row in rows)
    assert all(row.explanation for row in rows)


def test_run_limit_and_min_score_are_honoured(client, auth):
    limited = _run(client, auth, listing_id="LST-DEMO200", limit=1)
    assert limited.status_code == 200, limited.text
    assert len(limited.json()["matches"]) == 1
    assert limited.json()["matches"][0]["demand_reference"] == "DMD-DEMOA100"

    # The top score is just under 99; a threshold above the second match keeps only the best.
    top_score = limited.json()["matches"][0]["score"]
    filtered = _run(client, auth, listing_id="LST-DEMO200", limit=10, min_score=top_score - 0.1)
    assert filtered.status_code == 200, filtered.text
    assert [m["demand_reference"] for m in filtered.json()["matches"]] == ["DMD-DEMOA100"]


def test_run_from_demand_scores_listings(client, auth, db):
    response = _run(client, auth, demand_id="DMD-DEMOA100", limit=5)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["anchor"]["type"] == "demand"
    assert body["anchor"]["reference"] == "DMD-DEMOA100"
    assert body["candidates_scored"] == 1
    assert len(body["matches"]) == 1
    item = body["matches"][0]
    assert item["listing_reference"] == "LST-DEMO200"
    assert item["demand_reference"] == "DMD-DEMOA100"
    assert item["score"] > 90
    assert item["components"]["crop"] == 1.0
    assert item["components"]["quantity"] == 1.0
    assert item["explanation"]

    _fresh(db)
    assert db.execute(select(func.count()).select_from(Match)).scalar() == 1


def test_run_validation_and_permissions(client, auth):
    both = _run(client, auth, listing_id="LST-DEMO200", demand_id="DMD-DEMOA100")
    assert both.status_code == 422, both.text
    neither = _run(client, auth)
    assert neither.status_code == 422
    zero_limit = _run(client, auth, listing_id="LST-DEMO200", limit=0)
    assert zero_limit.status_code == 422

    unknown = _run(client, auth, listing_id="LST-NOPE")
    assert unknown.status_code == 404, unknown.text
    assert unknown.json()["error"]["code"] == "listing_not_found"
    unknown_demand = _run(client, auth, demand_id="DMD-NOPE")
    assert unknown_demand.status_code == 404
    assert unknown_demand.json()["error"]["code"] == "demand_not_found"

    # sellers and buyers hold match:run (they match their own listing/demand);
    # transporters and storage providers do not.
    for account in ("farmer_amina", "buyer_b"):
        allowed = _run(client, auth, account=account, listing_id="LST-DEMO200")
        assert allowed.status_code == 200, (account, allowed.text)
    denied = _run(client, auth, account="transporter", listing_id="LST-DEMO200")
    assert denied.status_code == 403, denied.text
    assert denied.json()["error"]["code"] == "missing_permission"


def test_duplicate_run_is_idempotent_and_keeps_decisions(client, auth, db):
    first = _run(client, auth, listing_id="LST-DEMO200", limit=10)
    assert first.status_code == 200
    ids = {m["demand_reference"]: m["id"] for m in first.json()["matches"]}
    assert len(ids) == 2

    second = _run(client, auth, listing_id="LST-DEMO200", limit=10)
    assert second.status_code == 200, second.text
    assert {m["demand_reference"]: m["id"] for m in second.json()["matches"]} == ids

    _fresh(db)
    assert db.execute(select(func.count()).select_from(Match)).scalar() == 2

    accepted = client.post(f"{API}/matches/{ids['DMD-DEMOA100']}/accept", headers=auth("buyer_a"), json={})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "accepted"

    third = _run(client, auth, listing_id="LST-DEMO200", limit=10)
    assert third.status_code == 200, third.text
    after = {m["demand_reference"]: m for m in third.json()["matches"]}
    assert after["DMD-DEMOA100"]["status"] == "accepted"  # decision not reset by re-run
    assert after["DMD-DEMOB100"]["status"] == "proposed"

    _fresh(db)
    assert db.execute(select(func.count()).select_from(Match)).scalar() == 2


def test_list_and_get_matches_are_party_scoped(client, auth, accounts, db):
    run = _run(client, auth, listing_id="LST-DEMO200", limit=10).json()
    match_a = next(m for m in run["matches"] if m["demand_reference"] == "DMD-DEMOA100")
    match_b = next(m for m in run["matches"] if m["demand_reference"] == "DMD-DEMOB100")

    mine_a = client.get(f"{API}/matches", headers=auth("buyer_a"))
    assert mine_a.status_code == 200, mine_a.text
    assert mine_a.json()["meta"]["total"] == 1
    assert mine_a.json()["items"][0]["id"] == match_a["id"]
    assert mine_a.json()["filters"]["scope"] == "mine"

    mine_b = client.get(f"{API}/matches", headers=auth("buyer_b"))
    assert mine_b.json()["meta"]["total"] == 1
    assert mine_b.json()["items"][0]["id"] == match_b["id"]

    farmer = client.get(f"{API}/matches", headers=auth("farmer_amina"))
    assert farmer.json()["meta"]["total"] == 2

    staff = client.get(f"{API}/matches", headers=auth("admin"))
    assert staff.json()["meta"]["total"] == 2
    assert staff.json()["filters"]["scope"] == "all"

    proposed = client.get(f"{API}/matches?status=proposed", headers=auth("admin"))
    assert proposed.json()["meta"]["total"] == 2
    invalid = client.get(f"{API}/matches?status=banana", headers=auth("admin"))
    assert invalid.status_code == 422, invalid.text
    assert invalid.json()["error"]["code"] == "invalid_status"

    by_listing = client.get(f"{API}/matches?listing_id={match_a['listing_id']}", headers=auth("admin"))
    assert by_listing.json()["meta"]["total"] == 2
    by_demand = client.get(f"{API}/matches?demand_id={match_b['demand_id']}", headers=auth("admin"))
    assert by_demand.json()["meta"]["total"] == 1

    detail = client.get(f"{API}/matches/{match_a['id']}", headers=auth("buyer_a"))
    assert detail.status_code == 200, detail.text
    assert detail.json()["explanation"]
    assert detail.json()["status"] == "proposed"

    foreign = client.get(f"{API}/matches/{match_a['id']}", headers=auth("buyer_b"))
    assert foreign.status_code == 403, foreign.text
    assert foreign.json()["error"]["code"] == "not_match_party"

    staff_view = client.get(f"{API}/matches/{match_a['id']}", headers=auth("admin"))
    assert staff_view.status_code == 200
    missing = client.get(f"{API}/matches/00000000-0000-0000-0000-000000000000", headers=auth("admin"))
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "match_not_found"


def test_accept_records_decision_audit_and_farmer_notification(client, auth, accounts, db):
    run = _run(client, auth, listing_id="LST-DEMO200", limit=10).json()
    match_a = next(m for m in run["matches"] if m["demand_reference"] == "DMD-DEMOA100")

    response = client.post(f"{API}/matches/{match_a['id']}/accept", headers=auth("buyer_a"),
                           json={"note": "Confirmed for Friday pickup"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "accepted"
    assert body["previous_status"] == "proposed"
    assert body["notified_user_id"] == accounts["farmer_amina"].id
    assert body["notification_ids"]
    assert body["note"] == "Confirmed for Friday pickup"

    demand = client.get(f"{API}/demand/DMD-DEMOA100", headers=auth("buyer_a"))
    assert demand.json()["status"] == "matched"

    again = client.post(f"{API}/matches/{match_a['id']}/accept", headers=auth("buyer_a"), json={})
    assert again.status_code == 409, again.text
    assert again.json()["error"]["code"] == "invalid_status_transition"

    _fresh(db)
    audit_row = db.execute(
        select(AuditLog).where(AuditLog.action == "match.accepted", AuditLog.entity_id == match_a["id"])
    ).scalar_one_or_none()
    assert audit_row is not None
    assert audit_row.actor_id == accounts["buyer_a"].id
    assert audit_row.after["status"] == "accepted"

    notification = db.execute(
        select(Notification).where(
            Notification.user_id == accounts["farmer_amina"].id,
            Notification.template == "match.accepted",
        )
    ).scalar_one_or_none()
    assert notification is not None
    assert notification.payload["match_id"] == match_a["id"]

    # Accepting a match must not create orders: the orders module owns that.
    assert db.execute(select(func.count()).select_from(Order)).scalar() == 0


def test_reject_requires_party_and_valid_status(client, auth, accounts, db):
    run = _run(client, auth, listing_id="LST-DEMO200", limit=10).json()
    match_a = next(m for m in run["matches"] if m["demand_reference"] == "DMD-DEMOA100")
    match_b = next(m for m in run["matches"] if m["demand_reference"] == "DMD-DEMOB100")

    non_party = client.post(f"{API}/matches/{match_a['id']}/accept", headers=auth("buyer_b"), json={})
    assert non_party.status_code == 403, non_party.text
    assert non_party.json()["error"]["code"] == "not_match_party"

    farmer_outsider = client.post(f"{API}/matches/{match_a['id']}/reject", headers=auth("farmer_tunde"), json={})
    assert farmer_outsider.status_code == 403

    rejected = client.post(f"{API}/matches/{match_b['id']}/reject", headers=auth("buyer_b"), json={})
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["previous_status"] == "proposed"

    late_accept = client.post(f"{API}/matches/{match_b['id']}/accept", headers=auth("buyer_b"), json={})
    assert late_accept.status_code == 409

    _fresh(db)
    match = db.get(Match, match_b["id"], populate_existing=True)
    assert match.status == "rejected"
    assert db.get(DemandRequest, match.demand_id, populate_existing=True).status == "open"


def test_run_notifies_buyers_once_per_new_match(client, auth, accounts, db):
    _run(client, auth, listing_id="LST-DEMO200", limit=10)
    _fresh(db)
    buyer_notifications = db.execute(
        select(Notification).where(Notification.template == "match.proposed")
    ).scalars().all()
    assert len(buyer_notifications) == 2
    assert {n.user_id for n in buyer_notifications} == {accounts["buyer_a"].id, accounts["buyer_b"].id}
    assert all(n.category == "matches" for n in buyer_notifications)

    _run(client, auth, listing_id="LST-DEMO200", limit=10)
    _fresh(db)
    repeat = db.execute(
        select(func.count()).select_from(Notification).where(Notification.template == "match.proposed")
    ).scalar()
    assert repeat == 2  # dedupe_key prevents duplicate notifications on re-runs
