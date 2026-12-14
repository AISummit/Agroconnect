"""Storage: provider registry and atomic capacity reservation (no overbooking)."""
from __future__ import annotations

from datetime import date

from sqlalchemy import select

from app.models import AuditLog, Order, StorageProvider
from app.services.ids import business_reference

API = "/api/v1"


def _seeded_provider(db) -> StorageProvider:
    return db.execute(select(StorageProvider).where(StorageProvider.name == "Ilorin Cold Chain Hub")).scalar_one()


def _make_order(db, *, buyer, farmer, quantity_kg=1000.0):
    order = Order(
        order_number=business_reference("order"),
        buyer_id=buyer.id,
        farmer_id=farmer.id,
        crop_name="tomato",
        quantity=quantity_kg,
        unit="kg",
        quantity_kg=quantity_kg,
        unit_price=500.0,
        subtotal=quantity_kg * 500.0,
        total_amount=quantity_kg * 500.0,
        status="paid",
        delivery_address="Mandate Market, Ilorin",
        delivery_latitude=8.4966,
        delivery_longitude=4.5421,
        required_by=date.today(),
    )
    db.add(order)
    db.commit()
    db.refresh(order)
    return order


def test_provider_create_and_public_listing(client, db, auth, accounts):
    created = client.post(f"{API}/storage/providers", headers=auth("storage"),
                          json={"name": "Offa Grain Silo", "state": "Kwara", "lga": "Offa",
                                "capacity_kg": 12000, "temperature_controlled": False,
                                "price_per_kg_day": 4.5})
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["capacity_kg"] == 12000.0
    assert body["available_capacity_kg"] == 12000.0
    assert body["user_id"] == accounts["storage"].id
    assert body["verified"] is False

    forbidden = client.post(f"{API}/storage/providers", headers=auth("buyer_a"),
                            json={"name": "Backyard Store", "capacity_kg": 100})
    assert forbidden.status_code == 403

    # Discovery list is public (no Authorization header).
    public = client.get(f"{API}/storage/providers", params={"state": "Kwara"})
    assert public.status_code == 200, public.text
    names = [row["name"] for row in public.json()["items"]]
    assert "Offa Grain Silo" in names and "Ilorin Cold Chain Hub" in names

    cold = client.get(f"{API}/storage/providers", params={"temperature_controlled": True})
    assert [row["name"] for row in cold.json()["items"]] == ["Ilorin Cold Chain Hub"]

    big = client.get(f"{API}/storage/providers", params={"min_capacity_kg": 15000})
    assert [row["name"] for row in big.json()["items"]] == ["Ilorin Cold Chain Hub"]

    detail = client.get(f"{API}/storage/providers/{body['id']}")
    assert detail.status_code == 200
    assert detail.json()["name"] == "Offa Grain Silo"


def test_reserve_capacity_decrements_available(client, db, auth, accounts):
    provider = _seeded_provider(db)
    order = _make_order(db, buyer=accounts["buyer_a"], farmer=accounts["farmer_amina"], quantity_kg=2000)

    reserved = client.post(f"{API}/storage/providers/{provider.id}/reserve", headers=auth("buyer_a"),
                           json={"quantity_kg": 4000, "days": 5, "order_id": order.id})
    assert reserved.status_code == 200, reserved.text
    body = reserved.json()
    assert body["quantity_kg"] == 4000.0
    assert body["days"] == 5
    assert body["cost_ngn"] == round(4000 * 5 * 12.5, 2)
    assert body["provider"]["available_capacity_kg"] == 14000.0
    assert body["provider"]["capacity_kg"] == 45000.0
    assert body["reservation_id"]
    assert body["is_estimate"] is False

    db.expire_all()
    refreshed = db.get(StorageProvider, provider.id)
    assert float(refreshed.available_capacity_kg) == 14000.0
    audit = db.get(AuditLog, body["reservation_id"])
    assert audit.action == "storage.capacity_reserved"
    assert audit.after["quantity_kg"] == 4000.0

    # A reservation for another buyer's order is not allowed.
    other_order = _make_order(db, buyer=accounts["buyer_b"], farmer=accounts["farmer_amina"])
    denied = client.post(f"{API}/storage/providers/{provider.id}/reserve", headers=auth("buyer_a"),
                         json={"quantity_kg": 100, "order_id": other_order.id})
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "order_not_visible"


def test_storage_overbooking_is_rejected_with_409(client, db, auth, accounts):
    provider = _seeded_provider(db)  # 18000 kg available

    first = client.post(f"{API}/storage/providers/{provider.id}/reserve", headers=auth("buyer_a"),
                        json={"quantity_kg": 10000, "days": 2})
    assert first.status_code == 200, first.text
    assert first.json()["provider"]["available_capacity_kg"] == 8000.0

    over = client.post(f"{API}/storage/providers/{provider.id}/reserve", headers=auth("buyer_b"),
                       json={"quantity_kg": 9000, "days": 2})
    assert over.status_code == 409, over.text
    error = over.json()["error"]
    assert error["code"] == "insufficient_storage_capacity"
    assert error["details"] == {"requested_kg": 9000.0, "available_kg": 8000.0}

    db.expire_all()
    refreshed = db.get(StorageProvider, provider.id)
    assert float(refreshed.available_capacity_kg) == 8000.0

    # Exactly filling the remaining capacity succeeds and closes the facility.
    exact = client.post(f"{API}/storage/providers/{provider.id}/reserve", headers=auth("buyer_b"),
                        json={"quantity_kg": 8000, "days": 1})
    assert exact.status_code == 200, exact.text
    assert exact.json()["provider"]["available_capacity_kg"] == 0.0

    empty = client.post(f"{API}/storage/providers/{provider.id}/reserve", headers=auth("buyer_b"),
                        json={"quantity_kg": 1, "days": 1})
    assert empty.status_code == 409

    validation = client.post(f"{API}/storage/providers/{provider.id}/reserve", headers=auth("buyer_b"),
                             json={"quantity_kg": 0, "days": 1})
    assert validation.status_code == 422
