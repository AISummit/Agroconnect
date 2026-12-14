"""Food-loss engine tests: perishability, urgency, recommendations, alerts, rescue."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select

from app.models import (
    Crop,
    DemandRequest,
    ImpactRecord,
    MarketPriceObservation,
    Match,
    Notification,
    Order,
    PlatformConfig,
    ProduceListing,
    StorageProvider,
)
from app.services import foodloss as fl
from app.services import units as unit_service

BASE = "/api/v1"


def _listing(db, farmer, crop, *, reference: str, quantity: float, unit: str, unit_price: float,
             days_ahead: int = 2, harvest_days_ago: int = 0, description: str = "",
             status: str = "active") -> ProduceListing:
    factor, _ = unit_service.kg_per_unit(db, unit, crop.id, crop.name)
    now = datetime.now(timezone.utc)
    listing = ProduceListing(
        reference=reference, farmer_id=farmer.id, crop_id=crop.id, crop_name=crop.name,
        quantity=quantity, unit=unit, quantity_kg=round(quantity * factor, 3), quantity_reserved=0,
        unit_price=unit_price, currency="NGN",
        harvest_date=date.today() - timedelta(days=harvest_days_ago),
        expires_at=now + timedelta(days=days_ahead),
        available_until=(now + timedelta(days=days_ahead)).date(),
        status=status, description=description, state="Kwara", lga="Asa", is_demo=True,
    )
    db.add(listing)
    db.commit()
    return listing


def test_seeded_tomato_listing_is_urgent_with_real_crop_profile(client, auth):
    response = client.get(f"{BASE}/food-loss/urgency/LST-DEMO200", headers=auth("farmer_amina"))
    assert response.status_code == 200, response.text
    body = response.json()
    urgency = body["urgency"]
    perish = body["perishability"]

    assert body["crop_name"] == "tomato"
    assert perish["perishability_hours"] == 96.0  # crops.perishability_hours for tomato (seed)
    assert perish["profile_source"] == "crop record"
    assert 47.0 <= perish["remaining_usable_hours"] <= 48.0
    assert urgency["class"] in {"urgent", "critical"}
    assert 55.0 <= urgency["score"] <= 100.0
    assert "time_pressure" in urgency["formula"] and "consumed_fraction" in urgency["formula"]
    factors = {factor["factor"]: factor for factor in urgency["contributing_factors"]}
    assert set(factors) == {
        "remaining_usable_hours", "consumed_shelf_life",
        "handling_condition", "transit_and_matching_window",
    }
    assert factors["remaining_usable_hours"]["weight"] == fl.TIME_PRESSURE_WEIGHT
    assert factors["consumed_shelf_life"]["weight"] == fl.CONSUMED_WEIGHT
    assert round(factors["remaining_usable_hours"]["contribution"]
                 + factors["consumed_shelf_life"]["contribution"], 2) == urgency["score"]


def test_remaining_hours_maths_handling_rules_and_expired_window(client, db, accounts):
    now = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)
    tomato = db.execute(select(Crop).where(Crop.name == "tomato")).scalar_one()
    farmer = accounts["farmer_amina"]

    fresh = ProduceListing(
        reference="TST-FRESH", farmer_id=farmer.id, crop_id=tomato.id, crop_name="tomato",
        quantity=10, unit="crate", quantity_kg=200, unit_price=18000, status="active",
        harvest_date=date(2026, 1, 1), expires_at=datetime(2026, 1, 10, tzinfo=timezone.utc),
        available_until=date(2026, 1, 9), state="Kwara", lga="Asa",
    )
    expired = ProduceListing(
        reference="TST-EXPIRED", farmer_id=farmer.id, crop_id=tomato.id, crop_name="tomato",
        quantity=10, unit="crate", quantity_kg=200, unit_price=18000, status="active",
        harvest_date=date(2026, 1, 1), expires_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
        state="Kwara", lga="Asa",
    )
    db.add_all([fresh, expired])
    db.commit()

    profile = fl.perishability_profile(db, fresh, now=now)
    # usable window = min(expiry, available_until end-of-day, harvest + 96h) = 2026-01-05T00:00Z
    assert profile["perishability_hours"] == 96.0
    assert profile["remaining_usable_hours"] == 60.0
    assert profile["consumed_fraction"] == 0.375
    assert profile["handling_condition"] == "ambient"
    assert profile["handling_multiplier"] == 1.0

    expired_profile = fl.perishability_profile(db, expired, now=now)
    assert expired_profile["remaining_usable_hours"] == -12.0
    assert expired_profile["consumed_fraction"] == 1.0
    level, reasons = fl._urgency_class(100.0, remaining_hours=-12.0, transit_hours=1.0)
    assert level == "critical" and reasons

    # Database configuration: per-crop override plus a cold-storage handling multiplier.
    db.add(PlatformConfig(
        key="perishability_rules",
        value={
            "crops": {"tomato": {"perishability_hours": 24}},
            "handling": {"cold_storage": 2.0, "ambient": 1.0},
            "default_handling": "ambient",
        },
        description="Test perishability configuration",
    ))
    db.commit()
    cold = dict(
        reference="TST-COLD", farmer_id=farmer.id, crop_id=tomato.id, crop_name="tomato",
        quantity=10, unit="crate", quantity_kg=200, unit_price=18000, status="active",
        harvest_date=date(2026, 1, 1), expires_at=datetime(2026, 1, 10, tzinfo=timezone.utc),
        state="Kwara", lga="Asa", description="Held in cold storage since harvest",
    )
    cold_listing = ProduceListing(**cold)
    db.add(cold_listing)
    db.commit()

    configured = fl.perishability_profile(db, cold_listing, now=now)
    assert configured["base_perishability_hours"] == 24.0
    assert configured["handling_condition"] == "cold_storage"
    assert configured["handling_multiplier"] == 2.0
    assert configured["perishability_hours"] == 48.0
    assert "platform_config:perishability_rules" in configured["profile_source"]
    # anchor 2026-01-01T00:00Z + 48h = 2026-01-03T00:00Z -> 12h remaining at 2026-01-02T12:00Z
    assert configured["remaining_usable_hours"] == 12.0


def test_recommendations_come_only_from_real_rows(client, db, auth, accounts):
    listing = db.execute(
        select(ProduceListing).where(ProduceListing.reference == "LST-DEMO200")
    ).scalar_one()
    demand_a = db.execute(
        select(DemandRequest).where(DemandRequest.reference == "DMD-DEMOA100")
    ).scalar_one()
    db.add(Match(listing_id=listing.id, demand_id=demand_a.id, score=0.77, distance_km=26.9,
                 breakdown={"components": {}, "weights": {}},
                 explanation="Seeded match used by the food-loss recommendations test",
                 status="proposed", created_by="agent"))
    db.commit()

    response = client.get(f"{BASE}/food-loss/urgency/LST-DEMO200", headers=auth("farmer_amina"))
    assert response.status_code == 200, response.text
    body = response.json()

    providers = {row.id: row for row in db.execute(select(StorageProvider)).scalars().all()}
    storage = body["storage_recommendations"]
    assert storage, "expected storage providers from the database"
    for item in storage:
        assert item["provider_id"] in providers
        provider = providers[item["provider_id"]]
        assert item["available_capacity_kg"] == float(provider.available_capacity_kg)
        assert item["temperature_controlled"] == bool(provider.temperature_controlled)
    top = storage[0]
    assert top["name"] == "Ilorin Cold Chain Hub"
    assert top["temperature_controlled"] is True
    assert top["available_capacity_kg"] == 18000.0
    assert top["capacity_sufficient"] is True
    assert top["estimated_cost_ngn"] == round(12.5 * 4000.0 * 2.0, 2)

    buyers = body["urgent_buyers"]
    assert {buyer["reference"] for buyer in buyers} >= {"DMD-DEMOA100", "DMD-DEMOB100"}
    assert buyers[0]["reference"] == "DMD-DEMOA100"  # highest persisted match score first
    assert buyers[0]["match_score"] == 0.77
    assert buyers[0]["match_id"] is not None
    assert buyers[0]["basis"].endswith("with a persisted match score")

    observation_markets = {
        row.market_name for row in db.execute(
            select(MarketPriceObservation).where(MarketPriceObservation.crop_id == listing.crop_id)
        ).scalars().all()
    }
    markets = body["alternative_markets"]
    assert markets, "expected market observations for tomato"
    for option in markets:
        assert option["market_name"] in observation_markets
        assert option["observed_at"] and option["source"]
        assert option["basis"].startswith("market price observation row only")


def test_alert_run_persists_and_dedupes(client, db, auth, accounts):
    first = client.post(f"{BASE}/food-loss/alerts/run?min_level=watch", headers=auth("support"))
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["evaluated"] >= 4
    assert body["alerted"] >= 1
    assert body["surplus_alerts"] >= 1
    assert body["skipped_duplicates"] == 0
    assert "never count any volume as rescued" in body["note"]
    assert body["alerts"][0]["dedupe_key"].startswith("foodloss:")

    farmer_notes = db.execute(
        select(func.count()).select_from(Notification).where(
            Notification.user_id == accounts["farmer_amina"].id,
            Notification.template == "foodloss.spoilage_risk",
        )
    ).scalar_one()
    buyer_notes = db.execute(
        select(func.count()).select_from(Notification).where(
            Notification.template == "foodloss.surplus_alert"
        )
    ).scalar_one()
    assert farmer_notes >= 1 and buyer_notes >= 1
    total_notes = db.execute(select(func.count()).select_from(Notification)).scalar_one()

    second = client.post(f"{BASE}/food-loss/alerts/run?min_level=watch", headers=auth("support"))
    assert second.status_code == 200, second.text
    again = second.json()
    assert again["alerted"] == 0
    assert again["skipped_duplicates"] >= body["alerted"]
    assert db.execute(select(func.count()).select_from(Notification)).scalar_one() == total_notes

    # min_level=critical should not alert the merely urgent tomato stock.
    strict = client.post(f"{BASE}/food-loss/alerts/run?min_level=critical", headers=auth("support"))
    assert strict.status_code == 200 and strict.json()["alerted"] == 0


def test_rescue_verification_requires_delivery_then_counts_once(client, db, auth, accounts):
    listing = db.execute(
        select(ProduceListing).where(ProduceListing.reference == "LST-DEMO200")
    ).scalar_one()
    order = Order(
        order_number="ORD-RESCUE-1", listing_id=listing.id,
        buyer_id=accounts["buyer_a"].id, farmer_id=accounts["farmer_amina"].id,
        crop_id=listing.crop_id, crop_name="tomato", quantity=25, unit="crate", quantity_kg=500,
        unit_price=18000, subtotal=450000, total_amount=450000, status="paid",
        payment_status="paid", is_demo=True,
    )
    db.add(order)
    db.commit()

    blocked = client.post(f"{BASE}/food-loss/rescue/{order.id}/verify", headers=auth("support"))
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["error"]["code"] == "delivery_not_completed"
    assert db.execute(select(func.count()).select_from(ImpactRecord)).scalar_one() == 0

    # An alert alone must not count as rescued produce.
    client.post(f"{BASE}/food-loss/alerts/run?min_level=stable", headers=auth("support"))
    assert db.execute(select(func.count()).select_from(ImpactRecord)).scalar_one() == 0

    order.status = "delivered"
    order.delivered_at = datetime.now(timezone.utc)
    db.commit()

    verified = client.post(f"{BASE}/food-loss/rescue/{order.id}/verify", headers=auth("support"))
    assert verified.status_code == 200, verified.text
    payload = verified.json()
    assert payload["created"] is True
    assert payload["rescued_kg"] == 500.0
    assert payload["impact_record_id"]
    assert payload["is_estimate"] is False
    assert "delivered" in payload["formula"] and "completed" in payload["formula"]
    assert "ImpactRecord" in payload["formula"]
    records = db.execute(select(ImpactRecord)).scalars().all()
    assert len(records) == 1
    assert records[0].kind == fl.RESCUE_IMPACT_KIND
    assert records[0].verified is True
    assert records[0].meta["order_id"] == order.id

    dashboard = client.get(f"{BASE}/food-loss/dashboard", headers=auth("support"))
    assert dashboard.status_code == 200
    assert dashboard.json()["rescued_kg_verified"] == 500.0

    repeat = client.post(f"{BASE}/food-loss/rescue/{order.id}/verify", headers=auth("support"))
    assert repeat.status_code == 200
    assert repeat.json()["created"] is False
    assert repeat.json()["impact_record_id"] == payload["impact_record_id"]
    assert db.execute(select(func.count()).select_from(ImpactRecord)).scalar_one() == 1

    assert client.get(f"{BASE}/food-loss/rescue/DOES-NOT-EXIST",
                      headers=auth("support")).status_code == 404


def test_dashboard_aggregates_real_counts(client, db, auth):
    # A farmer only sees their own listings: amina owns LST-DEMO200 (tomato) and LST-DEMOPE1 (pepper).
    before = client.get(f"{BASE}/food-loss/dashboard", headers=auth("farmer_amina"))
    assert before.status_code == 200, before.text
    body = before.json()
    assert set(body["by_urgency"]) == {"critical", "urgent", "watch", "stable"}
    assert sum(body["by_urgency"].values()) == body["listings_assessed"] == 2
    assert body["by_state"] == {"Kwara": 2}
    assert body["by_crop"] == {"tomato": 1, "pepper": 1}
    assert body["storage_capacity_available_kg"] == 18000.0
    assert body["currency"] == "NGN"
    assert body["rescued_kg_verified"] == 0.0
    assert body["alerts_sent_today"] == 0

    # Staff see the whole platform, not a single farmer's slice.
    staff = client.get(f"{BASE}/food-loss/dashboard", headers=auth("support"))
    assert staff.status_code == 200
    assert staff.json()["listings_assessed"] == 4
    assert staff.json()["by_crop"] == {"tomato": 1, "pepper": 1, "maize": 1, "onion": 1}

    client.post(f"{BASE}/food-loss/alerts/run?min_level=watch", headers=auth("support"))
    after = client.get(f"{BASE}/food-loss/dashboard", headers=auth("support")).json()
    assert after["alerts_sent_today"] >= 1
    assert after["kg_at_risk"] > 0
    assert after["top_risks"][0]["urgency_class"] in {"urgent", "critical"}
    farmer_after = client.get(f"{BASE}/food-loss/dashboard", headers=auth("farmer_amina")).json()
    assert farmer_after["listings_assessed"] == 2
    assert farmer_after["alerts_sent_today"] >= 1


def test_risk_list_filters_pagination_and_auth(client, auth, accounts):
    staff = client.get(f"{BASE}/food-loss/risks", headers=auth("support"))
    assert staff.status_code == 200, staff.text
    assert staff.json()["meta"]["total"] == 4
    assert len(staff.json()["items"]) == 4
    scores = [item["urgency"]["score"] for item in staff.json()["items"]]
    assert scores == sorted(scores, reverse=True)

    farmer = client.get(f"{BASE}/food-loss/risks", headers=auth("farmer_amina"))
    assert farmer.status_code == 200
    assert farmer.json()["meta"]["total"] == 2
    assert {item["farmer_id"] for item in farmer.json()["items"]} == {accounts["farmer_amina"].id}

    urgent_only = client.get(f"{BASE}/food-loss/risks?min_level=urgent", headers=auth("farmer_amina"))
    assert urgent_only.status_code == 200
    assert urgent_only.json()["meta"]["total"] == 1

    paged = client.get(f"{BASE}/food-loss/risks?page=2&per_page=1", headers=auth("farmer_amina"))
    assert paged.status_code == 200
    assert len(paged.json()["items"]) == 1
    assert paged.json()["meta"]["has_prev"] is True

    assert client.get(f"{BASE}/food-loss/urgency/LST-DEMO200").status_code == 401
    assert client.get(f"{BASE}/food-loss/urgency/NOPE", headers=auth("farmer_amina")).status_code == 404
    # Tunde's maize listing is not visible to Amina.
    other = client.get(f"{BASE}/food-loss/urgency/LST-DEMOMA1", headers=auth("farmer_amina"))
    assert other.status_code == 403
    assert other.json()["error"]["code"] == "listing_not_visible"

