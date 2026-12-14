"""Risk engine tests: duplicate/outlier detection, rule coverage, review, dashboards."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from app.models import (
    AuditLog,
    Crop,
    DemandRequest,
    Match,
    Order,
    Payment,
    ProduceListing,
    RiskAlert,
    User,
)
from app.services import units as unit_service

BASE = "/api/v1"


def _dup_listing(db, accounts, *, reference="TST-DUP-200", quantity=200.0,
                 unit_price=18000.0) -> ProduceListing:
    crop = db.execute(select(Crop).where(Crop.name == "tomato")).scalar_one()
    factor, _ = unit_service.kg_per_unit(db, "crate", crop.id, crop.name)
    listing = ProduceListing(
        reference=reference, farmer_id=accounts["farmer_tunde"].id, crop_id=crop.id,
        crop_name="tomato", quantity=quantity, unit="crate",
        quantity_kg=round(quantity * factor, 3), unit_price=unit_price, status="active",
        state="Kwara", lga="Ilorin South", is_demo=True,
    )
    db.add(listing)
    db.commit()
    return listing


def _outlier_listing(db, accounts, *, reference="TST-OUTLIER", unit_price=90000.0) -> ProduceListing:
    crop = db.execute(select(Crop).where(Crop.name == "tomato")).scalar_one()
    factor, _ = unit_service.kg_per_unit(db, "crate", crop.id, crop.name)
    listing = ProduceListing(
        reference=reference, farmer_id=accounts["farmer_tunde"].id, crop_id=crop.id,
        crop_name="tomato", quantity=100, unit="crate", quantity_kg=round(100 * factor, 3),
        unit_price=unit_price, status="active", state="Kwara", lga="Ilorin South", is_demo=True,
    )
    db.add(listing)
    db.commit()
    return listing


def _order(db, accounts, *, number: str, buyer: str, farmer: str, listing_id: str | None = None,
           status: str = "accepted", cancelled: bool = False) -> Order:
    now = datetime.now(timezone.utc)
    order = Order(
        order_number=number, listing_id=listing_id, buyer_id=accounts[buyer].id,
        farmer_id=accounts[farmer].id, crop_name="tomato", quantity=5, unit="crate",
        quantity_kg=100, unit_price=18000, subtotal=90000, total_amount=90000,
        status=status, payment_status="unpaid", is_demo=True,
        cancelled_at=now if cancelled else None,
    )
    db.add(order)
    db.commit()
    return order


def _failed_payment(db, order: Order, reference: str) -> Payment:
    payment = Payment(order_id=order.id, provider="demo", reference=reference, amount=90000.0,
                      status="failed", failure_reason="card_declined")
    db.add(payment)
    db.commit()
    return payment


def test_scan_detects_duplicate_and_outlier_with_evidence(client, db, auth, accounts):
    duplicate = _dup_listing(db, accounts)
    outlier = _outlier_listing(db, accounts)

    response = client.post(f"{BASE}/risk/scan", json={"limit": 200}, headers=auth("support"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == body["findings"] and body["findings"] > 0
    assert body["by_risk_type"]["duplicate_listing"] == 2
    assert body["by_risk_type"]["price_outlier"] >= 1
    assert body["open_alerts"] == body["findings"]
    assert {rule["rule_id"] for rule in body["rules"]} >= {"R-DUP-01", "R-PRC-01"}
    assert "flagged for review" in body["wording"]

    duplicates = client.get(f"{BASE}/risk/alerts?risk_type=duplicate_listing",
                            headers=auth("support"))
    assert duplicates.status_code == 200
    assert duplicates.json()["meta"]["total"] == 2
    alert = duplicates.json()["items"][0]
    assert alert["rule_ids"] == ["R-DUP-01"]
    assert alert["severity"] == alert["level"]
    assert alert["signals"]["duplicate_count"] == 2
    assert len(alert["signals"]["duplicates"]) == 2
    assert {item["listing_id"] for item in alert["signals"]["duplicates"]} == {
        duplicate.id,
        db.execute(select(ProduceListing).where(ProduceListing.reference == "LST-DEMO200")).scalar_one().id,
    }
    assert alert["evidence"] == alert["signals"]
    assert "flagged for review" in alert["recommendation"]
    assert "fraud" not in alert["recommendation"].lower()

    outliers = client.get(f"{BASE}/risk/alerts?risk_type=price_outlier", headers=auth("support"))
    assert outliers.status_code == 200
    prices = [item for item in outliers.json()["items"] if item["entity_id"] == outlier.id]
    assert prices, "the outlier listing must be flagged"
    evidence = prices[0]["signals"]
    assert evidence["sample_size"] >= 2
    assert evidence["threshold_pct"] == 40.0
    assert abs(evidence["deviation_pct"]) > 40
    assert evidence["verification"] in {"verified_observation", "unverified_observation"}


def test_scan_is_idempotent_while_alerts_stay_open(client, db, auth, accounts):
    _dup_listing(db, accounts)
    first = client.post(f"{BASE}/risk/scan", json={"limit": 200}, headers=auth("support")).json()
    second = client.post(f"{BASE}/risk/scan", json={"limit": 200}, headers=auth("support")).json()

    assert second["findings"] == first["findings"]
    assert second["created"] == 0
    assert second["updated"] == second["findings"]
    assert second["open_alerts"] == first["open_alerts"]
    assert db.execute(select(func.count()).select_from(RiskAlert)).scalar_one() == first["open_alerts"]


def test_scan_detects_self_dealing_cancellations_and_payment_failures(client, db, auth, accounts):
    listing = db.execute(
        select(ProduceListing).where(ProduceListing.reference == "LST-DEMO200")
    ).scalar_one()

    # 1) buyer and farmer are the same user on an order
    self_order = _order(db, accounts, number="ORD-SELF-1", buyer="farmer_amina", farmer="farmer_amina",
                        listing_id=listing.id)
    # 2) same user on both sides of a persisted match
    tomato = db.get(Crop, listing.crop_id)
    demand = DemandRequest(
        reference="DMD-SELF-1", buyer_id=accounts["farmer_amina"].id, crop_id=tomato.id,
        crop_name="tomato", quantity=10, unit="crate", quantity_kg=200, status="open", is_demo=True,
    )
    db.add(demand)
    db.commit()
    db.add(Match(listing_id=listing.id, demand_id=demand.id, score=0.9, breakdown={},
                 explanation="self-dealing test match", status="proposed", created_by="agent"))
    # 3) three cancellations by one buyer
    for index in range(3):
        _order(db, accounts, number=f"ORD-CANCEL-{index}", buyer="buyer_b", farmer="farmer_amina",
               listing_id=listing.id, status="cancelled", cancelled=True)
    # 4) three failed payments for one buyer
    for index in range(3):
        order = _order(db, accounts, number=f"ORD-PAYFAIL-{index}", buyer="buyer_a",
                       farmer="farmer_amina", listing_id=listing.id)
        _failed_payment(db, order, f"PAY-FAIL-{index}")
    db.commit()

    response = client.post(f"{BASE}/risk/scan", json={"limit": 200}, headers=auth("support"))
    assert response.status_code == 200, response.text
    by_type = response.json()["by_risk_type"]
    assert by_type["self_dealing"] >= 2
    assert by_type["repeated_cancellations"] >= 1
    assert by_type["payment_failure_pattern"] >= 1

    order_alerts = client.get(
        f"{BASE}/risk/alerts?risk_type=self_dealing&entity_type=order&entity_id={self_order.id}",
        headers=auth("support"),
    ).json()
    assert order_alerts["meta"]["total"] == 1
    assert order_alerts["items"][0]["signals"]["detection"] == "order buyer_id equals farmer_id"

    match_alerts = client.get(
        f"{BASE}/risk/alerts?risk_type=self_dealing&entity_type=produce_listing&entity_id={listing.id}",
        headers=auth("support"),
    ).json()
    assert match_alerts["meta"]["total"] >= 1
    assert match_alerts["items"][0]["signals"]["match_id"]

    cancellations = client.get(
        f"{BASE}/risk/alerts?risk_type=repeated_cancellations&entity_type=user&entity_id={accounts['buyer_b'].id}",
        headers=auth("support"),
    ).json()
    assert cancellations["meta"]["total"] == 1
    assert cancellations["items"][0]["signals"]["cancelled_orders"] == 3
    assert len(cancellations["items"][0]["signals"]["orders"]) == 3

    payments = client.get(
        f"{BASE}/risk/alerts?risk_type=payment_failure_pattern&entity_type=user&entity_id={accounts['buyer_a'].id}",
        headers=auth("support"),
    ).json()
    assert payments["meta"]["total"] == 1
    assert payments["items"][0]["signals"]["failed_payments"] == 3
    assert len(payments["items"][0]["signals"]["payments"]) == 3


def test_scan_detects_new_account_listing_unusually_large_quantity(client, db, auth, accounts):
    crop = db.execute(select(Crop).where(Crop.name == "tomato")).scalar_one()
    new_user = User(email="new.farmer@example.ng", phone="+2348099990001", password_hash="x",
                    full_name="New Farmer", role="farmer", state="Kwara", lga="Asa",
                    is_verified=False, verification_status="pending")
    db.add(new_user)
    db.commit()
    huge = ProduceListing(
        reference="TST-HUGE-1", farmer_id=new_user.id, crop_id=crop.id, crop_name="tomato",
        quantity=50000, unit="kg", quantity_kg=50000, unit_price=900, status="active",
        state="Kwara", lga="Asa", is_demo=False,
    )
    db.add(huge)
    db.commit()

    response = client.post(f"{BASE}/risk/scan", json={"limit": 200}, headers=auth("support"))
    assert response.status_code == 200, response.text
    assert response.json()["by_risk_type"]["new_account_large_quantity"] >= 1

    large = client.get(f"{BASE}/risk/alerts?risk_type=new_account_large_quantity&entity_id={huge.id}",
                       headers=auth("support")).json()
    assert large["meta"]["total"] == 1
    evidence = large["items"][0]["signals"]
    assert evidence["quantity_kg"] == 50000.0
    assert evidence["threshold_kg"] >= 1000.0
    assert evidence["account_age_days"] < 1
    assert large["items"][0]["rule_ids"] == ["R-ACC-01"]

    account = client.get(
        f"{BASE}/risk/alerts?risk_type=suspicious_account&entity_id={new_user.id}",
        headers=auth("support"),
    ).json()
    assert account["meta"]["total"] == 1
    assert account["items"][0]["signals"]["is_verified"] is False


def test_alert_review_authorization_and_filters(client, db, auth, accounts):
    _dup_listing(db, accounts)
    client.post(f"{BASE}/risk/scan", json={"limit": 200}, headers=auth("support"))

    farmer_list = client.get(f"{BASE}/risk/alerts", headers=auth("farmer_amina"))
    assert farmer_list.status_code == 403
    assert farmer_list.json()["error"]["code"] == "missing_permission"

    open_duplicates = client.get(f"{BASE}/risk/alerts?status=open&risk_type=duplicate_listing",
                                 headers=auth("support"))
    assert open_duplicates.status_code == 200
    alert_id = open_duplicates.json()["items"][0]["id"]

    forbidden = client.post(f"{BASE}/risk/alerts/{alert_id}/review",
                            json={"status": "reviewed", "note": "x"},
                            headers=auth("farmer_amina"))
    assert forbidden.status_code == 403

    invalid = client.post(f"{BASE}/risk/alerts/{alert_id}/review",
                          json={"status": "confirmed"}, headers=auth("support"))
    assert invalid.status_code == 422

    reviewed = client.post(f"{BASE}/risk/alerts/{alert_id}/review",
                           json={"status": "reviewed", "note": "Pair confirmed with the farmer."},
                           headers=auth("support"))
    assert reviewed.status_code == 200, reviewed.text
    body = reviewed.json()
    assert body["status"] == "reviewed"
    assert body["reviewed_by"] == accounts["support"].id
    assert body["reviewed_by_name"] == accounts["support"].full_name
    assert body["reviewed_at"] and body["review_note"] == "Pair confirmed with the farmer."
    audit_actions = db.execute(
        select(AuditLog.action).where(AuditLog.entity_id == alert_id)
    ).scalars().all()
    assert "risk.alert.reviewed" in audit_actions

    other = client.get(f"{BASE}/risk/alerts?status=open", headers=auth("support")).json()
    if other["items"]:
        dismissed = client.post(f"{BASE}/risk/alerts/{other['items'][0]['id']}/review",
                                json={"status": "dismissed", "note": "Known duplicate."},
                                headers=auth("support"))
        assert dismissed.status_code == 200
        assert dismissed.json()["status"] == "dismissed"

    unknown = client.post(f"{BASE}/risk/alerts/does-not-exist/review",
                          json={"status": "reviewed"}, headers=auth("support"))
    assert unknown.status_code == 404


def test_risk_dashboard_and_entity_scoped_scan(client, db, auth, accounts):
    duplicate = _dup_listing(db, accounts)
    scan = client.post(f"{BASE}/risk/scan", json={"limit": 200}, headers=auth("support")).json()

    dashboard = client.get(f"{BASE}/risk/dashboard", headers=auth("support"))
    assert dashboard.status_code == 200, dashboard.text
    body = dashboard.json()
    assert body["open_alerts"] == scan["open_alerts"] == scan["findings"]
    assert sum(body["by_level"].values()) == body["open_alerts"]
    assert body["by_risk_type"]["duplicate_listing"] == 2
    assert body["by_risk_type"]["suspicious_account"] == 0
    assert len(body["by_risk_type"]) == 9
    assert body["recent_alerts"]
    assert any("flagged for review" in note for note in body["notes"])
    assert body["reviewed_today"] == 0

    scoped = client.post(
        f"{BASE}/risk/scan",
        json={"entity_type": "produce_listing", "entity_id": duplicate.id, "limit": 200},
        headers=auth("support"),
    )
    assert scoped.status_code == 200, scoped.text
    scoped_body = scoped.json()
    assert scoped_body["created"] == 0  # already open from the full scan
    assert scoped_body["updated"] >= 1
    assert all(alert["entity_id"] == duplicate.id for alert in scoped_body["alerts"])
    assert "duplicate_listing" in scoped_body["by_risk_type"]

    assert client.get(f"{BASE}/risk/dashboard").status_code == 401
