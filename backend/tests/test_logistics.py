"""Logistics: transporters, vehicles, availability, costing, assignment, consolidation."""
from __future__ import annotations

import math
from datetime import date, timedelta

from app.models import AuditLog, Delivery, Notification, Order, Transporter, Vehicle, VehicleAvailability, utcnow
from app.services.geo import STATE_CENTROIDS
from app.services.ids import business_reference
from sqlalchemy import select

API = "/api/v1"


def _haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Independent implementation so the estimate maths is checked, not mirrored."""
    r = 6371.0088
    phi1, phi2 = math.radians(a[0]), math.radians(b[0])
    dphi = phi2 - phi1
    dlambda = math.radians(b[1] - a[1])
    h = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def _make_order(db, *, buyer, farmer, status="paid", quantity_kg=1000.0, unit_price=500.0,
                lat=8.4966, lon=4.5421):
    order = Order(
        order_number=business_reference("order"),
        buyer_id=buyer.id,
        farmer_id=farmer.id,
        crop_name="tomato",
        quantity=quantity_kg,
        unit="kg",
        quantity_kg=quantity_kg,
        unit_price=unit_price,
        subtotal=quantity_kg * unit_price,
        total_amount=quantity_kg * unit_price,
        status=status,
        delivery_address="Mandate Market, Ilorin",
        delivery_latitude=lat,
        delivery_longitude=lon,
        required_by=date.today(),
    )
    db.add(order)
    db.commit()
    db.refresh(order)
    return order


def _seeded_vehicle(db) -> Vehicle:
    return db.execute(select(Vehicle).where(Vehicle.plate_number == "KWG-482-XA")).scalar_one()


# --------------------------------------------------------------------------- #
# Transporter / vehicle / availability registry
# --------------------------------------------------------------------------- #
def test_transporter_profile_create_read_update(client, db, auth, accounts):
    created = client.post(f"{API}/logistics/transporters", headers=auth("admin"),
                          json={"company_name": "Zainab Freight", "state": "Kwara",
                                "lga": "Ilorin West", "bank_name": "GTBank", "account_number": "0123456789"})
    assert created.status_code == 201, created.text
    assert created.json()["user_id"] == accounts["admin"].id
    assert created.json()["verification_status"] == "verified"

    me = client.get(f"{API}/logistics/transporters/me", headers=auth("admin"))
    assert me.status_code == 200, me.text
    assert me.json()["company_name"] == "Zainab Freight"
    assert me.json()["vehicles"] == []

    updated = client.patch(f"{API}/logistics/transporters/me", headers=auth("admin"),
                           json={"company_name": "Zainab Freight Ltd", "lga": "Asa"})
    assert updated.status_code == 200, updated.text
    assert updated.json()["company_name"] == "Zainab Freight Ltd"
    assert updated.json()["lga"] == "Asa"

    stored = db.execute(select(Transporter).where(Transporter.user_id == accounts["admin"].id)).scalar_one()
    assert stored.company_name == "Zainab Freight Ltd"

    duplicate = client.post(f"{API}/logistics/transporters", headers=auth("admin"),
                            json={"company_name": "Second Fleet"})
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "transporter_exists"


def test_vehicle_crud_and_plate_uniqueness(client, db, auth):
    first = client.post(f"{API}/logistics/vehicles", headers=auth("transporter"),
                        json={"plate_number": "KWG-999-ZZ", "vehicle_type": "van", "capacity_kg": 2500,
                              "capacity_crates": 120, "refrigerated": False})
    assert first.status_code == 201, first.text
    assert first.json()["plate_number"] == "KWG-999-ZZ"

    duplicate = client.post(f"{API}/logistics/vehicles", headers=auth("transporter"),
                            json={"plate_number": "kwg-999-zz", "capacity_kg": 1200})
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "plate_exists"

    patched = client.patch(f"{API}/logistics/vehicles/{first.json()['id']}", headers=auth("transporter"),
                           json={"capacity_kg": 3200, "is_active": False})
    assert patched.status_code == 200, patched.text
    assert patched.json()["capacity_kg"] == 3200.0
    assert patched.json()["is_active"] is False

    listed = client.get(f"{API}/logistics/vehicles", headers=auth("transporter"))
    assert listed.status_code == 200
    plates = [row["plate_number"] for row in listed.json()["items"]]
    assert "KWG-999-ZZ" not in plates  # inactive filtered by default
    assert "KWG-482-XA" in plates


def test_availability_window_is_required_for_available_vehicles(client, db, auth):
    """A vehicle without a covering confirmed window is never returned as available."""
    vehicle = client.post(f"{API}/logistics/vehicles", headers=auth("transporter"),
                          json={"plate_number": "KWG-111-AA", "capacity_kg": 3000})
    assert vehicle.status_code == 201, vehicle.text
    vehicle_id = vehicle.json()["id"]

    in_two_days = (utcnow() + timedelta(days=2)).isoformat()
    before_window = client.get(f"{API}/logistics/vehicles/available", headers=auth("buyer_a"),
                               params={"required_on": in_two_days, "origin_state": "Kwara"})
    assert before_window.status_code == 200, before_window.text
    assert vehicle_id not in [row["vehicle"]["id"] for row in before_window.json()["items"]]

    window = client.post(f"{API}/logistics/availability", headers=auth("transporter"),
                         json={"vehicle_id": vehicle_id,
                               "available_from": (utcnow() + timedelta(days=1)).isoformat(),
                               "available_to": (utcnow() + timedelta(days=3)).isoformat(),
                               "origin_state": "Kwara", "destination_states": ["Kwara", "Oyo"],
                               "status": "available"})
    assert window.status_code == 201, window.text
    assert window.json()["confirmed"] is True

    after_window = client.get(f"{API}/logistics/vehicles/available", headers=auth("buyer_a"),
                              params={"required_on": in_two_days, "origin_state": "Kwara"})
    ids = [row["vehicle"]["id"] for row in after_window.json()["items"]]
    assert vehicle_id in ids
    row = next(r for r in after_window.json()["items"] if r["vehicle"]["id"] == vehicle_id)
    assert row["confirmed_availability"] is True
    assert row["availability"]["id"] == window.json()["id"]


def test_available_vehicles_filters_window_state_capacity_and_refrigeration(client, db, auth):
    in_two_days = (utcnow() + timedelta(days=2)).isoformat()

    covered = client.get(f"{API}/logistics/vehicles/available", headers=auth("buyer_a"),
                         params={"required_on": in_two_days, "origin_state": "Kwara", "weight_kg": 1000})
    assert covered.status_code == 200, covered.text
    assert [row["vehicle"]["plate_number"] for row in covered.json()["items"]] == ["KWG-482-XA"]

    # Window does not cover a date before the seeded availability.
    past = client.get(f"{API}/logistics/vehicles/available", headers=auth("buyer_a"),
                      params={"required_on": (utcnow() - timedelta(days=5)).isoformat()})
    assert past.json()["items"] == []

    # Wrong origin state.
    lagos = client.get(f"{API}/logistics/vehicles/available", headers=auth("buyer_a"),
                       params={"required_on": in_two_days, "origin_state": "Lagos"})
    assert lagos.json()["items"] == []

    # Capacity too small for the required weight.
    heavy = client.get(f"{API}/logistics/vehicles/available", headers=auth("buyer_a"),
                       params={"required_on": in_two_days, "weight_kg": 9000})
    assert heavy.json()["items"] == []

    # Refrigerated-only search keeps the cold-chain truck.
    cold = client.get(f"{API}/logistics/vehicles/available", headers=auth("buyer_a"),
                      params={"required_on": in_two_days, "refrigerated": True})
    assert [row["vehicle"]["plate_number"] for row in cold.json()["items"]] == ["KWG-482-XA"]

    # Destination outside the declared destination states is filtered out.
    outside = client.get(f"{API}/logistics/vehicles/available", headers=auth("buyer_a"),
                         params={"required_on": in_two_days, "destination_state": "Kano"})
    assert outside.json()["items"] == []


# --------------------------------------------------------------------------- #
# Cost estimation
# --------------------------------------------------------------------------- #
def test_estimate_maths_and_provenance(client, db, auth):
    response = client.post(f"{API}/logistics/estimate", headers=auth("buyer_a"),
                           json={"pickup_state": "Kwara", "dropoff_state": "Oyo",
                                 "weight_kg": 1000, "refrigerated": False})
    assert response.status_code == 200, response.text
    body = response.json()

    expected_distance = round(_haversine_km(STATE_CENTROIDS["Kwara"], STATE_CENTROIDS["Oyo"]) * 1.28, 2)
    assert body["distance_km"] == expected_distance
    assert body["weight_tonnes"] == 1.0

    expected_distance_cost = round(expected_distance * 1.0 * 42.0, 2)
    expected_loading = round((45 / 60) * 2500.0, 2)
    breakdown = {line["item"]: line for line in body["breakdown"]}
    assert breakdown["base_fee"]["amount"] == 7500.0
    assert breakdown["distance"]["amount"] == expected_distance_cost
    assert breakdown["distance"]["unit_rate"] == 42.0
    assert breakdown["refrigeration"]["amount"] == 0.0
    assert breakdown["loading"]["amount"] == expected_loading
    assert body["total_cost_ngn"] == round(7500.0 + expected_distance_cost + expected_loading, 2)

    assert body["availability_claim"] is False
    assert body["is_estimate"] is True
    assert body["provenance"]["provider"] == "internal"
    assert body["provenance"]["pickup_source"] == "state_centroid:Kwara"
    assert body["rules"]["values"]["cost_per_km_per_tonne_ngn"] == 42.0
    assert body["rules"]["values"]["base_fee_ngn"] == 7500.0
    assert body["currency"] == "NGN"


def test_estimate_refrigeration_surcharge(client, db, auth):
    plain = client.post(f"{API}/logistics/estimate", headers=auth("farmer_amina"),
                        json={"pickup_state": "Kwara", "dropoff_state": "Lagos", "weight_kg": 2000})
    cold = client.post(f"{API}/logistics/estimate", headers=auth("farmer_amina"),
                       json={"pickup_state": "Kwara", "dropoff_state": "Lagos", "weight_kg": 2000,
                             "refrigerated": True})
    assert plain.status_code == cold.status_code == 200
    assert plain.json()["total_cost_ngn"] < cold.json()["total_cost_ngn"]
    plain_lines = {line["item"]: line for line in plain.json()["breakdown"]}
    cold_lines = {line["item"]: line for line in cold.json()["breakdown"]}
    expected_surcharge = round((cold_lines["base_fee"]["amount"] + cold_lines["distance"]["amount"]) * 0.15, 2)
    assert cold_lines["refrigeration"]["amount"] == expected_surcharge
    assert plain.json()["distance_km"] == cold.json()["distance_km"]


def test_estimate_unresolved_locations_is_422(client, db, auth):
    response = client.post(f"{API}/logistics/estimate", headers=auth("buyer_a"),
                           json={"pickup_state": "Atlantis", "dropoff_state": "Oyo", "weight_kg": 100})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "distance_unresolved"


# --------------------------------------------------------------------------- #
# Assignment
# --------------------------------------------------------------------------- #
def test_assign_is_staff_or_cooperative_only(client, db, auth, accounts):
    order = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"])
    vehicle = _seeded_vehicle(db)

    buyer_attempt = client.post(f"{API}/logistics/assign", headers=auth("buyer_a"),
                                json={"order_id": order.id, "vehicle_id": vehicle.id})
    assert buyer_attempt.status_code == 403
    assert buyer_attempt.json()["error"]["code"] == "dispatcher_only"

    transporter_attempt = client.post(f"{API}/logistics/assign", headers=auth("transporter"),
                                      json={"order_id": order.id, "vehicle_id": vehicle.id})
    assert transporter_attempt.status_code == 403

    cooperative = client.post(f"{API}/logistics/assign", headers=auth("cooperative"),
                              json={"order_id": order.id, "vehicle_id": vehicle.id})
    assert cooperative.status_code == 200, cooperative.text
    assert cooperative.json()["delivery"]["status"] == "assigned"


def test_assign_rejects_capacity_shortfall(client, db, auth, accounts):
    order = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"], quantity_kg=9000)
    vehicle = _seeded_vehicle(db)
    response = client.post(f"{API}/logistics/assign", headers=auth("admin"),
                           json={"order_id": order.id, "vehicle_id": vehicle.id})
    assert response.status_code == 409
    body = response.json()
    assert body["error"]["code"] == "insufficient_capacity"
    assert body["error"]["details"]["vehicle_capacity_kg"] == 8000.0
    assert db.execute(select(Delivery).where(Delivery.order_id == order.id)).scalars().all() == []


def test_assign_creates_tracked_delivery_notifies_and_audits(client, db, auth, accounts):
    order = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"], quantity_kg=1500)
    vehicle = _seeded_vehicle(db)

    response = client.post(f"{API}/logistics/assign", headers=auth("admin"),
                           json={"order_id": order.id, "vehicle_id": vehicle.id,
                                 "pickup_address": "Aminas farm, Afon", "eta_hours": 6})
    assert response.status_code == 200, response.text
    body = response.json()
    delivery = body["delivery"]
    assert delivery["status"] == "assigned"
    assert delivery["tracking_code"].startswith("TRK-")
    assert delivery["distance_km"] is not None and delivery["cost"] > 7500
    assert delivery["cost_breakdown"]["availability_claim"] is False
    assert body["estimate"]["provenance"]["provider"] == "internal"

    db.expire_all()
    stored = db.get(Delivery, delivery["id"])
    assert stored is not None
    assert stored.tracking[0]["status"] == "assigned"
    assert stored.cost_breakdown["tracking_code"] == delivery["tracking_code"]

    refreshed_order = db.get(Order, order.id)
    assert refreshed_order.status == "awaiting_pickup"
    assert refreshed_order.logistics_fee > 0

    audit_rows = db.execute(select(AuditLog).where(AuditLog.action == "delivery.assigned")).scalars().all()
    assert any(row.entity_id == delivery["id"] and row.actor_id == accounts["admin"].id for row in audit_rows)

    recipients = set(db.execute(select(Notification.user_id).where(
        Notification.template.in_(["delivery.assigned", "delivery.assigned.transporter"]))
    ).scalars().all())
    assert accounts["buyer_a"].id in recipients
    assert accounts["farmer_amina"].id in recipients
    assert accounts["transporter"].id in recipients


# --------------------------------------------------------------------------- #
# Consolidation
# --------------------------------------------------------------------------- #
def test_consolidate_feasible_combination(client, db, auth, accounts):
    first = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"], quantity_kg=1000)
    second = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"], quantity_kg=1200)

    response = client.post(f"{API}/logistics/consolidate", headers=auth("buyer_a"),
                           json={"order_ids": [first.id, second.id]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["feasible"] is True, body["reasons"]
    assert body["total_weight_kg"] == 2200.0
    assert body["saving_ngn"] > 0
    assert body["combined_trip"]["total_cost_ngn"] < body["individual_total_ngn"]
    assert body["corridor"]["same_corridor"] is True
    assert [row["order_id"] for row in body["orders"]] == [first.id, second.id]
    assert body["candidate_vehicles"], "seeded 8t truck should cover the combined load"


def test_consolidate_infeasible_when_dropoffs_diverge(client, db, auth, accounts):
    near = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"], quantity_kg=800)
    far = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"], quantity_kg=800,
                      lat=6.5244, lon=3.3792)  # Lagos dropoff

    response = client.post(f"{API}/logistics/consolidate", headers=auth("buyer_a"),
                           json={"order_ids": [near.id, far.id]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["feasible"] is False
    assert body["corridor"]["same_corridor"] is False
    assert any("drop-off points" in reason for reason in body["reasons"])


def test_consolidate_rejects_mixed_buyers_and_unpaid_orders(client, db, auth, accounts):
    mine = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"])
    other = _make_order(db, buyer=accounts["buyer_b"], farmer=accounts["farmer_amina"])

    mixed = client.post(f"{API}/logistics/consolidate", headers=auth("admin"),
                        json={"order_ids": [mine.id, other.id]})
    assert mixed.status_code == 422
    assert mixed.json()["error"]["code"] == "mixed_buyers"

    draft = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"], status="draft")
    unpaid = client.post(f"{API}/logistics/consolidate", headers=auth("buyer_a"),
                         json={"order_ids": [mine.id, draft.id]})
    assert unpaid.status_code == 409
    assert unpaid.json()["error"]["code"] == "orders_not_consolidatable"


def test_discovery_reads_are_public_but_availability_rule_is_unchanged(client, db, auth):
    """Logged-out marketplace visitors may browse discovery lists (optional auth)."""
    transporters = client.get(f"{API}/logistics/transporters")
    assert transporters.status_code == 200, transporters.text
    assert [row["company_name"] for row in transporters.json()["items"]] == ["Musa Haulage Services"]
    assert "account_number" not in transporters.json()["items"][0]

    vehicles = client.get(f"{API}/logistics/vehicles")
    assert vehicles.status_code == 200
    assert [row["plate_number"] for row in vehicles.json()["items"]] == ["KWG-482-XA"]

    in_two_days = (utcnow() + timedelta(days=2)).isoformat()
    available = client.get(f"{API}/logistics/vehicles/available", params={"required_on": in_two_days})
    assert available.status_code == 200
    assert [row["vehicle"]["plate_number"] for row in available.json()["items"]] == ["KWG-482-XA"]
    assert all(row["confirmed_availability"] is True for row in available.json()["items"])

    # No confirmed window => not listed, still anonymously.
    past = client.get(f"{API}/logistics/vehicles/available",
                      params={"required_on": (utcnow() - timedelta(days=5)).isoformat()})
    assert past.status_code == 200
    assert past.json()["items"] == []

    anonymous_write = client.post(f"{API}/logistics/vehicles", json={"plate_number": "X-1", "capacity_kg": 10})
    assert anonymous_write.status_code == 401
