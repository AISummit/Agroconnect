"""Market price intelligence tests.

Covers provenance fields on every row, freshness policy arithmetic, filtering,
the observed-only trend series, market comparison maths, recommendation
provenance plus the explicit insufficient-data fallback, source aggregation,
staleness aggregation, staff-only writes and validation failures.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models import Crop, MarketPriceObservation

API = "/api/v1/market"
SEEDED_SOURCE = "Kwara ADP market survey (seeded demo observation)"
REQUIRED_ROW_FIELDS = (
    "crop", "market", "state", "price_naira", "unit", "source",
    "observed_at", "confidence", "is_demo", "age_hours", "stale",
)


def _iso(hours_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()


def _crop(db, name: str) -> Crop:
    return db.execute(select(Crop).where(Crop.name == name)).scalar_one()


def _new_crop(db, name: str) -> Crop:
    crop = Crop(
        name=name, category="vegetable", default_unit="kg", default_shelf_life_days=5,
        perishability_hours=72, grade_scale=["A", "B", "C"], season_months=[1, 12],
    )
    db.add(crop)
    db.commit()
    return crop


def _observation(crop_name: str, market: str, price: float, hours_ago: float, **extra):
    body = {
        "crop_name": crop_name,
        "market": market,
        "state": "Kwara",
        "unit": "crate",
        "price_naira": price,
        "source": "Field survey (test)",
        "observed_at": _iso(hours_ago),
        "confidence": 0.8,
        "verified": True,
    }
    body.update(extra)
    return body


# --------------------------------------------------------------------------- #
# listing + provenance
# --------------------------------------------------------------------------- #
def test_price_rows_expose_provenance_and_freshness(client, auth):
    response = client.get(f"{API}/prices", params={"crop_name": "tomato"}, headers=auth("buyer_a"))
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["meta"]["total"] >= 3
    for row in payload["items"]:
        for field in REQUIRED_ROW_FIELDS:
            assert field in row, field
        assert row["crop"] == "tomato"
        assert row["price_naira"] == row["price_per_unit"]
        assert row["source"] == SEEDED_SOURCE
        assert row["is_demo"] is True
        assert row["age_hours"] >= 0
        # every seeded observation is inside the 72h policy window
        assert row["stale"] is False
        assert row["freshness_policy_hours"] == settings.market_data_max_age_hours
        assert row["provenance"]["source"] == row["source"]
        assert row["provenance"]["observed_at"] == row["observed_at"]


def test_market_read_endpoints_are_public(client):
    """The landing page renders market intelligence before login."""
    for path, params in (
        ("/prices", {"crop_name": "tomato"}),
        ("/compare", {"crop_name": "tomato"}),
        ("/recommendation", {"crop_name": "tomato"}),
        ("/sources", None),
        ("/staleness", None),
    ):
        response = client.get(f"{API}{path}", params=params)
        assert response.status_code == 200, f"{path}: {response.text}"


def test_price_filters_narrow_to_recent_and_matching_rows(client, auth):
    all_rows = client.get(f"{API}/prices", params={"crop_name": "tomato"}, headers=auth("buyer_a")).json()
    recent = client.get(
        f"{API}/prices",
        params={"crop_name": "tomato", "max_age_hours": 10},
        headers=auth("buyer_a"),
    ).json()
    assert recent["meta"]["total"] <= all_rows["meta"]["total"]
    for row in recent["items"]:
        assert row["age_hours"] <= 10
        assert row["requested_window_hours"] == 10
        assert row["stale"] is False, "stale must follow the platform policy, not the query window"

    by_market = client.get(
        f"{API}/prices", params={"crop_name": "tomato", "market": "Offa Market"}, headers=auth("buyer_a")
    ).json()
    assert by_market["items"]
    assert {row["market"] for row in by_market["items"]} == {"Offa Market"}

    by_state = client.get(
        f"{API}/prices", params={"crop_name": "tomato", "state": "Kano"}, headers=auth("buyer_a")
    ).json()
    assert by_state["meta"]["total"] == 0


def test_staff_records_observation_with_provenance(client, auth, db):
    body = _observation("tomato", "Offa Market", 21000, 2, lga="Offa", is_demo=False)
    response = client.post(f"{API}/prices", json=body, headers=auth("admin"))
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["source"] == body["source"]
    assert created["observed_at"].startswith(body["observed_at"][:19])
    assert created["price_naira"] == 21000
    assert created["price_per_kg"] == pytest.approx(21000 / 20.0)
    assert created["stale"] is False
    assert created["is_demo"] is False
    assert created["id"]

    listed = client.get(
        f"{API}/prices", params={"crop_name": "tomato", "market": "Offa Market"}, headers=auth("admin")
    ).json()
    assert created["id"] in {row["id"] for row in listed["items"]}
    assert len(listed["items"]) >= 2

    # persisted, not just echoed
    stored = db.execute(
        select(MarketPriceObservation).where(MarketPriceObservation.id == created["id"])
    ).scalar_one()
    assert stored.source == body["source"]
    assert float(stored.price_per_unit) == 21000


def test_market_write_requires_market_write_permission(client, auth):
    body = _observation("tomato", "Offa Market", 19000, 3)
    farmer = client.post(f"{API}/prices", json=body, headers=auth("farmer_amina"))
    assert farmer.status_code == 403
    assert farmer.json()["error"]["code"] == "missing_permission"
    anonymous = client.post(f"{API}/prices", json=body)
    assert anonymous.status_code == 401


def test_price_insert_validation_failures(client, auth):
    headers = auth("admin")

    future = client.post(
        f"{API}/prices",
        json=_observation("tomato", "Offa Market", 19000, -5),  # 5 hours in the future
        headers=headers,
    )
    assert future.status_code == 422
    assert future.json()["error"]["code"] == "observed_at_in_future"

    unknown_crop = client.post(
        f"{API}/prices", json=_observation("dragonfruit", "Offa Market", 19000, 3), headers=headers
    )
    assert unknown_crop.status_code == 404
    assert unknown_crop.json()["error"]["code"] == "crop_not_found"

    bad_unit = client.post(
        f"{API}/prices", json=_observation("tomato", "Offa Market", 19000, 3, unit="spaceship"),
        headers=headers,
    )
    assert bad_unit.status_code == 422
    assert bad_unit.json()["error"]["code"] == "invalid_unit"

    no_source = client.post(
        f"{API}/prices", json=_observation("tomato", "Offa Market", 19000, 3, source=""),
        headers=headers,
    )
    assert no_source.status_code == 422

    negative = client.post(
        f"{API}/prices", json=_observation("tomato", "Offa Market", -1, 3), headers=headers
    )
    assert negative.status_code == 422

    inverted_range = client.post(
        f"{API}/prices",
        json=_observation("tomato", "Offa Market", 19000, 3, min_price=500, max_price=100),
        headers=headers,
    )
    assert inverted_range.status_code == 422


# --------------------------------------------------------------------------- #
# trend
# --------------------------------------------------------------------------- #
def test_trend_returns_only_observed_points_with_computed_change(client, auth):
    headers = auth("admin")
    for price, hours in ((900, 96), (950, 72), (1000, 48)):
        posted = client.post(
            f"{API}/prices",
            json=_observation("tomato", "Ilorin Mandate Market", price, hours),
            headers=headers,
        )
        assert posted.status_code == 201, posted.text

    crop_id = _crop_id(client, auth, "tomato")
    trend = client.get(f"{API}/prices/{crop_id}/trend", params={"days": 21, "bucket_hours": 24})
    assert trend.status_code == 200, trend.text
    body = trend.json()

    rows = client.get(
        f"{API}/prices", params={"crop_name": "tomato", "per_page": 100}, headers=headers
    ).json()["items"]
    buckets = {
        int(datetime.fromisoformat(row["observed_at"]).timestamp() // 86400) for row in rows
    }
    # every emitted bucket contains at least one observation, and no bucket is invented
    assert body["point_count"] == len(buckets)
    assert sum(point["samples"] for point in body["points"]) == len(rows)
    for point in body["points"]:
        assert point["samples"] >= 1
        assert point["observation_ids"]
        assert point["price_per_kg"] > 0

    first, last = body["points"][0], body["points"][-1]
    assert body["first_observed_price_per_kg"] == first["price_per_kg"]
    assert body["last_observed_price_per_kg"] == last["price_per_kg"]
    assert body["change_naira_per_kg"] == pytest.approx(last["price_per_kg"] - first["price_per_kg"], abs=0.01)
    assert body["change_pct"] == pytest.approx(
        (last["price_per_kg"] - first["price_per_kg"]) / first["price_per_kg"] * 100, abs=0.01
    )
    assert body["provenance"]["sample_size"] == len(rows)
    assert body["provenance"]["observation_ids"]


def test_trend_reports_insufficient_data_without_inventing_points(client, auth):
    crop_id = _crop_id(client, auth, "pepper")
    body = client.get(f"{API}/prices/{crop_id}/trend", params={"days": 30}).json()
    assert body["point_count"] == 1
    assert len(body["points"]) == 1
    assert body["slope_per_day"] is None
    assert body["direction"] == "insufficient_data"
    assert body["change_naira_per_kg"] is None
    assert "no points are interpolated" in body["notes"].lower()


def _crop_id(client, auth, crop_name: str) -> str:
    rows = client.get(
        f"{API}/prices", params={"crop_name": crop_name}, headers=auth("buyer_a")
    ).json()["items"]
    assert rows, f"no observations seeded for {crop_name}"
    return rows[0]["crop_id"]


# --------------------------------------------------------------------------- #
# comparison
# --------------------------------------------------------------------------- #
def test_compare_ranks_markets_and_computes_spread(client, auth):
    body = client.get(f"{API}/compare", params={"crop_name": "tomato", "state": "Kwara"}).json()
    assert body["market_count"] == 3
    medians = [row["median_price_per_kg"] for row in body["markets"]]
    assert medians == sorted(medians, reverse=True), "highest price ranks first"
    assert [row["rank"] for row in body["markets"]] == [1, 2, 3]
    best, worst = body["markets"][0], body["markets"][-1]
    assert body["best_market"] == best["market"]
    assert body["worst_market"] == worst["market"]
    assert body["best_price_per_kg"] == best["median_price_per_kg"]
    assert body["worst_price_per_kg"] == worst["median_price_per_kg"]
    assert body["spread_naira"] == pytest.approx(
        best["median_price_per_kg"] - worst["median_price_per_kg"], abs=0.01
    )
    assert body["spread_pct"] == pytest.approx(
        body["spread_naira"] / worst["median_price_per_kg"] * 100, abs=0.01
    )
    assert body["observation_ids"]
    assert SEEDED_SOURCE in body["provenance"]["sources"]


# --------------------------------------------------------------------------- #
# recommendation
# --------------------------------------------------------------------------- #
def test_recommendation_returns_observation_ids_provenance_and_confidence(client, auth):
    body = client.get(
        f"{API}/recommendation",
        params={"crop_name": "tomato", "state": "Kwara", "grade": "A", "unit": "kg"},
    ).json()
    assert body["basis"] == "observed_median_p25_p75"
    assert body["verification"] == "verified_observation"
    assert body["recommended_price_per_unit"] is not None
    assert body["recommended_price_per_unit"] > 0
    assert body["range"]["low"] <= body["range"]["mid"] <= body["range"]["high"]
    assert body["observation_ids"]
    listed_ids = {
        row["id"] for row in client.get(f"{API}/prices", params={"crop_name": "tomato"},
                                        headers=auth("buyer_a")).json()["items"]
    }
    assert set(body["observation_ids"]) <= listed_ids
    assert body["sources"] == [SEEDED_SOURCE]
    assert body["confidence"] > 0
    assert body["confidence_label"] in {"high", "medium", "low"}
    assert any("grade rule" in note for note in body["notes"])
    assert body["provenance"]["method"] == "median/p25/p75 of observed NGN/kg"

    crates = client.get(
        f"{API}/recommendation",
        params={"crop_name": "tomato", "state": "Kwara", "unit": "crate"},
    ).json()
    assert crates["kg_per_unit"] == 20.0
    assert crates["recommended_price_per_unit"] == pytest.approx(crates["price_per_kg"] * 20.0, abs=0.02)


def test_recommendation_falls_back_explicitly_when_no_observation(client, db):
    crop = _new_crop(db, "test_crop_without_observations")
    body = client.get(f"{API}/recommendation", params={"crop_id": crop.id}).json()
    assert body["basis"] == "insufficient_verified_data"
    assert body["method"] == "insufficient_data"
    assert body["recommended_price_per_unit"] is None
    assert body["range"] == {"low": None, "high": None}
    assert body["observation_ids"] == []
    assert body["confidence"] == 0.0
    assert body["confidence_label"] == "insufficient"
    assert body["verification"] == "no_observation"
    assert body["stale"] is True
    assert any("insufficient verified data" in note for note in body["notes"])


def test_stale_observation_is_flagged_and_caps_confidence(client, auth, db):
    crop = _new_crop(db, "test_stale_crop")
    posted = client.post(
        f"{API}/prices",
        json=_observation(crop.name, "Ilorin Mandate Market", 5000, 100, unit="kg"),
        headers=auth("admin"),
    )
    assert posted.status_code == 201, posted.text
    assert posted.json()["stale"] is True
    assert posted.json()["age_hours"] >= 99
    assert posted.json()["freshness_policy_hours"] == settings.market_data_max_age_hours

    recommendation = client.get(f"{API}/recommendation", params={"crop_id": crop.id}).json()
    assert recommendation["stale"] is True
    assert recommendation["confidence_label"] == "low"
    assert recommendation["is_estimate"] is True
    assert any("freshness policy" in note for note in recommendation["notes"])


# --------------------------------------------------------------------------- #
# sources + staleness aggregation
# --------------------------------------------------------------------------- #
def test_sources_aggregate_by_source(client, auth):
    sources = client.get(f"{API}/sources").json()
    listed_total = client.get(f"{API}/prices", params={"per_page": 100}, headers=auth("admin")).json()
    assert sum(entry["observations"] for entry in sources) == listed_total["meta"]["total"]
    seeded = next(entry for entry in sources if entry["source"] == SEEDED_SOURCE)
    assert seeded["observations"] >= 6
    assert "tomato" in seeded["crops"]
    assert seeded["verified_observations"] == seeded["observations"]
    assert seeded["status"] == "fresh"
    assert seeded["provenance"]["aggregation"] == "group by market_price_observations.source"


def test_staleness_aggregates_by_source_and_flags_stale_crop(client, auth, db):
    crop = _new_crop(db, "test_staleness_crop")
    client.post(
        f"{API}/prices",
        json=_observation(crop.name, "Offa Market", 7000, 100, unit="kg", source="Old ADP bulletin 2025"),
        headers=auth("admin"),
    )
    body = client.get(f"{API}/staleness").json()
    assert body["policy_hours"] == settings.market_data_max_age_hours
    assert body["threshold_hours"] == settings.market_data_max_age_hours
    stale_source = next(entry for entry in body["sources"] if entry["source"] == "Old ADP bulletin 2025")
    assert stale_source["status"] == "stale"
    assert stale_source["stale"] == 1
    assert stale_source["fresh"] == 0
    assert crop.name in stale_source["crops"]

    stale_crop = next(entry for entry in body["crops"] if entry["crop_id"] == crop.id)
    assert stale_crop["status"] == "stale"
    assert stale_crop["observations"] == 1
    assert body["stale_crops"] >= 1
    assert body["stale_observations"] >= 1
