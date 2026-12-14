"""Forecasting tests.

Covers the trained-model path (real sklearn fit with holdout metrics), the
labelled ``baseline_rule`` fallback when history is short, determinism /
artifact reuse, the model registry (versions + metrics), validation and
permission failures, and that predictions are persisted and retrievable.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.ml import features
from app.models import (
    Crop,
    DemandRequest,
    MarketPriceObservation,
    ModelRegistry,
    ProduceListing,
)

API = "/api/v1/forecast"
TRAINED_ALGORITHMS = {"linear_regression", "ridge", "random_forest"}


def _crop(db, name: str) -> Crop:
    return db.execute(select(Crop).where(Crop.name == name)).scalar_one()


def _seed_price_history(db, crop: Crop, days: int = 30, start: float = 1000.0, step: float = 12.0) -> None:
    """One verified observation per day, so the daily series has real history."""
    now = datetime.now(timezone.utc)
    for index in range(days):
        db.add(MarketPriceObservation(
            crop_id=crop.id,
            crop_name=crop.name,
            market_name="Ilorin Mandate Market",
            state="Kwara",
            lga="Ilorin West",
            unit="kg",
            price_per_unit=start + step * index,
            currency="NGN",
            source="Weekly ADP field survey",
            observed_at=now - timedelta(days=days - 1 - index),
            confidence=0.85,
            is_demo=False,
            verified=True,
        ))
    db.commit()


def _seed_supply_and_demand(db, accounts, crop: Crop, days: int = 12) -> None:
    now = datetime.now(timezone.utc)
    for index in range(days):
        day = (now - timedelta(days=days - 1 - index)).date()
        db.add(ProduceListing(
            reference=f"LST-TEST{index:03d}",
            farmer_id=accounts["farmer_amina"].id,
            crop_id=crop.id,
            crop_name=crop.name,
            quantity=1200.0,
            unit="kg",
            quantity_kg=1200.0,
            unit_price=900.0,
            harvest_date=day,
            status="active",
            state="Kwara",
            is_demo=False,
        ))
        db.add(DemandRequest(
            reference=f"DMD-TEST{index:03d}",
            buyer_id=accounts["buyer_a"].id,
            crop_id=crop.id,
            crop_name=crop.name,
            quantity=400.0,
            unit="kg",
            quantity_kg=400.0,
            status="open",
            state="Kwara",
            is_demo=False,
            created_at=now - timedelta(days=days - 1 - index),
        ))
    db.commit()


# --------------------------------------------------------------------------- #
# baseline fallback
# --------------------------------------------------------------------------- #
def test_run_forecast_with_short_history_uses_labelled_baseline(client, auth):
    response = client.post(
        f"{API}/run",
        json={"kind": "price", "crop_name": "okra", "state": "Kwara", "horizon_days": 5},
        headers=auth("admin"),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["method"] == "baseline_rule"
    assert body["is_estimate"] is True
    assert body["metrics"]["method"] == "baseline_rule"
    assert body["metrics"]["minimum_rows_for_training"] == features.MIN_TRAIN_ROWS
    assert body["model_name"] == "price:okra:Kwara"
    assert body["model_version"]
    assert len(body["series"]) == 5
    assert body["confidence"] <= 0.4
    assert body["caveats"] and any("baseline_rule" in caveat for caveat in body["caveats"])

    detail = client.get(f"{API}/{body['id']}", headers=auth("admin"))
    assert detail.status_code == 200
    assert detail.json()["value"] == pytest.approx(body["value"])
    assert detail.json()["method"] == "baseline_rule"
    assert len(detail.json()["series"]) == 5


# --------------------------------------------------------------------------- #
# trained model
# --------------------------------------------------------------------------- #
def test_run_forecast_trains_model_when_history_is_sufficient(client, auth, db):
    _seed_price_history(db, _crop(db, "rice"), days=30)
    response = client.post(
        f"{API}/run",
        json={"kind": "price", "crop_name": "rice", "state": "Kwara", "horizon_days": 7},
        headers=auth("admin"),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["method"] == "trained_model"
    assert body["is_estimate"] is False
    assert body["metrics"]["algorithm"] in TRAINED_ALGORITHMS
    assert body["metrics"]["mae"] is not None
    assert body["metrics"]["rmse"] is not None
    assert body["metrics"]["mape"] is not None
    assert body["metrics"]["holdout_rows"] >= 2
    assert body["metrics"]["rows"] >= 30
    assert body["metrics"]["method"] == "trained_model"
    assert body["confidence"] > 0.3
    assert body["unit"] == "NGN/kg"
    assert body["data_hash"]
    assert body["features"]["model"], "model parameters must be persisted for reproducibility"
    assert body["features"]["training"]["source"].startswith("market_price_observations")

    series = body["series"]
    assert len(series) == 7
    dates = [date.fromisoformat(point["date"]) for point in series]
    assert dates == sorted(dates)
    for point in series:
        assert point["value"] >= 0
        assert point["lower"] <= point["value"] <= point["upper"]
        assert point["is_estimate"] is True
    assert body["confidence_interval"]["lower"] <= body["value"] <= body["confidence_interval"]["upper"]
    assert body["target_date"] == series[-1]["date"]


def test_forecast_is_deterministic_and_reuses_the_artifact(client, auth, db):
    _seed_price_history(db, _crop(db, "sorghum"), days=26)
    request = {"kind": "price", "crop_name": "sorghum", "state": "Kwara", "horizon_days": 4}
    first = client.post(f"{API}/run", json=request, headers=auth("admin")).json()
    second = client.post(f"{API}/run", json=request, headers=auth("admin")).json()

    assert first["value"] == second["value"]
    assert first["series"] == second["series"]
    algorithm = first["metrics"]["algorithm"]
    if algorithm in {"linear_regression", "ridge"}:
        assert second["features"]["loaded_from_artifact"] is True
        assert second["model_version"] == first["model_version"]

    rows = db.execute(
        select(ModelRegistry).where(ModelRegistry.name == first["model_name"])
    ).scalars().all()
    assert len(rows) == 1, "one logical model per (kind, crop, state); retraining upserts"
    assert rows[0].is_active is True


# --------------------------------------------------------------------------- #
# registry + training
# --------------------------------------------------------------------------- #
def test_train_upserts_registry_with_real_metrics(client, auth, db):
    _seed_price_history(db, _crop(db, "soybean"), days=30)
    request = {"kind": "price", "crop_name": "soybean", "state": "Kwara", "horizon_days": 7}
    first = client.post(f"{API}/train", json=request, headers=auth("admin"))
    assert first.status_code == 201, first.text
    result = first.json()
    assert result["trained"] is True
    assert result["method"] == "trained_model"
    assert result["algorithm"] in TRAINED_ALGORITHMS
    assert result["metrics"]["mae"] is not None
    assert result["metrics"]["rmse"] is not None
    assert result["metrics"]["mape"] is not None
    assert result["rows"] >= 30
    assert result["feature_names"]
    assert result["insufficiency"] is None

    registry = client.get(f"{API}/models", params={"name": result["name"]}, headers=auth("admin"))
    assert registry.status_code == 200
    entries = registry.json()
    assert len(entries) == 1
    entry = entries[0]
    assert entry["id"] == result["registry_id"]
    assert entry["trained"] is True
    assert entry["metrics"]["method"] == "trained_model"
    assert entry["metrics"]["mae"] == result["metrics"]["mae"]
    assert entry["feature_names"] == result["feature_names"]
    assert entry["version"] == result["version"]

    second = client.post(f"{API}/train", json=request, headers=auth("admin")).json()
    assert second["registry_id"] == result["registry_id"], "retraining upserts the same row"
    assert second["version"] != result["version"]
    assert len(client.get(f"{API}/models", params={"name": result["name"]},
                          headers=auth("admin")).json()) == 1


def test_train_reports_insufficiency_explicitly(client, auth):
    response = client.post(
        f"{API}/train",
        json={"kind": "price", "crop_name": "pepper", "state": "Kwara"},
        headers=auth("admin"),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["trained"] is False
    assert body["method"] == "baseline_rule"
    assert body["insufficiency"] and "insufficient data" in body["insufficiency"]
    assert body["metrics"]["mae"] is None
    assert body["minimum_rows_for_training"] == features.MIN_TRAIN_ROWS
    assert body["is_estimate"] is True


# --------------------------------------------------------------------------- #
# other kinds
# --------------------------------------------------------------------------- #
def test_surplus_forecast_uses_supply_minus_demand_records(client, auth, db, accounts):
    crop = _crop(db, "rice")
    _seed_supply_and_demand(db, accounts, crop, days=12)
    response = client.post(
        f"{API}/run",
        json={"kind": "surplus", "crop_name": "rice", "state": "Kwara", "horizon_days": 6},
        headers=auth("admin"),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["kind"] == "surplus"
    assert body["unit"] == "kg"
    assert body["method"] == "trained_model"
    assert body["metrics"]["rows"] == 12
    assert "supply - demand" in body["features"]["training"]["source"]
    assert body["features"]["training"]["source_counts"]["listings"] == 12
    assert body["features"]["training"]["source_counts"]["demand_requests"] == 12
    assert len(body["series"]) == 6


# --------------------------------------------------------------------------- #
# persistence, listing, validation, permissions
# --------------------------------------------------------------------------- #
def test_forecast_list_filters_and_detail(client, auth, db):
    _seed_price_history(db, _crop(db, "pepper"), days=20)
    price = client.post(
        f"{API}/run", json={"kind": "price", "crop_name": "pepper", "state": "Kwara"},
        headers=auth("admin"),
    ).json()
    demand = client.post(
        f"{API}/run", json={"kind": "demand", "crop_name": "tomato", "state": "Kwara"},
        headers=auth("admin"),
    ).json()

    listed = client.get(f"{API}", params={"kind": "price"}, headers=auth("admin")).json()
    assert listed["meta"]["total"] >= 1
    assert {item["kind"] for item in listed["items"]} == {"price"}
    ids = {item["id"] for item in listed["items"]}
    assert price["id"] in ids
    assert demand["id"] not in ids

    for forecast in (price, demand):
        detail = client.get(f"{API}/{forecast['id']}", headers=auth("admin"))
        assert detail.status_code == 200
        assert detail.json()["id"] == forecast["id"]
        assert detail.json()["generated_at"]

    missing = client.get(f"{API}/does-not-exist", headers=auth("admin"))
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "forecast_not_found"


def test_forecast_validation_failures(client, auth):
    headers = auth("admin")
    unknown_kind = client.post(
        f"{API}/run", json={"kind": "weather", "crop_name": "tomato"}, headers=headers
    )
    assert unknown_kind.status_code == 422

    bad_horizon = client.post(
        f"{API}/run", json={"kind": "price", "crop_name": "tomato", "horizon_days": 0},
        headers=headers,
    )
    assert bad_horizon.status_code == 422

    no_crop = client.post(f"{API}/run", json={"kind": "price"}, headers=headers)
    assert no_crop.status_code == 422

    unknown_crop = client.post(
        f"{API}/run", json={"kind": "price", "crop_name": "dragonfruit"}, headers=headers
    )
    assert unknown_crop.status_code == 404
    assert unknown_crop.json()["error"]["code"] == "crop_not_found"


def test_forecast_run_requires_permission_and_authentication(client, auth):
    payload = {"kind": "price", "crop_name": "tomato", "state": "Kwara"}
    farmer = client.post(f"{API}/run", json=payload, headers=auth("farmer_amina"))
    assert farmer.status_code == 403
    assert farmer.json()["error"]["code"] == "missing_permission"

    anonymous = client.post(f"{API}/run", json=payload)
    assert anonymous.status_code == 401

    # farmers may read forecasts (forecast:read)
    assert client.get(f"{API}", headers=auth("farmer_amina")).status_code == 200
