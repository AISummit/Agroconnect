"""Analytics tests: impact metrics (computed from rows, formula documented),
regional grouping, marketplace funnel, role dashboards, metric registry and
persisted impact snapshots.
"""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.models import (
    DemandRequest,
    Delivery,
    ImpactRecord,
    Match,
    Order,
    ProduceListing,
    utcnow,
)

BASE = "/api/v1"

REQUIRED_METRICS = {
    "registered_farmers",
    "active_farmers",
    "verified_buyers",
    "completed_transactions",
    "produce_volume_coordinated_kg",
    "verified_rescued_produce_kg",
    "estimated_farmer_income_improvement_ngn",
    "average_matching_time_hours",
    "average_logistics_cost_ngn",
    "delivery_success_rate_pct",
    "platform_transaction_value_ngn",
    "regional_supply_demand_states",
}

METRIC_FIELDS = ("key", "label", "value", "unit", "calculation", "source", "period", "is_estimate", "is_demo")


def _metrics(client, headers: dict | None = None, query: str = "") -> dict[str, dict]:
    response = client.get(f"{BASE}/analytics/impact{query}", headers=headers or {})
    assert response.status_code == 200, response.text
    return {metric["key"]: metric for metric in response.json()["metrics"]}


def _seed_order(db, accounts, *, status: str = "completed", quantity_kg: float = 200.0,
                total: float = 228375.0, delivered: bool = True) -> Order:
    listing = db.execute(
        select(ProduceListing).where(ProduceListing.reference == "LST-DEMO200")
    ).scalar_one()
    order = Order(
        order_number=f"ORD-AN-{db.execute(select(func.count()).select_from(Order)).scalar() + 1}",
        listing_id=listing.id, buyer_id=accounts["buyer_a"].id, farmer_id=accounts["farmer_amina"].id,
        crop_name="tomato", quantity=10, unit="crate", quantity_kg=quantity_kg, unit_price=18000,
        subtotal=180000, platform_fee=3375, total_amount=total, status=status,
        payment_status="paid", currency="NGN", completed_at=utcnow() if status == "completed" else None,
        delivered_at=utcnow() if delivered else None, paid_at=utcnow(), is_demo=False,
    )
    db.add(order)
    db.commit()
    return order


# --------------------------------------------------------------------------- #
# impact report
# --------------------------------------------------------------------------- #
def test_impact_is_public_and_every_metric_documents_itself(client):
    response = client.get(f"{BASE}/analytics/impact")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["definitions_version"].startswith("impact-v")
    assert body["period_start"] <= body["period_end"]
    keys = {metric["key"] for metric in body["metrics"]}
    assert REQUIRED_METRICS <= keys

    for metric in body["metrics"]:
        for field in METRIC_FIELDS:
            assert field in metric, (metric["key"], field)
        assert metric["period"], metric["key"]
        assert metric["unit"], metric["key"]
        assert len(metric["calculation"]) > 20, metric["key"]
        assert metric["source"], metric["key"]
        assert isinstance(metric["is_estimate"], bool)
        assert isinstance(metric["is_demo"], bool)

    # seeded demo rows must be labelled as demo
    assert _metrics(client)["regional_supply_demand_states"]["is_demo"] is True


def test_verified_rescue_reads_only_verified_impact_records(client, db):
    before = _metrics(client)["verified_rescued_produce_kg"]["value"]
    today = utcnow().date()
    db.add_all([
        ImpactRecord(kind="rescued_produce_kg", value=500.0, unit="kg", verified=True,
                     period_start=today, period_end=today, source="test",
                     computation="test fixture", meta={"is_demo": False}),
        ImpactRecord(kind="rescued_produce_kg", value=999.0, unit="kg", verified=False,
                     period_start=today, period_end=today, source="test",
                     computation="unverified fixture", meta={"is_demo": False}),
    ])
    db.commit()

    after = _metrics(client)["verified_rescued_produce_kg"]
    assert after["value"] == pytest.approx(before + 500.0)
    assert after["detail"]["verified_impact_records"] == 1
    assert after["is_estimate"] is False


def test_transaction_metrics_change_after_creating_an_order(client, db, accounts):
    before = _metrics(client)
    order = _seed_order(db, accounts)
    after = _metrics(client)

    assert after["completed_transactions"]["value"] == before["completed_transactions"]["value"] + 1
    assert after["produce_volume_coordinated_kg"]["value"] == pytest.approx(
        before["produce_volume_coordinated_kg"]["value"] + 200.0
    )
    assert after["platform_transaction_value_ngn"]["value"] == pytest.approx(
        before["platform_transaction_value_ngn"]["value"] + order.total_amount
    )
    assert after["active_farmers"]["value"] >= 1
    assert after["completed_transactions"]["is_demo"] is False  # our test order is not demo data

    # income improvement is modelled, and says so
    income = after["estimated_farmer_income_improvement_ngn"]
    assert income["is_estimate"] is True
    assert income["detail"]["orders_compared"] >= 1


def test_matching_logistics_and_delivery_metrics_come_from_rows(client, db, accounts):
    order = _seed_order(db, accounts)
    listing = db.execute(select(ProduceListing).where(ProduceListing.reference == "LST-DEMO200")).scalar_one()
    demand = db.execute(
        select(DemandRequest).where(DemandRequest.reference == "DMD-DEMOA100")
    ).scalar_one()
    demand.created_at = utcnow() - timedelta(hours=10)
    db.add(Match(listing_id=listing.id, demand_id=demand.id, score=0.91, status="proposed",
                 breakdown={"crop": 1.0}, explanation="test fixture"))
    db.add(Delivery(order_id=order.id, status="delivered", cost=75000.0, distance_km=120.0,
                    delivered_at=utcnow(), assigned_at=utcnow() - timedelta(hours=4), currency="NGN"))
    db.commit()

    metrics = _metrics(client, headers=None)
    assert 9.5 <= metrics["average_matching_time_hours"]["value"] <= 10.5
    assert metrics["average_matching_time_hours"]["detail"]["matches_sampled"] == 1
    assert metrics["average_logistics_cost_ngn"]["value"] == pytest.approx(75000.0)
    assert metrics["average_logistics_cost_ngn"]["detail"]["deliveries_sampled"] == 1
    assert metrics["delivery_success_rate_pct"]["value"] == pytest.approx(100.0)
    assert metrics["delivery_success_rate_pct"]["detail"]["delivered"] == 1


def test_registered_and_verified_counts_match_the_tables(client, db, accounts):
    metrics = _metrics(client)
    assert metrics["registered_farmers"]["value"] == 2
    assert metrics["verified_buyers"]["value"] == 2
    assert metrics["verified_buyers"]["source"].startswith("buyer_profiles")
    assert metrics["estimated_farmer_income_improvement_ngn"]["unit"] == "NGN"
    assert metrics["produce_volume_coordinated_kg"]["unit"] == "kg"


def test_impact_is_gated_for_regional_but_public_for_report(client, auth):
    assert client.get(f"{BASE}/analytics/impact").status_code == 200
    assert client.get(f"{BASE}/analytics/impact/regional").status_code == 401
    assert client.get(f"{BASE}/analytics/impact/regional", headers=auth("farmer_amina")).status_code == 403
    assert client.get(f"{BASE}/analytics/impact/regional", headers=auth("cooperative")).status_code == 200


# --------------------------------------------------------------------------- #
# regional + marketplace
# --------------------------------------------------------------------------- #
def test_regional_grouping_by_state(client, auth):
    response = client.get(f"{BASE}/analytics/impact/regional", headers=auth("admin"))
    assert response.status_code == 200, response.text
    body = response.json()
    states = {item["state"]: item for item in body["items"]}
    assert "Kwara" in states
    kwara = states["Kwara"]
    assert kwara["supply_listings"] >= 4
    assert kwara["supply_kg"] > 0
    assert kwara["open_demand_requests"] == 2
    assert kwara["open_demand_kg"] > 0
    assert kwara["farmers"] == 2
    assert kwara["verified_buyers"] == 2
    assert kwara["balance_kg"] == pytest.approx(kwara["open_demand_kg"] - kwara["supply_kg"])
    assert kwara["position"] in {"short", "long"}
    assert body["totals"]["states"] == len(body["items"])
    assert body["totals"]["open_demand_kg"] == pytest.approx(kwara["open_demand_kg"])


def test_marketplace_funnel_counts(client, auth):
    response = client.get(f"{BASE}/analytics/marketplace?days=30", headers=auth("admin"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["listing_status_counts"]["active"] >= 4
    assert body["demand_status_counts"]["open"] == 2
    assert isinstance(body["match_status_counts"], dict)
    assert isinstance(body["order_status_counts"], dict)
    stages = {stage["stage"]: stage["count"] for stage in body["funnel"]["stages"]}
    assert stages["listings_created"] >= 4
    assert stages["demand_requests"] == 2
    assert body["is_demo"] is True


# --------------------------------------------------------------------------- #
# definitions
# --------------------------------------------------------------------------- #
def test_metric_definitions_registry_matches_report(client):
    response = client.get(f"{BASE}/analytics/metrics/definitions")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == len(REQUIRED_METRICS)
    keys = {item["key"] for item in body["items"]}
    assert keys == REQUIRED_METRICS
    for item in body["items"]:
        assert item["calculation"] and item["source"] and item["unit"]
        assert item["period"]
        assert isinstance(item["is_estimate"], bool)
    income = next(item for item in body["items"]
                  if item["key"] == "estimated_farmer_income_improvement_ngn")
    assert income["is_estimate"] is True
    assert "market" in income["calculation"].lower()


# --------------------------------------------------------------------------- #
# role dashboards
# --------------------------------------------------------------------------- #
def test_farmer_dashboard_for_own_role(client, auth):
    response = client.get(f"{BASE}/analytics/dashboard/farmer", headers=auth("farmer_amina"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["role"] == "farmer"
    assert body["user_id"]
    assert body["listings"]["active"] >= 1
    assert body["is_demo"] is True
    assert "revenue_ngn" in body


def test_buyer_transporter_and_admin_dashboards(client, auth):
    buyer = client.get(f"{BASE}/analytics/dashboard/buyer", headers=auth("buyer_a"))
    assert buyer.status_code == 200, buyer.text
    assert buyer.json()["demand"]["open_requests"] == 1
    assert "spend_ngn" in buyer.json()

    transporter = client.get(f"{BASE}/analytics/dashboard/transporter", headers=auth("transporter"))
    assert transporter.status_code == 200, transporter.text
    assert transporter.json()["transporter"]["company_name"] == "Musa Haulage Services"
    assert "vehicles" in transporter.json()

    admin = client.get(f"{BASE}/analytics/dashboard/admin", headers=auth("admin"))
    assert admin.status_code == 200, admin.text
    assert admin.json()["counts"]["users"] == 9
    assert isinstance(admin.json()["order_status_breakdown"], list)


def test_dashboard_role_authorization(client, auth):
    cross_role = client.get(f"{BASE}/analytics/dashboard/admin", headers=auth("farmer_amina"))
    assert cross_role.status_code == 403
    assert cross_role.json()["error"]["code"] == "dashboard_role_mismatch"

    # a support officer is staff and may read any dashboard
    staff_view = client.get(f"{BASE}/analytics/dashboard/farmer", headers=auth("support"))
    assert staff_view.status_code == 200

    unknown = client.get(f"{BASE}/analytics/dashboard/wizard", headers=auth("admin"))
    assert unknown.status_code == 422


# --------------------------------------------------------------------------- #
# snapshots
# --------------------------------------------------------------------------- #
def test_snapshot_persists_impact_records(client, auth, db, accounts):
    response = client.post(f"{BASE}/analytics/impact/snapshot", headers=auth("admin"),
                           json={"state": None})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["created"] == len(REQUIRED_METRICS)
    assert {record["metric_key"] for record in body["records"]} == REQUIRED_METRICS
    assert all(record["kind"].startswith("impact_metric:") for record in body["records"])

    stored = db.execute(
        select(ImpactRecord).where(ImpactRecord.kind.like("impact_metric:%"))
    ).scalars().all()
    assert len(stored) == len(REQUIRED_METRICS)
    rescued = next(row for row in stored if row.kind == "impact_metric:verified_rescued_produce_kg")
    assert rescued.computation
    assert rescued.period_start == body["period_start"] or rescued.period_end is not None
    assert rescued.meta["metric_key"] == "verified_rescued_produce_kg"

    audit = client.get(f"{BASE}/admin/audit-logs?action=impact_snapshot", headers=auth("admin")).json()
    assert audit["meta"]["total"] >= 1


def test_snapshot_requires_write_permission(client, auth):
    reader = client.post(f"{BASE}/analytics/impact/snapshot", headers=auth("cooperative"), json={})
    assert reader.status_code == 403
    assert reader.json()["error"]["code"] in {"permission_denied", "missing_permission"}
    anonymous = client.post(f"{BASE}/analytics/impact/snapshot", json={})
    assert anonymous.status_code == 401


def test_snapshot_rejects_unknown_kind(client, auth):
    response = client.post(f"{BASE}/analytics/impact/snapshot", headers=auth("admin"),
                           json={"kinds": ["made_up_metric"]})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
