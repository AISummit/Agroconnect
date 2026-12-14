"""Administration console API tests: users, verification, moderation, transactions,
config, audit, support tickets, health and usage.

Fixtures come from ``tests/conftest.py`` (fresh seeded DB per test, ``client``,
``auth`` and ``db``).
"""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.security import hash_password
from app.models import (
    BuyerProfile,
    Crop,
    Delivery,
    FarmerProfile,
    Order,
    Payment,
    ProduceListing,
    SupportTicket,
    User,
    utcnow,
)

BASE = "/api/v1"
ADMIN_ROUTES = [
    "/admin/users",
    "/admin/verifications",
    "/admin/listings?status=all",
    "/admin/transactions",
    "/admin/health",
    "/admin/config",
    "/admin/audit-logs",
    "/admin/support-tickets",
    "/admin/usage",
]


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _new_user(db, *, role: str, email: str, phone: str, verification: str = "pending",
              state: str = "Kwara") -> User:
    user = User(email=email, phone=phone, full_name=f"{role.title()} Test User", role=role,
                password_hash=hash_password("Demo1234!"), verification_status=verification,
                state=state, is_verified=verification == "verified")
    db.add(user)
    db.flush()
    return user


def _pending_farmer(db) -> tuple[User, FarmerProfile]:
    user = _new_user(db, role="farmer", email="pending.farmer@example.ng", phone="+2348099990001")
    profile = FarmerProfile(user_id=user.id, verification_status="pending", farm_size_ha=3.5,
                            primary_crops=["tomato"])
    db.add(profile)
    db.commit()
    return user, profile


def _pending_listing(db, farmer_id: str) -> ProduceListing:
    crop = db.execute(select(Crop).where(Crop.name == "tomato")).scalar_one()
    listing = ProduceListing(
        reference="LST-TESTMOD1", farmer_id=farmer_id, crop_id=crop.id, crop_name="tomato",
        quantity=10, unit="crate", quantity_kg=200, unit_price=18000,
        status="pending_review", state="Kwara", lga="Asa", is_demo=False,
    )
    db.add(listing)
    db.commit()
    return listing


def _transaction_rows(db, accounts) -> tuple[Order, Payment, Delivery]:
    order = Order(
        order_number="ORD-TEST-0001", buyer_id=accounts["buyer_a"].id,
        farmer_id=accounts["farmer_amina"].id, crop_name="tomato", quantity=10, unit="crate",
        quantity_kg=200, unit_price=18000, subtotal=180000, logistics_fee=45000,
        platform_fee=3375, total_amount=228375, status="completed", payment_status="paid",
        currency="NGN", completed_at=utcnow(), paid_at=utcnow(), is_demo=False,
    )
    db.add(order)
    db.flush()
    payment = Payment(order_id=order.id, provider="demo", reference="PAY-TEST-0001",
                      amount=228375, currency="NGN", status="paid", paid_at=utcnow())
    delivery = Delivery(order_id=order.id, status="delivered", cost=45000, distance_km=62.5,
                        delivered_at=utcnow(), currency="NGN")
    db.add_all([payment, delivery])
    db.commit()
    return order, payment, delivery


# --------------------------------------------------------------------------- #
# authorization matrix
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("route", ADMIN_ROUTES)
@pytest.mark.parametrize("account", ["farmer_amina", "buyer_a"])
def test_non_staff_gets_403_on_admin_routes(client, auth, route, account):
    response = client.get(f"{BASE}{route}", headers=auth(account))
    assert response.status_code == 403, (route, account, response.text)
    assert response.json()["error"]["code"] in {"permission_denied", "missing_permission"}


def test_admin_routes_reject_anonymous(client):
    response = client.get(f"{BASE}/admin/users")
    assert response.status_code == 401


def test_support_officer_scoped_permissions(client, auth):
    assert client.get(f"{BASE}/admin/audit-logs", headers=auth("support")).status_code == 200
    assert client.get(f"{BASE}/admin/listings?status=all", headers=auth("support")).status_code == 200
    assert client.get(f"{BASE}/admin/support-tickets", headers=auth("support")).status_code == 200
    assert client.get(f"{BASE}/admin/health", headers=auth("support")).status_code == 200
    # support lacks admin:users / admin:verify / admin:config
    assert client.get(f"{BASE}/admin/users", headers=auth("support")).status_code == 403
    assert client.get(f"{BASE}/admin/verifications", headers=auth("support")).status_code == 403
    assert client.get(f"{BASE}/admin/config", headers=auth("support")).status_code == 403


# --------------------------------------------------------------------------- #
# users
# --------------------------------------------------------------------------- #
def test_user_list_filters_search_and_pagination(client, auth, accounts):
    response = client.get(f"{BASE}/admin/users?role=farmer&status=active&per_page=1&page=1",
                          headers=auth("admin"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["meta"]["per_page"] == 1
    assert len(body["items"]) == 1
    assert body["meta"]["total"] == 2  # amina + tunde
    assert body["items"][0]["role"] == "farmer"
    assert body["filters"]["status"] == "active"

    search = client.get(f"{BASE}/admin/users?q=amina", headers=auth("admin")).json()
    assert [item["email"] for item in search["items"]] == ["amina.farmer@agroconnect.ng"]

    unknown_role = client.get(f"{BASE}/admin/users?role=wizard", headers=auth("admin"))
    assert unknown_role.status_code == 422
    assert unknown_role.json()["error"]["code"] == "validation_error"


def test_user_patch_validates_role_and_is_audited(client, auth, db, accounts):
    target = accounts["farmer_tunde"]
    bad = client.patch(f"{BASE}/admin/users/{target.id}", headers=auth("admin"), json={"role": "wizard"})
    assert bad.status_code == 422

    response = client.patch(f"{BASE}/admin/users/{target.id}", headers=auth("admin"),
                            json={"role": "cooperative_manager", "lga": "Ilorin South",
                                  "verification_status": "rejected"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["role"] == "cooperative_manager"
    assert body["lga"] == "Ilorin South"
    assert body["verification_status"] == "rejected"
    assert body["is_verified"] is False

    audit = client.get(f"{BASE}/admin/audit-logs?entity_id={target.id}", headers=auth("admin")).json()
    assert any(item["action"] == "admin.user_updated" for item in audit["items"])


def test_suspend_blocks_login_and_revokes_sessions_then_reactivates(client, auth, accounts):
    login = client.post(f"{BASE}/auth/login",
                        json={"identifier": accounts["buyer_b"].email, "password": "Demo1234!"})
    assert login.status_code == 200
    refresh_token = login.json()["refresh_token"]
    target = accounts["buyer_b"]

    suspended = client.post(f"{BASE}/admin/users/{target.id}/suspend", headers=auth("admin"),
                            json={"reason": "chargeback fraud review"})
    assert suspended.status_code == 200, suspended.text
    assert suspended.json()["is_active"] is False
    assert suspended.json()["suspension_reason"] == "chargeback fraud review"

    blocked = client.post(f"{BASE}/auth/login",
                          json={"identifier": accounts["buyer_b"].email, "password": "Demo1234!"})
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "account_inactive"

    revoked = client.post(f"{BASE}/auth/refresh", json={"refresh_token": refresh_token})
    assert revoked.status_code == 401
    assert revoked.json()["error"]["code"] == "refresh_token_reused"

    again = client.post(f"{BASE}/admin/users/{target.id}/suspend", headers=auth("admin"),
                        json={"reason": "duplicate"})
    assert again.status_code == 409

    restored = client.post(f"{BASE}/admin/users/{target.id}/reactivate", headers=auth("admin"))
    assert restored.status_code == 200
    assert restored.json()["is_active"] is True
    assert restored.json()["suspended_at"] is None
    assert client.post(f"{BASE}/auth/login",
                       json={"identifier": accounts["buyer_b"].email, "password": "Demo1234!"}).status_code == 200


def test_manual_verify_updates_account_and_profile(client, auth, db):
    user, profile = _pending_farmer(db)
    response = client.post(f"{BASE}/admin/users/{user.id}/verify", headers=auth("admin"),
                           json={"status": "verified", "note": "ID checked"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["verification_status"] == "verified"
    assert body["is_verified"] is True

    db.expire_all()
    refreshed_profile = db.get(FarmerProfile, profile.id)
    assert refreshed_profile.verification_status == "verified"
    assert refreshed_profile.verified_at is not None


# --------------------------------------------------------------------------- #
# verification queues
# --------------------------------------------------------------------------- #
def test_verification_queue_lists_real_pending_profiles(client, auth, db, accounts):
    user, profile = _pending_farmer(db)
    response = client.get(f"{BASE}/admin/verifications?entity=farmer&status=pending",
                          headers=auth("admin"))
    assert response.status_code == 200, response.text
    body = response.json()
    ids = [item["id"] for item in body["items"]]
    assert profile.id in ids
    picked = next(item for item in body["items"] if item["id"] == profile.id)
    assert picked["entity"] == "farmer"
    assert picked["user_id"] == user.id
    assert picked["status"] == "pending"
    assert body["filters"]["status"] == "pending"

    # The seeded farmers are already verified, so a "verified" queue is non-empty too.
    verified = client.get(f"{BASE}/admin/verifications?entity=farmer&status=verified",
                          headers=auth("admin")).json()
    assert len(verified["items"]) >= 2


def test_verification_decision_persists_and_audits(client, auth, db, accounts):
    buyer_user = _new_user(db, role="retailer", email="pending.buyer@example.ng", phone="+2348099990002")
    profile = BuyerProfile(user_id=buyer_user.id, business_name="Pending Retail", business_type="retailer",
                           state="Kwara", verification_status="pending")
    db.add(profile)
    db.commit()

    response = client.post(f"{BASE}/admin/verifications/buyer/{profile.id}", headers=auth("admin"),
                           json={"status": "verified", "note": "CAC document verified"})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "verified"

    db.expire_all()
    refreshed = db.get(BuyerProfile, profile.id)
    assert refreshed.verification_status == "verified"
    assert refreshed.verified_by is not None
    assert db.get(User, buyer_user.id).is_verified is True

    audit = client.get(f"{BASE}/admin/audit-logs?entity_type=buyer&entity_id={profile.id}",
                       headers=auth("admin")).json()
    assert any(item["action"] == "admin.verification_verified" for item in audit["items"])

    bogus = client.post(f"{BASE}/admin/verifications/unicorn/{profile.id}", headers=auth("admin"),
                        json={"status": "verified"})
    assert bogus.status_code == 422


# --------------------------------------------------------------------------- #
# listing moderation
# --------------------------------------------------------------------------- #
def test_moderation_queue_and_decision_persisted(client, auth, db, accounts):
    listing = _pending_listing(db, accounts["farmer_amina"].id)
    queue = client.get(f"{BASE}/admin/listings", headers=auth("admin"))
    assert queue.status_code == 200, queue.text
    assert listing.id in [item["id"] for item in queue.json()["items"]]

    decision = client.post(f"{BASE}/admin/listings/{listing.id}/moderate", headers=auth("admin"),
                           json={"decision": "reject", "note": "blurred photos"})
    assert decision.status_code == 200, decision.text
    assert decision.json()["status"] == "rejected"
    assert decision.json()["decision"] == "reject"

    db.expire_all()
    refreshed = db.get(ProduceListing, listing.id)
    assert refreshed.status == "rejected"
    assert refreshed.moderation_note == "blurred photos"

    approve = client.post(f"{BASE}/admin/listings/{listing.id}/moderate", headers=auth("admin"),
                          json={"decision": "approve"})
    assert approve.status_code == 200
    db.expire_all()
    assert db.get(ProduceListing, listing.id).status == "active"


# --------------------------------------------------------------------------- #
# transactions, health, config, audit, tickets, usage
# --------------------------------------------------------------------------- #
def test_transactions_join_order_payment_delivery(client, auth, db, accounts):
    order, payment, delivery = _transaction_rows(db, accounts)
    response = client.get(f"{BASE}/admin/transactions?status=completed", headers=auth("admin"))
    assert response.status_code == 200, response.text
    body = response.json()
    row = next(item for item in body["items"] if item["order_id"] == order.id)
    assert row["order_number"] == "ORD-TEST-0001"
    assert row["payment"]["id"] == payment.id
    assert row["payment"]["status"] == "paid"
    assert row["delivery"]["id"] == delivery.id
    assert row["delivery"]["cost"] == 45000.0
    assert row["total_amount"] == pytest.approx(228375.0)
    assert body["totals"]["gross_value"] >= 228375.0


def test_platform_health_reports_db_counts_and_runtime_modes(client, auth):
    response = client.get(f"{BASE}/admin/health", headers=auth("admin"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["counts"]["users"] == 9
    assert set(body["runtime_modes"]) >= {"llm", "payments", "whatsapp", "storage", "queue"}
    assert body["runtime_modes"]["payments"] == "sandbox_demo"


def test_config_roundtrip_is_persisted_and_typed(client, auth, db, accounts):
    payload = {"value": {"enabled": True, "threshold": 42}, "description": "Rollout flag"}
    put = client.put(f"{BASE}/admin/config/admin.feature_flag", headers=auth("admin"), json=payload)
    assert put.status_code == 200, put.text
    body = put.json()
    assert body["key"] == "admin.feature_flag"
    assert body["value"] == {"enabled": True, "threshold": 42}
    assert body["type"] == "object"
    assert body["description"] == "Rollout flag"
    assert body["updated_by"] == accounts["admin"].id

    listing = client.get(f"{BASE}/admin/config", headers=auth("admin")).json()
    keys = {item["key"]: item for item in listing["items"]}
    assert keys["admin.feature_flag"]["value"] == {"enabled": True, "threshold": 42}
    assert keys["admin.feature_flag"]["type"] == "object"
    assert keys["platform_fee_rate"]["type"] == "number"

    scalar = client.put(f"{BASE}/admin/config/max_radius", headers=auth("admin"), json={"value": 250})
    assert scalar.json()["type"] == "number"


def test_audit_query_finds_recorded_mutation(client, auth, accounts):
    target = accounts["farmer_amina"]
    # create a live refresh token so suspension has a session to revoke
    assert client.post(f"{BASE}/auth/login",
                       json={"identifier": target.email, "password": "Demo1234!"}).status_code == 200
    client.post(f"{BASE}/admin/users/{target.id}/suspend", headers=auth("admin"),
                json={"reason": "audit trail probe"})
    response = client.get(f"{BASE}/admin/audit-logs?action=user_suspended", headers=auth("admin"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["meta"]["total"] >= 1
    entry = body["items"][0]
    assert entry["action"] == "admin.user_suspended"
    assert entry["entity_id"] == target.id
    assert entry["actor_id"] == accounts["admin"].id
    assert entry["after"]["reason"] == "audit trail probe"
    assert entry["after"]["sessions_revoked"] >= 1

    narrowed = client.get(f"{BASE}/admin/audit-logs?entity_type=user&entity_id={target.id}",
                          headers=auth("admin")).json()
    assert all(item["entity_id"] == target.id for item in narrowed["items"])


def test_support_ticket_lifecycle(client, auth, db, accounts):
    created = client.post(f"{BASE}/admin/support-tickets", headers=auth("farmer_amina"),
                          json={"subject": "Payment not reflected", "body": "Order ORD-DEMO never settled",
                                "category": "payments", "priority": "high"})
    assert created.status_code == 201, created.text
    ticket_id = created.json()["id"]
    assert created.json()["status"] == "open"

    listed = client.get(f"{BASE}/admin/support-tickets?status=open", headers=auth("support")).json()
    assert ticket_id in [item["id"] for item in listed["items"]]

    in_progress = client.patch(f"{BASE}/admin/support-tickets/{ticket_id}", headers=auth("support"),
                               json={"status": "in_progress", "assigned_to": accounts["support"].id})
    assert in_progress.status_code == 200, in_progress.text
    assert in_progress.json()["status"] == "in_progress"

    needs_resolution = client.patch(f"{BASE}/admin/support-tickets/{ticket_id}", headers=auth("support"),
                                    json={"status": "resolved"})
    assert needs_resolution.status_code == 422
    assert needs_resolution.json()["error"]["code"] == "resolution_required"

    resolved = client.patch(f"{BASE}/admin/support-tickets/{ticket_id}", headers=auth("support"),
                            json={"status": "resolved", "resolution": "Payment reconciled manually"})
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"

    closed = client.patch(f"{BASE}/admin/support-tickets/{ticket_id}", headers=auth("support"),
                          json={"status": "closed"})
    assert closed.json()["status"] == "closed"

    reopen_invalid = client.patch(f"{BASE}/admin/support-tickets/{ticket_id}", headers=auth("support"),
                                  json={"status": "in_progress"})
    assert reopen_invalid.status_code == 409
    assert reopen_invalid.json()["error"]["code"] == "invalid_ticket_transition"

    db.expire_all()
    stored = db.get(SupportTicket, ticket_id)
    assert stored.status == "closed"
    assert stored.resolution == "Payment reconciled manually"


def test_usage_analytics_has_daily_series_and_totals(client, auth):
    response = client.get(f"{BASE}/admin/usage?days=7", headers=auth("admin"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body["daily"]) >= {"orders_created", "listings_created", "users_registered",
                                  "agent_executions", "registrations"}
    assert len(body["daily"]["registrations"]) == 7
    assert body["totals"]["users_total"] == 9
    assert "active_users_logged_in_period" in body["totals"]
    assert "agent_executions" in body["sources"]
