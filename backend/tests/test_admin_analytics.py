"""Administration operations and computed impact analytics.

Admin: user directory/filters, suspension, verification queues and decisions,
listing moderation, transaction view, platform health, config + audit trail,
support tickets and usage analytics — all permission gated.

Analytics: every impact metric must be reproducible from real rows and carry
value/unit/calculation/source/period/is_estimate; rescued produce is verified
from delivered orders only and snapshots must persist.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.constants import LISTING_ACTIVE, LISTING_PENDING, LISTING_REJECTED
from app.core.security import create_access_token
from app.models import (
    BuyerProfile,
    FarmerProfile,
    ImpactRecord,
    Order,
    ProduceListing,
    Transporter,
    User,
)

ADMIN = "/api/v1/admin"
ANALYTICS = "/api/v1/analytics"
ORDERS = "/api/v1/orders"
PAYMENTS = "/api/v1/payments"
LOGISTICS = "/api/v1/logistics"
DELIVERIES = "/api/v1/deliveries"
FOODLOSS = "/api/v1/food-loss"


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


def create_and_pay(client, accounts, db, *, quantity=10, buyer="buyer_a", key=None) -> dict:
    body = {"listing_id": listing_id(db), "quantity": quantity,
            "delivery_address": "12 Market Road, Ilorin West",
            "delivery_latitude": 8.4966, "delivery_longitude": 4.5421}
    if key:
        body["idempotency_key"] = key
    created = client.post(ORDERS, json=body, headers=auth(accounts, buyer))
    assert created.status_code == 201, created.text
    order = created.json()["order"]
    oid = order["id"]
    assert client.post(f"{ORDERS}/{oid}/submit", json={}, headers=auth(accounts, buyer)).status_code == 200
    assert client.post(f"{ORDERS}/{oid}/approve", json={},
                       headers=auth(accounts, "farmer_amina")).status_code == 200
    started = client.post(f"{PAYMENTS}/initiate", json={"order_id": oid}, headers=auth(accounts, buyer))
    assert started.status_code == 200, started.text
    reference = started.json()["payment"]["reference"]
    assert client.post(f"{PAYMENTS}/demo/{reference}/pay", json={},
                       headers=auth(accounts, buyer)).status_code == 200
    return order


# --------------------------------------------------------------------------- #
# Admin: users, moderation, verification
# --------------------------------------------------------------------------- #
def test_admin_user_directory_filters_and_permission_gate(client, accounts):
    listing = client.get(f"{ADMIN}/users", params={"role": "farmer"}, headers=auth(accounts, "admin"))
    assert listing.status_code == 200, listing.text
    body = listing.json()
    assert body["meta"]["total"] == 2
    assert {item["role"] for item in body["items"]} == {"farmer"}

    search = client.get(f"{ADMIN}/users", params={"q": "amina"}, headers=auth(accounts, "admin"))
    assert search.status_code == 200
    assert search.json()["meta"]["total"] == 1
    assert search.json()["items"][0]["email"].startswith("amina")

    inactive = client.get(f"{ADMIN}/users", params={"is_active": "false"}, headers=auth(accounts, "admin"))
    assert inactive.status_code == 200
    assert inactive.json()["meta"]["total"] == 0

    # buyers do not hold admin:users
    denied = client.get(f"{ADMIN}/users", headers=auth(accounts, "buyer_a"))
    assert denied.status_code == 403
    assert denied.json()["error"]["code"]


def test_suspend_and_reactivate_with_reason(client, accounts, db):
    short = client.post(f"{ADMIN}/users/{accounts['farmer_tunde'].id}/suspend", json={"reason": "x"},
                        headers=auth(accounts, "admin"))
    assert short.status_code == 422

    suspended = client.post(f"{ADMIN}/users/{accounts['farmer_tunde'].id}/suspend",
                            json={"reason": "Repeated listing quality complaints"},
                            headers=auth(accounts, "admin"))
    assert suspended.status_code == 200, suspended.text
    assert suspended.json()["is_active"] is False
    fresh(db)
    assert db.get(User, accounts["farmer_tunde"].id).is_active is False

    reactivated = client.post(f"{ADMIN}/users/{accounts['farmer_tunde'].id}/reactivate",
                              headers=auth(accounts, "admin"))
    assert reactivated.status_code == 200, reactivated.text
    assert reactivated.json()["is_active"] is True

    # every decision is audited
    logs = client.get(f"{ADMIN}/audit-logs", params={"entity_type": "user",
                                                    "entity_id": accounts["farmer_tunde"].id},
                      headers=auth(accounts, "admin"))
    assert logs.status_code == 200
    actions = {item["action"] for item in logs.json()["items"]}
    assert {"admin.user_suspended", "admin.user_reactivated"} <= actions


def test_verification_queue_and_decision(client, accounts, db):
    fresh(db)
    farmer = db.execute(select(FarmerProfile).where(
        FarmerProfile.user_id == accounts["farmer_tunde"].id)).scalar_one()
    farmer.verification_status = "pending"
    buyer = db.execute(select(BuyerProfile).where(
        BuyerProfile.user_id == accounts["buyer_b"].id)).scalar_one()
    buyer.verification_status = "pending"
    transporter = db.execute(select(Transporter).where(
        Transporter.user_id == accounts["transporter"].id)).scalar_one()
    transporter.verification_status = "pending"
    db.commit()
    farmer_id, buyer_id, transporter_id = farmer.id, buyer.id, transporter.id

    queue = client.get(f"{ADMIN}/verifications", params={"entity": "farmer", "status": "pending"},
                       headers=auth(accounts, "admin"))
    assert queue.status_code == 200, queue.text
    items = queue.json()["items"]
    assert any(item["id"] == farmer_id and item["entity"] == "farmer" for item in items)

    decision = client.post(f"{ADMIN}/verifications/farmer/{farmer_id}",
                           json={"status": "verified", "note": "Farm inspection passed"},
                           headers=auth(accounts, "admin"))
    assert decision.status_code == 200, decision.text
    assert decision.json()["status"] == "verified"

    for entity, entity_id in (("buyer", buyer_id), ("transporter", transporter_id)):
        response = client.post(f"{ADMIN}/verifications/{entity}/{entity_id}",
                               json={"status": "rejected", "note": "Documents unreadable"},
                               headers=auth(accounts, "admin"))
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "rejected"

    fresh(db)
    assert db.get(FarmerProfile, farmer_id).verification_status == "verified"
    assert db.get(BuyerProfile, buyer_id).verification_status == "rejected"
    assert db.get(Transporter, transporter_id).verification_status == "rejected"

    unknown = client.post(f"{ADMIN}/verifications/grocer/{farmer_id}", json={"status": "verified"},
                          headers=auth(accounts, "admin"))
    assert unknown.status_code in (404, 422)


def test_listing_moderation_queue_and_decision(client, accounts, db):
    fresh(db)
    listing = db.execute(select(ProduceListing).where(
        ProduceListing.reference == "LST-DEMOPE1")).scalar_one()
    listing.status = LISTING_PENDING
    db.commit()
    listing_pk = listing.id

    queue = client.get(f"{ADMIN}/listings", params={"status": "pending_review"},
                       headers=auth(accounts, "admin"))
    assert queue.status_code == 200, queue.text
    assert queue.json()["meta"]["total"] >= 1
    assert listing_pk in {item["id"] for item in queue.json()["items"]}

    approved = client.post(f"{ADMIN}/listings/{listing_pk}/moderate",
                           json={"decision": "approve", "note": "Photos and grade verified"},
                           headers=auth(accounts, "admin"))
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == LISTING_ACTIVE

    fresh(db)
    second = db.execute(select(ProduceListing).where(
        ProduceListing.reference == "LST-DEMOON1")).scalar_one()
    second.status = LISTING_PENDING
    db.commit()
    rejected = client.post(f"{ADMIN}/listings/{second.id}/moderate",
                           json={"decision": "reject", "note": "Price outlier"},
                           headers=auth(accounts, "admin"))
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == LISTING_REJECTED
    fresh(db)
    assert db.get(ProduceListing, second.id).status == LISTING_REJECTED


# --------------------------------------------------------------------------- #
# Admin: transactions, health, config, audit, tickets, usage
# --------------------------------------------------------------------------- #
def test_transaction_view_and_platform_health(client, accounts, db):
    order = create_and_pay(client, accounts, db, key="admin-tx-1")

    tx = client.get(f"{ADMIN}/transactions", headers=auth(accounts, "admin"))
    assert tx.status_code == 200, tx.text
    body = tx.json()
    assert body["meta"]["total"] == 1
    item = body["items"][0]
    assert item["order_id"] == order["id"]
    assert item["status"] == "paid"
    assert item["amount_paid"] == pytest.approx(order["total_amount"])
    assert item["payment"]["status"] == "paid"
    assert body["totals"]["paid_value"] == pytest.approx(order["total_amount"])

    filtered = client.get(f"{ADMIN}/transactions", params={"status": "awaiting_payment"},
                          headers=auth(accounts, "admin"))
    assert filtered.status_code == 200
    assert filtered.json()["meta"]["total"] == 0

    # buyers cannot read the platform-wide transaction ledger
    denied = client.get(f"{ADMIN}/transactions", headers=auth(accounts, "buyer_a"))
    assert denied.status_code == 403

    health = client.get(f"{ADMIN}/health", headers=auth(accounts, "admin"))
    assert health.status_code == 200, health.text
    payload = health.json()
    assert payload["status"] == "ok"
    assert payload["database"] == "ok"
    assert payload["counts"]["orders"] == 1
    assert payload["counts"]["payments"] == 1
    assert payload["agent_failures"] >= 0
    assert payload["provider_modes"]


def test_config_roundtrip_and_audit_trail(client, accounts, db):
    config = client.get(f"{ADMIN}/config", headers=auth(accounts, "admin"))
    assert config.status_code == 200, config.text
    keys = {item["key"] for item in config.json()["items"]}
    assert "platform_fee_rate" in keys

    updated = client.put(f"{ADMIN}/config/platform_fee_rate",
                         json={"value": 0.0175, "description": "Pilot fee rate"},
                         headers=auth(accounts, "admin"))
    assert updated.status_code == 200, updated.text
    assert updated.json()["value"] == pytest.approx(0.0175)

    created = client.put(f"{ADMIN}/config/feature.load_consolidation",
                         json={"value": {"enabled": True}, "description": "Consolidation flag"},
                         headers=auth(accounts, "admin"))
    assert created.status_code == 200, created.text

    fresh(db)
    from app.models import PlatformConfig

    stored = db.execute(select(PlatformConfig).where(PlatformConfig.key == "platform_fee_rate")).scalar_one()
    assert stored.value == {"value": pytest.approx(0.0175)} or stored.value.get("value") == pytest.approx(0.0175)

    logs = client.get(f"{ADMIN}/audit-logs", params={"entity_type": "platform_config"},
                      headers=auth(accounts, "admin"))
    assert logs.status_code == 200
    actions = {item["action"] for item in logs.json()["items"]}
    assert "admin.config_updated" in actions

    # a buyer may not write platform config
    denied = client.put(f"{ADMIN}/config/platform_fee_rate", json={"value": 0.5},
                        headers=auth(accounts, "buyer_a"))
    assert denied.status_code == 403


def test_support_ticket_lifecycle(client, accounts, db):
    created = client.post(f"{ADMIN}/support-tickets", json={
        "subject": "Payment not reflecting",
        "body": "I paid for ORD-123 but the app still shows unpaid.",
        "category": "payments", "priority": "high",
    }, headers=auth(accounts, "buyer_a"))
    assert created.status_code == 201, created.text
    ticket = created.json()
    assert ticket["status"] == "open"
    assert ticket["reference"].startswith("TKT-")

    queue = client.get(f"{ADMIN}/support-tickets", params={"status": "open"},
                       headers=auth(accounts, "admin"))
    assert queue.status_code == 200
    assert queue.json()["meta"]["total"] == 1

    progressed = client.patch(f"{ADMIN}/support-tickets/{ticket['id']}",
                              json={"status": "in_progress", "priority": "urgent",
                                    "assigned_to": accounts["support"].id},
                              headers=auth(accounts, "admin"))
    assert progressed.status_code == 200, progressed.text
    assert progressed.json()["status"] == "in_progress"

    resolved = client.patch(f"{ADMIN}/support-tickets/{ticket['id']}",
                            json={"status": "resolved",
                                  "resolution": "Provider webhook retried; payment confirmed."},
                            headers=auth(accounts, "admin"))
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "resolved"
    assert resolved.json()["resolution"].startswith("Provider webhook")

    usage = client.get(f"{ADMIN}/usage", headers=auth(accounts, "admin"))
    assert usage.status_code == 200, usage.text
    assert "daily" in usage.json()
    assert usage.json()["totals"]["orders_created"] >= 0


# --------------------------------------------------------------------------- #
# Analytics / impact
# --------------------------------------------------------------------------- #
def test_impact_metrics_are_provenanced_and_snapshot_persists(client, accounts, db):
    report = client.get(f"{ANALYTICS}/impact", headers=auth(accounts, "admin"))
    assert report.status_code == 200, report.text
    payload = report.json()
    assert payload["metrics"], "impact report must expose metrics"
    required = {"key", "label", "value", "unit", "calculation", "source",
                "period_start", "period_end", "is_estimate"}
    for metric in payload["metrics"]:
        assert required <= set(metric), metric
        assert isinstance(metric["value"], (int, float))
        assert metric["calculation"]
        assert "orders" in metric["source"] or metric["source"]

    snapshot = client.post(f"{ANALYTICS}/impact/snapshot", json={}, headers=auth(accounts, "admin"))
    assert snapshot.status_code == 201, snapshot.text
    assert snapshot.json()["created"] >= 1
    fresh(db)
    records = db.execute(select(ImpactRecord)).scalars().all()
    assert len(records) == snapshot.json()["created"]
    assert all(record.kind and record.source for record in records)

    stored = client.get(f"{ANALYTICS}/impact/snapshots", headers=auth(accounts, "admin"))
    assert stored.status_code == 200
    assert stored.json()["items"]

    definitions = client.get(f"{ANALYTICS}/metrics/definitions", headers=auth(accounts, "admin"))
    assert definitions.status_code == 200
    assert definitions.json()["total"] >= 10
    for definition in definitions.json()["items"]:
        assert definition["calculation"] and definition["source"]


def test_verified_rescue_counts_only_delivered_orders(client, accounts, db):
    order = create_and_pay(client, accounts, db, key="rescue-1")

    early = client.post(f"{FOODLOSS}/rescue/{order['id']}/verify", headers=auth(accounts, "admin"))
    assert early.status_code == 409, early.text
    assert early.json()["error"]["code"] == "delivery_not_completed"

    before = client.get(f"{ANALYTICS}/impact", headers=auth(accounts, "admin")).json()
    rescued_before = next(m["value"] for m in before["metrics"] if m["key"] == "verified_rescued_produce_kg")
    assert rescued_before == pytest.approx(0.0)

    # deliver and confirm the order, then verify the rescue
    fresh(db)
    from app.models import Vehicle

    vehicle = db.execute(select(Vehicle).where(Vehicle.plate_number == "KWG-482-XA")).scalar_one()
    assigned = client.post(f"{LOGISTICS}/assign", json={"order_id": order["id"], "vehicle_id": vehicle.id},
                           headers=auth(accounts, "admin"))
    assert assigned.status_code == 200, assigned.text
    delivery_id = assigned.json()["delivery"]["id"]
    for status in ("en_route", "picked_up", "in_transit", "delivered"):
        step = client.post(f"{DELIVERIES}/{delivery_id}/status", json={"status": status},
                           headers=auth(accounts, "transporter"))
        assert step.status_code == 200, step.text
    confirmed = client.post(f"{DELIVERIES}/{delivery_id}/confirm", json={"received": True},
                            headers=auth(accounts, "buyer_a"))
    assert confirmed.status_code == 200, confirmed.text

    verified = client.post(f"{FOODLOSS}/rescue/{order['id']}/verify", headers=auth(accounts, "admin"))
    assert verified.status_code == 200, verified.text
    assert verified.json()["rescued_kg"] == pytest.approx(200.0)
    assert verified.json()["created"] is True

    again = client.post(f"{FOODLOSS}/rescue/{order['id']}/verify", headers=auth(accounts, "admin"))
    assert again.status_code == 200
    assert again.json()["created"] is False

    after = client.get(f"{ANALYTICS}/impact", headers=auth(accounts, "admin")).json()
    rescued_after = next(m["value"] for m in after["metrics"] if m["key"] == "verified_rescued_produce_kg")
    assert rescued_after == pytest.approx(200.0)

    completed = next(m for m in after["metrics"] if m["key"] == "completed_transactions")
    assert completed["value"] >= 1

    # a cancelled order never adds rescued volume
    cancelled = client.post(ORDERS, json={"listing_id": listing_id(db), "quantity": 3,
                                          "idempotency_key": "rescue-cancelled"},
                            headers=auth(accounts, "buyer_a"))
    cancelled_id = cancelled.json()["order"]["id"]
    cancelled_order = cancelled.json()["order"]
    client.post(f"{ORDERS}/{cancelled_id}/cancel", json={"reason": "changed mind"},
                headers=auth(accounts, "buyer_a"))
    final = client.get(f"{ANALYTICS}/impact", headers=auth(accounts, "admin")).json()
    assert next(m["value"] for m in final["metrics"]
                if m["key"] == "verified_rescued_produce_kg") == pytest.approx(200.0)
    assert cancelled_order["status"] == "draft"


def test_regional_marketplace_and_role_dashboards(client, accounts, db):
    create_and_pay(client, accounts, db, key="analytics-1")

    regional = client.get(f"{ANALYTICS}/impact/regional", headers=auth(accounts, "admin"))
    assert regional.status_code == 200, regional.text
    items = regional.json()["items"]
    assert items
    assert {"state", "supply_kg", "open_demand_kg"} <= set(items[0])
    assert regional.json()["totals"]

    marketplace = client.get(f"{ANALYTICS}/marketplace", headers=auth(accounts, "admin"))
    assert marketplace.status_code == 200, marketplace.text
    # The funnel payload is {period_start, period_end, stages, conversion}; the ordered
    # stage rows live under "stages" (same shape tests/test_analytics.py relies on).
    funnel = marketplace.json()["funnel"]["stages"]
    stages = {stage["stage"] for stage in funnel}
    assert {"orders_created", "orders_paid"} <= stages
    assert marketplace.json()["top_crops"]
    assert marketplace.json()["order_status_counts"]

    for role, key in (("farmer", "farmer_amina"), ("buyer", "buyer_a"),
                      ("transporter", "transporter"), ("cooperative", "cooperative"),
                      ("admin", "admin")):
        dashboard = client.get(f"{ANALYTICS}/dashboard/{role}", headers=auth(accounts, key))
        assert dashboard.status_code == 200, (role, dashboard.text)
        assert dashboard.json()["role"] == role

    farmer_dashboard = client.get(f"{ANALYTICS}/dashboard/farmer",
                                  headers=auth(accounts, "farmer_amina")).json()
    assert farmer_dashboard["orders"]["incoming"] >= 1
    admin_dashboard = client.get(f"{ANALYTICS}/dashboard/admin", headers=auth(accounts, "admin")).json()
    assert admin_dashboard["platform"]["orders"] >= 1

    unknown = client.get(f"{ANALYTICS}/dashboard/wizard", headers=auth(accounts, "admin"))
    assert unknown.status_code == 422
