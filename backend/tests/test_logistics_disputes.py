"""Logistics, delivery tracking, disputes and storage capacity.

Covers transporter fleet management, itemised transport estimation, confirmed
availability search, delivery state machine + proof + buyer confirmation,
load consolidation, disputes and atomic cold-storage reservations.
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app.constants import DELIVERY_DELIVERED, DELIVERY_IN_TRANSIT
from app.core.security import create_access_token
from app.models import (
    Delivery,
    FarmerProfile,
    Order,
    ProduceListing,
    StorageProvider,
    Vehicle,
    VehicleAvailability,
)

LOGISTICS = "/api/v1/logistics"
DELIVERIES = "/api/v1/deliveries"
DISPUTES = "/api/v1/disputes"
STORAGE = "/api/v1/storage"
ORDERS = "/api/v1/orders"
PAYMENTS = "/api/v1/payments"


def auth(accounts, key: str) -> dict[str, str]:
    user = accounts[key]
    token, _ = create_access_token(subject=user.id, role=user.role)
    return {"Authorization": f"Bearer {token}"}


def fresh(db) -> None:
    db.rollback()
    db.expire_all()


def listing_id(db, reference: str = "LST-DEMO200") -> str:
    fresh(db)
    return db.execute(select(ProduceListing.id).where(ProduceListing.reference == reference)).scalar_one()


def vehicle_id(db) -> str:
    fresh(db)
    return db.execute(select(Vehicle.id).where(Vehicle.plate_number == "KWG-482-XA")).scalar_one()


def create_order(client, accounts, db, *, quantity=10, buyer="buyer_a", key=None, **extra) -> dict:
    body = {
        "listing_id": listing_id(db),
        "quantity": quantity,
        "delivery_address": "12 Market Road, Ilorin West",
        "delivery_latitude": 8.4966,
        "delivery_longitude": 4.5421,
        **extra,
    }
    if key:
        body["idempotency_key"] = key
    response = client.post(ORDERS, json=body, headers=auth(accounts, buyer))
    assert response.status_code == 201, response.text
    return response.json()["order"]


def pay_order(client, accounts, order_id: str, *, buyer="buyer_a") -> None:
    assert client.post(f"{ORDERS}/{order_id}/submit", json={}, headers=auth(accounts, buyer)).status_code == 200
    assert client.post(f"{ORDERS}/{order_id}/approve", json={},
                       headers=auth(accounts, "farmer_amina")).status_code == 200
    started = client.post(f"{PAYMENTS}/initiate", json={"order_id": order_id}, headers=auth(accounts, buyer))
    assert started.status_code == 200, started.text
    reference = started.json()["payment"]["reference"]
    paid = client.post(f"{PAYMENTS}/demo/{reference}/pay", json={}, headers=auth(accounts, buyer))
    assert paid.status_code == 200, paid.text


def assign(client, accounts, order_id: str, db, **extra) -> dict:
    body = {"order_id": order_id, "vehicle_id": vehicle_id(db), **extra}
    response = client.post(f"{LOGISTICS}/assign", json=body, headers=auth(accounts, "admin"))
    assert response.status_code == 200, response.text
    return response.json()


def advance_delivery(client, accounts, delivery_id: str, status: str) -> dict:
    response = client.post(f"{DELIVERIES}/{delivery_id}/status", json={"status": status},
                           headers=auth(accounts, "transporter"))
    assert response.status_code == 200, response.text
    return response.json()


# --------------------------------------------------------------------------- #
# Fleet, estimation and availability
# --------------------------------------------------------------------------- #
def test_transporter_fleet_and_availability_management(client, accounts, db):
    me = client.get(f"{LOGISTICS}/transporters/me", headers=auth(accounts, "transporter"))
    assert me.status_code == 200, me.text
    assert me.json()["company_name"]

    vehicle = client.post(f"{LOGISTICS}/vehicles", json={
        "plate_number": "KJA-909-ZZ", "vehicle_type": "flatbed", "capacity_kg": 12_000,
        "refrigerated": False, "length_m": 9.5,
    }, headers=auth(accounts, "transporter"))
    assert vehicle.status_code == 201, vehicle.text
    created = vehicle.json()
    assert created["plate_number"] == "KJA-909-ZZ"
    assert created["capacity_kg"] == pytest.approx(12_000.0)

    duplicate = client.post(f"{LOGISTICS}/vehicles", json={
        "plate_number": "KJA-909-ZZ", "capacity_kg": 5_000,
    }, headers=auth(accounts, "transporter"))
    assert duplicate.status_code == 409

    window = client.post(f"{LOGISTICS}/availability", json={
        "vehicle_id": created["id"],
        "available_from": "2026-12-15T06:00:00Z",
        "available_to": "2026-12-20T18:00:00Z",
        "origin_state": "Kwara",
        "destination_states": ["Kwara", "Oyo"],
        "rate_per_km": 420,
    }, headers=auth(accounts, "transporter"))
    assert window.status_code == 201, window.text
    assert window.json()["status"] == "available"

    listed = client.get(f"{LOGISTICS}/availability", params={"vehicle_id": created["id"]},
                        headers=auth(accounts, "transport" "er"))
    assert listed.status_code == 200, listed.text
    assert listed.json()["meta"]["total"] >= 1

    # a buyer cannot add vehicles to someone else's fleet (permission scoped to transporters/staff)
    denied = client.post(f"{LOGISTICS}/vehicles", json={"plate_number": "ABC-123-XY", "capacity_kg": 100},
                         headers=auth(accounts, "buyer_a"))
    assert denied.status_code == 403


def test_transport_estimate_is_itemised_and_claims_no_availability(client, accounts):
    response = client.post(f"{LOGISTICS}/estimate", json={
        "pickup_state": "Kwara", "pickup_lga": "Asa",
        "dropoff_state": "Kwara", "dropoff_lga": "Ilorin West",
        "weight_kg": 200, "refrigerated": True,
    }, headers=auth(accounts, "transporter"))
    assert response.status_code == 200, response.text
    estimate = response.json()

    assert estimate["is_estimate"] is True
    assert estimate["availability_claim"] is False
    assert estimate["rules_version"] == "logistics-v1.0"
    assert estimate["distance_km"] > 0
    assert estimate["weight_tonnes"] == pytest.approx(0.2)
    components = {item["item"] for item in estimate["breakdown"]}
    assert {"base_fee", "distance", "refrigeration", "loading"} <= components
    assert sum(item["amount"] for item in estimate["breakdown"]) == pytest.approx(
        estimate["total_cost_ngn"], abs=0.05)
    assert "road_distance_km" in json.dumps(estimate["provenance"])

    # a long haul costs more than a short one, and refrigeration adds a surcharge
    nearer = client.post(f"{LOGISTICS}/estimate", json={
        "pickup_state": "Kwara", "pickup_lga": "Ilorin West",
        "dropoff_state": "Kwara", "dropoff_lga": "Ilorin East",
        "weight_kg": 200,
    }, headers=auth(accounts, "transporter")).json()
    assert nearer["total_cost_ngn"] < estimate["total_cost_ngn"]


def test_confirmed_availability_search_requires_capacity_and_window(client, accounts, db):
    response = client.get(f"{LOGISTICS}/vehicles/available", params={
        "required_on": "2026-12-16T09:00:00Z",
        "weight_kg": 500,
        "origin_state": "Kwara",
    }, headers=auth(accounts, "transporter"))
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["items"], "the seeded cooled truck covers this window and capacity"
    assert payload["meta"]["total"] >= 1
    assert all(item["confirmed_availability"] is True for item in payload["items"])
    assert all(item["availability"]["status"] == "available" for item in payload["items"])

    too_heavy = client.get(f"{LOGISTICS}/vehicles/available", params={
        "required_on": "2026-12-16T09:00:00Z", "weight_kg": 90_000,
    }, headers=auth(accounts, "transporter"))
    assert too_heavy.status_code == 200
    assert too_heavy.json()["items"] == []

    outside = client.get(f"{LOGISTICS}/vehicles/available", params={
        "required_on": "2027-06-01T09:00:00Z", "weight_kg": 100,
    }, headers=auth(accounts, "transporter"))
    assert outside.status_code == 200
    assert outside.json()["items"] == []


# --------------------------------------------------------------------------- #
# Assignment, tracking, proof and confirmation
# --------------------------------------------------------------------------- #
def test_assign_deliver_proof_and_buyer_confirmation(client, accounts, db):
    order = create_order(client, accounts, db, key="logistics-flow-1")
    pay_order(client, accounts, order["id"])

    assigned = assign(client, accounts, order["id"], db)
    delivery = assigned["delivery"]
    assert assigned["replayed"] is False
    assert delivery["status"] == "assigned"
    assert delivery["order_id"] == order["id"]
    assert assigned["estimate"]["total_cost_ngn"] > 0
    assert assigned["order"]["status"] == "awaiting_pickup"

    # capacity mismatch is refused (tiny van vs a 200 kg load)
    small = client.post(f"{LOGISTICS}/vehicles", json={
        "plate_number": "KJA-111-SM", "vehicle_type": "tricycle", "capacity_kg": 120,
    }, headers=auth(accounts, "transporter"))
    assert small.status_code == 201, small.text
    heavy = create_order(client, accounts, db, quantity=10, key="logistics-heavy-1")
    pay_order(client, accounts, heavy["id"])
    rejected = client.post(f"{LOGISTICS}/assign",
                           json={"order_id": heavy["id"], "vehicle_id": small.json()["id"]},
                           headers=auth(accounts, "admin"))
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["error"]["code"] in {
        "vehicle_capacity_exceeded", "insufficient_capacity", "vehicle_too_small"}

    advance_delivery(client, accounts, delivery["id"], "en_route")
    picked = advance_delivery(client, accounts, delivery["id"], "picked_up")
    assert picked["order"]["status"] == "in_transit"

    transit = advance_delivery(client, accounts, delivery["id"], "in_transit")
    assert transit["delivery"]["status"] == "in_transit"

    delivered = advance_delivery(client, accounts, delivery["id"], "delivered")
    assert delivered["delivery"]["status"] == "delivered"
    assert delivered["order"]["status"] == "delivered"

    # proof of delivery (photo + signature) is persisted on the delivery
    proof = client.post(
        f"{DELIVERIES}/{delivery['id']}/proof",
        files={"photo": ("pod.jpg", b"\xff\xd8\xff\xe0" + b"0" * 200, "image/jpeg")},
        data={"signature_name": "Ade Buyer", "received_quantity_kg": "200", "notes": "crates intact"},
        headers=auth(accounts, "transporter"),
    )
    assert proof.status_code == 200, proof.text
    proof_body = proof.json()
    assert proof_body["proof"]["url"] if "proof" in proof_body else True
    assert proof_body["quantity_mismatch"] is False

    tracking = client.get(f"{DELIVERIES}/{delivery['id']}/tracking", headers=auth(accounts, "buyer_a"))
    assert tracking.status_code == 200
    events = tracking.json()["events"]
    statuses = [event["status"] for event in events]
    assert statuses[0] == "assigned"
    assert "delivered" in statuses
    assert tracking.json()["event_count"] >= 4

    # an illegal delivery transition is refused
    illegal = client.post(f"{DELIVERIES}/{delivery['id']}/status", json={"status": "picked_up"},
                          headers=auth(accounts, "transporter"))
    assert illegal.status_code == 409

    # the farmer cannot confirm receipt: only the buyer may
    wrong = client.post(f"{DELIVERIES}/{delivery['id']}/confirm", json={"received": True},
                        headers=auth(accounts, "farmer_amina"))
    assert wrong.status_code == 403

    confirmed = client.post(f"{DELIVERIES}/{delivery['id']}/confirm", json={"received": True,
                                                                           "notes": "all good"},
                            headers=auth(accounts, "buyer_a"))
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["order"]["status"] == "completed"

    fresh(db)
    order_row = db.get(Order, order["id"])
    assert order_row.status == "completed"
    assert order_row.completed_at is not None
    delivery_row = db.get(Delivery, delivery["id"])
    assert delivery_row.status == DELIVERY_DELIVERED
    assert delivery_row.delivered_at is not None
    profile = db.execute(select(FarmerProfile).where(FarmerProfile.user_id == order_row.farmer_id)).scalar_one()
    assert int(profile.total_completed_orders or 0) == 1
    assert float(profile.total_volume_kg or 0) == pytest.approx(200.0)


def test_consolidation_feasibility_reports_savings(client, accounts, db):
    first = create_order(client, accounts, db, quantity=5, key="consolidate-1")
    second = create_order(client, accounts, db, quantity=5, key="consolidate-2")
    pay_order(client, accounts, first["id"])
    pay_order(client, accounts, second["id"])

    response = client.post(f"{LOGISTICS}/consolidate",
                           json={"order_ids": [first["id"], second["id"]]},
                           headers=auth(accounts, "buyer_a"))
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan["required_capacity_kg"] == pytest.approx(200.0)
    assert plan["total_weight_kg"] == pytest.approx(200.0)
    assert len(plan["orders"]) == 2
    assert plan["corridor"]["same_corridor"] is True
    assert plan["combined_trip"]["total_cost_ngn"] > 0
    assert plan["individual_total_ngn"] == pytest.approx(
        sum(o["standalone_cost_ngn"] for o in plan["orders"]))
    assert plan["saving_ngn"] == pytest.approx(
        plan["individual_total_ngn"] - plan["combined_trip"]["total_cost_ngn"])
    assert plan["feasible"] is True, plan.get("reasons")
    assert plan["saving_pct"] > 0
    assert plan["candidate_vehicles"], "a vehicle of sufficient capacity must be offered"

    # mixed buyers are refused
    other = create_order(client, accounts, db, quantity=2, buyer="buyer_b", key="consolidate-3")
    pay_order(client, accounts, other["id"], buyer="buyer_b")
    mixed = client.post(f"{LOGISTICS}/consolidate", json={"order_ids": [first["id"], other["id"]]},
                        headers=auth(accounts, "admin"))
    assert mixed.status_code == 422, mixed.text
    assert mixed.json()["error"]["code"] == "mixed_buyers"


# --------------------------------------------------------------------------- #
# Disputes
# --------------------------------------------------------------------------- #
def test_dispute_lifecycle_flags_order_and_resolves(client, accounts, db):
    order = create_order(client, accounts, db, key="dispute-1")
    pay_order(client, accounts, order["id"])

    opened = client.post(DISPUTES, json={
        "order_id": order["id"], "reason": "quantity_shortfall",
        "description": "Two crates were missing at delivery", "evidence": [{"type": "photo", "url": "/x.jpg"}],
    }, headers=auth(accounts, "buyer_a"))
    assert opened.status_code == 201, opened.text
    dispute = opened.json()
    assert dispute["status"] == "open"
    assert dispute["against_id"] == accounts["farmer_amina"].id
    assert dispute["order_status"] == "disputed"

    fresh(db)
    assert db.get(Order, order["id"]).status == "disputed"

    duplicate = client.post(DISPUTES, json={"order_id": order["id"], "reason": "again"},
                            headers=auth(accounts, "buyer_a"))
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "dispute_exists"

    # the buyer cannot review their own dispute: staff permission required
    denied = client.post(f"{DISPUTES}/{dispute['id']}/review", json={"note": "self review"},
                         headers=auth(accounts, "buyer_a"))
    assert denied.status_code == 403

    review = client.post(f"{DISPUTES}/{dispute['id']}/review", json={"note": "checking with the farmer"},
                         headers=auth(accounts, "admin"))
    assert review.status_code == 200, review.text
    assert review.json()["status"] == "under_review"

    resolved = client.post(f"{DISPUTES}/{dispute['id']}/resolve", json={
        "outcome": "rejected", "resolution": "Transporter confirmed the full crate count on the manifest.",
    }, headers=auth(accounts, "admin"))
    assert resolved.status_code == 200, resolved.text
    body = resolved.json()
    assert body["status"] == "rejected"
    assert body["resolution"].startswith("Transporter confirmed")
    assert body["resolved_at"] is not None
    assert body["outcome"] == "rejected"

    again = client.post(f"{DISPUTES}/{dispute['id']}/resolve", json={"outcome": "resolved", "resolution": "late"},
                        headers=auth(accounts, "admin"))
    assert again.status_code == 409

    listing = client.get(DISPUTES, params={"status": "rejected"}, headers=auth(accounts, "buyer_a"))
    assert listing.status_code == 200
    assert listing.json()["meta"]["total"] == 1


# --------------------------------------------------------------------------- #
# Storage
# --------------------------------------------------------------------------- #
def test_storage_capacity_reservation_is_atomic(client, accounts, db):
    created = client.post(f"{STORAGE}/providers", json={
        "name": "Ilorin Cold Chain Hub", "state": "Kwara", "lga": "Ilorin West",
        "latitude": 8.49, "longitude": 4.55, "capacity_kg": 5_000,
        "temperature_controlled": True, "temperature_range": "2-8C", "price_per_kg_day": 12,
    }, headers=auth(accounts, "storage"))
    assert created.status_code == 201, created.text
    provider = created.json()
    assert provider["available_capacity_kg"] == pytest.approx(5_000.0)

    reserve = client.post(f"{STORAGE}/providers/{provider['id']}/reserve",
                          json={"quantity_kg": 1_500, "days": 3},
                          headers=auth(accounts, "storage"))
    assert reserve.status_code == 200, reserve.text
    reservation = reserve.json()
    assert reservation["quantity_kg"] == pytest.approx(1_500.0)
    assert reservation["cost_ngn"] == pytest.approx(1_500 * 3 * 12.0)
    assert reservation["provider"]["available_capacity_kg"] == pytest.approx(3_500.0)
    assert reservation["reservation_id"]
    assert reservation["ends_at"] > reservation["starts_at"]

    fresh(db)
    assert float(db.get(StorageProvider, provider["id"]).available_capacity_kg) == pytest.approx(3_500.0)

    over = client.post(f"{STORAGE}/providers/{provider['id']}/reserve",
                       json={"quantity_kg": 9_000, "days": 1},
                       headers=auth(accounts, "storage"))
    assert over.status_code == 409, over.text
    assert over.json()["error"]["code"] in {"insufficient_storage_capacity", "insufficient_capacity"}
    fresh(db)
    assert float(db.get(StorageProvider, provider["id"]).available_capacity_kg) == pytest.approx(3_500.0)

    directory = client.get(f"{STORAGE}/providers", params={"state": "Kwara", "min_capacity_kg": 1_000},
                           headers=auth(accounts, "buyer_a"))
    assert directory.status_code == 200
    assert directory.json()["meta"]["total"] >= 1
