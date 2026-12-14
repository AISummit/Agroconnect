"""Buyer profile domain tests: create, ownership, staff read/verify, analytics, validation."""
from __future__ import annotations

from sqlalchemy import select

from app.models import AuditLog, BuyerProfile, Notification, User

API = "/api/v1"


def _fresh(db):
    """End the test session's implicit read transaction so committed API rows are visible."""
    db.rollback()


def test_create_profile_for_another_user_as_staff(client, auth, accounts, db):
    response = client.post(
        f"{API}/buyers",
        headers=auth("admin"),
        json={
            "user_id": accounts["transporter"].id,
            "business_name": "Musa Cold Chain Buyers",
            "business_type": "retailer",
            "state": "Kwara",
            "lga": "Ilorin South",
            "latitude": 8.4167,
            "longitude": 4.5833,
            "monthly_volume_kg": 1200,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["user_id"] == accounts["transporter"].id
    assert body["business_name"] == "Musa Cold Chain Buyers"
    # Profile verification mirrors the account's own verification state at creation.
    assert body["verification_status"] == accounts["transporter"].verification_status
    assert body["user"]["email"] == accounts["transporter"].email

    detail = client.get(f"{API}/buyers/{body['id']}", headers=auth("admin"))
    assert detail.status_code == 200, detail.text
    assert detail.json()["id"] == body["id"]

    _fresh(db)
    audit_row = db.execute(
        select(AuditLog).where(AuditLog.action == "buyer.profile_created", AuditLog.entity_id == body["id"])
    ).scalar_one_or_none()
    assert audit_row is not None and audit_row.actor_id == accounts["admin"].id


def test_buyer_cannot_create_profile_for_another_user(client, auth, accounts):
    response = client.post(
        f"{API}/buyers", headers=auth("buyer_a"),
        json={"user_id": accounts["farmer_amina"].id, "business_name": "Ghost Profile"},
    )
    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "staff_only"

    # A non-buyer account cannot hold a buyer profile of its own either.
    own = client.post(f"{API}/buyers", headers=auth("transporter"), json={"business_name": "Truck Buyers"})
    assert own.status_code == 403, own.text
    assert own.json()["error"]["code"] == "role_not_allowed"


def test_duplicate_profile_is_conflict(client, auth, accounts, db):
    response = client.post(f"{API}/buyers", headers=auth("buyer_a"), json={})
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "buyer_profile_exists"

    _fresh(db)
    profiles = db.execute(select(BuyerProfile).where(BuyerProfile.user_id == accounts["buyer_a"].id)).scalars().all()
    assert len(profiles) == 1


def test_patch_my_profile_only_touches_allowed_fields(client, auth, accounts):
    payload = {
        "credit_terms": "Net 14 days",
        "monthly_volume_kg": 9100,
        "business_name": "Grace Fresh Produce Ltd",
        "verification_status": "pending",  # not an updatable field; must not override staff verification
    }
    response = client.patch(f"{API}/buyers/me", headers=auth("buyer_a"), json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["credit_terms"] == "Net 14 days"
    assert body["monthly_volume_kg"] == 9100
    assert body["business_name"] == "Grace Fresh Produce Ltd"
    assert body["verification_status"] == "verified"

    again = client.get(f"{API}/buyers/me", headers=auth("buyer_a"))
    assert again.status_code == 200
    assert again.json()["credit_terms"] == "Net 14 days"


def test_profile_list_is_owner_scoped_and_staff_sees_all(client, auth, accounts):
    everything = client.get(f"{API}/buyers", headers=auth("admin"))
    assert everything.status_code == 200, everything.text
    payload = everything.json()
    assert payload["meta"]["total"] == 2
    assert {item["business_name"] for item in payload["items"]} == {
        "Grace Fresh Produce", "Kwame Foods & Restaurant",
    }
    assert payload["filters"]["state"] is None

    own = client.get(f"{API}/buyers", headers=auth("buyer_b"))
    assert own.status_code == 200
    own_body = own.json()
    assert own_body["meta"]["total"] == 1
    assert own_body["items"][0]["user_id"] == accounts["buyer_b"].id

    filtered = client.get(f"{API}/buyers?state=Kwara&q=Grace", headers=auth("admin"))
    assert filtered.status_code == 200
    assert filtered.json()["meta"]["total"] == 1


def test_staff_verify_and_non_staff_forbidden(client, auth, accounts, db):
    forbidden = client.post(f"{API}/buyers/{accounts['buyer_a'].id}/verify", headers=auth("buyer_b"),
                            json={"status": "verified"})
    assert forbidden.status_code == 403, forbidden.text
    assert forbidden.json()["error"]["code"] == "missing_permission"

    response = client.post(f"{API}/buyers/{accounts['buyer_a'].id}/verify", headers=auth("admin"),
                           json={"status": "verified", "note": "RC documents checked"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["entity"] == "buyer"
    assert body["verification_status"] == "verified"
    assert body["verified_by"] == accounts["admin"].id
    assert body["verified_at"] is not None

    _fresh(db)
    profile = db.execute(select(BuyerProfile).where(BuyerProfile.user_id == accounts["buyer_a"].id)).scalar_one()
    assert profile.verification_status == "verified"
    user = db.get(User, accounts["buyer_a"].id, populate_existing=True)
    assert user.is_verified is True
    notification = db.execute(
        select(Notification).where(
            Notification.user_id == accounts["buyer_a"].id,
            Notification.template == "buyer.verification",
        )
    ).scalar_one_or_none()
    assert notification is not None


def test_analytics_are_computed_from_demand_rows(client, auth, accounts, db):
    response = client.get(f"{API}/buyers/me/analytics", headers=auth("buyer_a"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["buyer_id"] == accounts["buyer_a"].id
    assert body["demands_total"] == 1
    assert body["open_demands"] == 1
    assert body["demand_quantity_kg"] == 2000.0  # seeded 100 crates x 20 kg
    assert body["fulfilled_quantity_kg"] == 0.0
    assert body["orders_total"] == 0
    assert body["verified"] is True
    assert body["is_estimate"] is False
    assert "open_demands" in body["sources"]

    # Closing the demand changes the aggregate, proving it is queried, not hard-coded.
    demands = client.get(f"{API}/demand/mine", headers=auth("buyer_a")).json()["items"]
    closed = client.post(f"{API}/demand/{demands[0]['id']}/close", headers=auth("buyer_a"),
                         json={"status": "cancelled"})
    assert closed.status_code == 200, closed.text
    after = client.get(f"{API}/buyers/me/analytics", headers=auth("buyer_a")).json()
    assert after["open_demands"] == 0
    assert after["demands_total"] == 1


def test_profile_validation_and_missing_profile(client, auth, accounts):
    bad = client.post(f"{API}/buyers", headers=auth("admin"),
                      json={"user_id": accounts["storage"].id, "latitude": 200})
    assert bad.status_code == 422, bad.text
    assert bad.json()["error"]["code"] == "validation_error"

    bad_volume = client.post(f"{API}/buyers", headers=auth("admin"),
                             json={"user_id": accounts["storage"].id, "monthly_volume_kg": -5})
    assert bad_volume.status_code == 422

    missing = client.get(f"{API}/buyers/me", headers=auth("admin"))
    assert missing.status_code == 404, missing.text
    assert missing.json()["error"]["code"] == "buyer_profile_missing"

    unknown = client.get(f"{API}/buyers/00000000-0000-0000-0000-000000000000", headers=auth("admin"))
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "buyer_not_found"
