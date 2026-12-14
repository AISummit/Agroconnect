"""Market intelligence + forecasting tests.

Everything asserted here is derived from persisted rows: observations carry
source/observed_at/confidence, recommendations are built from observed prices,
and forecasts disclose their fallback when there is not enough history.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.models import Crop, Forecast, MarketPriceObservation, ModelRegistry


def _crop(db, name: str = "tomato") -> Crop:
    return db.execute(select(Crop).where(Crop.name == name)).scalar_one()


def _seed_daily_observations(db, crop: Crop, *, days: int = 14, base: float = 880.0) -> None:
    now = datetime.now(timezone.utc)
    for index in range(days):
        db.add(MarketPriceObservation(
            crop_id=crop.id,
            crop_name=crop.name,
            market_name="Unit Test Market",
            state="Kwara",
            lga="Asa",
            unit="kg",
            price_per_unit=round(base + index * 6.5, 2),
            currency="NGN",
            source="unit-test field survey",
            observed_at=now - timedelta(days=days - index, hours=2),
            confidence=0.82,
            is_demo=False,
            verified=True,
        ))
    # Commit, not flush: the fixtures' ``db`` session holds its own connection,
    # and the API under test reads through a different one. A flush leaves the
    # write transaction (and SQLite's writer lock) open, which both hides these
    # rows from the request and blocks the request's own writes.
    db.commit()


def test_market_prices_carry_provenance(client, db, auth):
    crop = _crop(db)
    response = client.get(f"/api/v1/market/prices?crop_id={crop.id}", headers=auth("buyer_a"))
    assert response.status_code == 200, response.text
    body = response.json()
    items = body["items"]
    assert len(items) >= 3
    for item in items:
        assert item["source"]
        assert item["observed_at"]
        assert 0.0 <= float(item["confidence"]) <= 1.0
        assert isinstance(item["stale"], bool)
        assert item["unit"] and item["price_per_unit"] > 0
        assert item["price_per_kg"] and item["price_per_kg"] > 0
        assert "is_demo" in item
    assert body["meta"]["total"] == len(items)


def test_observation_write_requires_staff_and_validates_payload(client, db, accounts, auth):
    crop = _crop(db)
    observed_at = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    payload = {
        "crop_id": crop.id, "market_name": "Offa Market", "state": "Kwara", "lga": "Offa",
        "unit": "kg", "price_per_unit": 905.5, "source": "extension officer visit",
        "observed_at": observed_at, "confidence": 0.77, "verified": True,
    }

    created = client.post("/api/v1/market/prices", json=payload, headers=auth("admin"))
    assert created.status_code == 201, created.text
    row = created.json()
    assert row["source"] == "extension officer visit"
    assert row["verified"] is True
    # The demo seed already has "Offa Market" rows (tomato/crate, okra/basket), so
    # the write must be judged by the row it created: exactly one persisted row
    # carries this observation's source, and it is the row that was returned.
    db.rollback()  # end the fixture session's read transaction to see the commit
    stored = db.execute(
        select(func.count()).select_from(MarketPriceObservation)
        .where(MarketPriceObservation.source == "extension officer visit")
    ).scalar_one()
    assert stored == 1
    persisted = db.get(MarketPriceObservation, row["id"])
    assert persisted is not None and persisted.market_name == "Offa Market"
    assert persisted.unit == "kg" and persisted.verified is True

    # buyers cannot write observations (market:write is staff/agent only)
    assert client.post("/api/v1/market/prices", json=payload, headers=auth("buyer_a")).status_code == 403

    # source and observed_at are mandatory; the unit must exist
    missing_source = {key: value for key, value in payload.items() if key != "source"}
    assert client.post("/api/v1/market/prices", json=missing_source, headers=auth("admin")).status_code == 422
    missing_observed = {key: value for key, value in payload.items() if key != "observed_at"}
    assert client.post("/api/v1/market/prices", json=missing_observed, headers=auth("admin")).status_code == 422
    bad_unit = {**payload, "unit": "spaceship"}
    assert client.post("/api/v1/market/prices", json=bad_unit, headers=auth("admin")).status_code in {400, 422}


def test_compare_and_recommendation_use_observed_prices(client, db, auth):
    crop = _crop(db)
    compare = client.get(f"/api/v1/market/compare?crop_id={crop.id}", headers=auth("buyer_a"))
    assert compare.status_code == 200, compare.text
    comparison = compare.json()
    assert comparison["crop_name"] == "tomato"
    assert comparison["markets"], "markets must be listed from observations"
    assert comparison["sample_size"] >= 1
    assert comparison["best_market"] is not None
    assert comparison["provenance"]

    grade_a = client.get(
        f"/api/v1/market/recommendation?crop_id={crop.id}&grade=A&quantity_kg=4000",
        headers=auth("buyer_a"),
    )
    assert grade_a.status_code == 200, grade_a.text
    body_a = grade_a.json()
    assert body_a["sample_size"] >= 1
    assert body_a["recommended_price_per_unit"] > 0
    assert body_a["range"]["low"] <= body_a["recommended_price_per_unit"] <= body_a["range"]["high"]
    assert body_a["provenance"]
    assert body_a["latest_observed_at"]
    assert body_a["verification"] in {"verified_observation", "unverified_observation"}

    grade_c = client.get(
        f"/api/v1/market/recommendation?crop_id={crop.id}&grade=C&quantity_kg=4000",
        headers=auth("buyer_a"),
    )
    assert grade_c.status_code == 200
    assert grade_c.json()["recommended_price_per_unit"] < body_a["recommended_price_per_unit"]

    # an unknown grade is rejected
    assert client.get(
        f"/api/v1/market/recommendation?crop_id={crop.id}&grade=Z", headers=auth("buyer_a"),
    ).status_code in {400, 422}


def test_no_observation_means_no_invented_price(client, db, auth):
    crop = _crop(db, "onion")
    db.query(MarketPriceObservation).filter(MarketPriceObservation.crop_id == crop.id).delete()
    db.commit()  # release the writer lock before the request uses its own session
    response = client.get(
        f"/api/v1/market/recommendation?crop_id={crop.id}", headers=auth("buyer_a"),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body.get("recommended_price_per_unit") is None
    assert body.get("sample_size") == 0
    assert body.get("verification") == "no_observation"
    assert body.get("is_estimate") is True


def test_trend_reports_slope_and_r_squared_with_history(client, db, auth):
    crop = _crop(db)
    db.query(MarketPriceObservation).filter(MarketPriceObservation.crop_id == crop.id).delete()
    db.commit()
    _seed_daily_observations(db, crop, days=10)
    response = client.get(f"/api/v1/market/prices/{crop.id}/trend?days=30", headers=auth("buyer_a"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["point_count"] >= 5
    assert len(body["points"]) == body["point_count"]
    assert body["slope_per_day"] is not None
    assert body["r2"] is not None
    assert body["direction"] in {"rising", "falling", "flat"}
    assert body["slope_per_day"] > 0  # the seeded series rises
    assert body["provenance"]


def test_source_registry_and_staleness_report(client, db, auth):
    sources = client.get("/api/v1/market/sources", headers=auth("buyer_a"))
    assert sources.status_code == 200
    entries = sources.json()
    assert isinstance(entries, list) and entries
    assert entries[0]["source"]
    assert entries[0]["observations"] >= 1

    staleness = client.get("/api/v1/market/staleness", headers=auth("buyer_a"))
    assert staleness.status_code == 200
    body = staleness.json()
    assert body["total_observations"] == body["fresh_observations"] + body["stale_observations"]
    assert body["policy_hours"] >= 1
    assert body["disclosure"] or body["sources"]


def test_forecast_falls_back_honestly_when_history_is_thin(client, db, auth):
    crop = _crop(db)
    response = client.post(
        "/api/v1/forecast/run",
        json={"kind": "price", "crop_id": crop.id, "horizon_days": 7},
        headers=auth("admin"),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["model_name"] and body["model_version"]
    assert body["metrics"]["train_rows"] < body["metrics"]["minimum_rows_for_training"]
    assert body["is_estimate"] is True
    assert "rule" in (body["method"] or "").lower() or "baseline" in (body["method"] or "").lower()
    assert body["value"] > 0
    assert body["lower_bound"] <= body["value"] <= body["upper_bound"]
    assert body["confidence_interval"]["level"] == 0.8
    assert body["caveats"], "an estimate must disclose its basis"

    registry = client.get("/api/v1/forecast/models", headers=auth("admin"))
    assert registry.status_code == 200
    entries = registry.json()
    assert any(entry["name"] == body["model_name"] for entry in entries)
    stored = db.execute(select(func.count()).select_from(Forecast)).scalar_one()
    assert stored == 1


def test_forecast_trains_sklearn_when_enough_rows_exist(client, db, auth):
    crop = _crop(db)
    db.query(MarketPriceObservation).filter(MarketPriceObservation.crop_id == crop.id).delete()
    db.commit()
    _seed_daily_observations(db, crop, days=16)
    response = client.post(
        "/api/v1/forecast/run",
        json={"kind": "price", "crop_id": crop.id, "horizon_days": 5},
        headers=auth("admin"),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["is_estimate"] is False
    assert body["metrics"]["train_rows"] >= body["metrics"]["minimum_rows_for_training"]
    assert body["metrics"]["mae"] is not None
    assert body["metrics"]["r2"] is not None
    assert "rule" not in (body["method"] or "").lower()

    models = client.get("/api/v1/forecast/models", headers=auth("admin")).json()
    trained = [entry for entry in models if entry["name"] == body["model_name"]]
    assert trained and trained[0]["algorithm"] in {"linear_regression", "ridge", "xgboost"}
    assert trained[0]["metrics"]["mae"] is not None


def test_train_endpoint_registers_a_model_version(client, db, auth):
    crop = _crop(db)
    response = client.post(
        "/api/v1/forecast/train",
        json={"kind": "supply", "crop_id": crop.id},
        headers=auth("admin"),
    )
    assert response.status_code in {200, 201}, response.text
    body = response.json()
    assert body["registry_id"] and body["name"].startswith("supply:")
    assert body["version"]
    assert body["metrics"]
    assert body["minimum_rows_for_training"] >= 1
    stored = db.execute(select(func.count()).select_from(ModelRegistry)).scalar_one()
    assert stored >= 1


def test_forecasting_requires_the_run_permission(client, db, auth):
    crop = _crop(db)
    assert client.post(
        "/api/v1/forecast/run",
        json={"kind": "demand", "crop_id": crop.id, "horizon_days": 7},
        headers=auth("buyer_a"),
    ).status_code == 403


def test_trend_reports_flat_for_a_sideways_observed_series(client, db, auth):
    """A constant observed series is 'flat' (the contract's word), with no R².

    Guards the direction vocabulary: ``rising``/``falling``/``flat`` are the only
    values a client can receive for a fitted trend, and a series with no variance
    must not report a fabricated goodness-of-fit.
    """
    crop = _crop(db)
    db.query(MarketPriceObservation).filter(MarketPriceObservation.crop_id == crop.id).delete()
    db.commit()
    now = datetime.now(timezone.utc)
    for index in range(6):
        db.add(MarketPriceObservation(
            crop_id=crop.id, crop_name=crop.name, market_name="Unit Test Market",
            state="Kwara", lga="Asa", unit="kg", price_per_unit=900.0, currency="NGN",
            source="unit-test field survey", observed_at=now - timedelta(days=6 - index, hours=2),
            confidence=0.82, is_demo=False, verified=True,
        ))
    db.commit()

    response = client.get(
        f"/api/v1/market/prices/{crop.id}/trend?days=30", headers=auth("buyer_a"),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["point_count"] == 6
    assert body["slope_per_day"] == 0.0
    assert body["direction"] == "flat"
    assert body["r2"] is None, "a constant series has no variance to explain"
    assert body["provenance"]["sample_size"] == 6
