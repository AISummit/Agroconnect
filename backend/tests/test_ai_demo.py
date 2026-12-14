"""The Kwara tomato demo, end to end, through the HTTP API.

Amina reports 200 crates of tomatoes. The LangGraph run must produce two buyer
matches, market observations with provenance, a transport estimate, a risk
assessment and one human-approval proposal - and *no* order until she approves.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select

from app.ai.orchestration.demo import (
    DEMO_ALLOCATION_CRATES,
    DEMO_BUYERS,
    DEMO_EXPECTATIONS,
    DEMO_LISTING_REFERENCE,
    DEMO_MESSAGE,
    demo_task_payload,
)
from app.models import HumanApproval, Order, ProduceListing

BASE = "/api/v1/ai"


def _run_demo(client, auth) -> dict[str, Any]:
    response = client.post(f"{BASE}/tasks", headers=auth("farmer_amina"), json=demo_task_payload())
    assert response.status_code == 201, response.text
    return response.json()


def _orders(db) -> list[Order]:
    return list(db.execute(select(Order)).scalars().all())


def test_kwara_tomato_demo_runs_to_approval_then_creates_two_orders(client, auth, db):
    task = _run_demo(client, auth)

    # 1. the run suspends on the human-approval checkpoint
    assert task["status"] == DEMO_EXPECTATIONS["task_status_after_run"]
    assert task["intent"] == "supply_offer"
    assert task["approval_required"] is True
    result = task["result"]
    assert result["partial"] is False

    # 2. two buyer matches, produced by the shared matching service
    matches = result["matching"]["matches"]
    assert {match["buyer_name"] for match in matches} == {"Grace Nnamdi", "Kwame Foods Ltd"}
    assert all(match["feasible"] for match in matches)
    assert all(match["score"] >= 60 for match in matches)

    # 3. market observations always carry provenance - never an invented price
    observations = result["market"]["observations"]
    assert len(observations) >= 2
    required = DEMO_EXPECTATIONS["market_observations_require"]
    for observation in observations:
        for field in required:
            assert field in observation, f"missing {field} on {observation}"
        assert observation["source"]
        assert observation["observed_at"]
        assert observation["is_demo"] is True
        assert observation["confidence"] > 0
    assert result["market"]["stats"]["median_price_per_kg"] > 0

    # 4. logistics estimate with a documented formula and a confirmed vehicle claim
    logistics = result["logistics"]
    assert logistics["estimate_available"] is True
    assert logistics["distance_km"] > 0
    assert logistics["total_cost_ngn"] > 0
    assert logistics["availability_confirmed"] is True
    assert logistics["vehicles"], "a confirmed availability window must list the vehicle"
    assert "logistics.estimate_transport" in logistics["formula"]

    # 5. quality (labelled heuristic) and risk flags (not accusations)
    assert result["quality"]["method"] == "metadata_heuristic"
    assert result["quality"]["label"]
    assert result["risk"]["flags"]
    assert all(flag["code"] for flag in result["risk"]["flags"])
    assert result["risk"]["disclosure"].lower().startswith("flags are review prompts")

    # 6. one approval proposal with two allocations
    approval_id = task["approval_id"]
    proposal = result["proposal"]
    assert proposal["kind"] == "order_creation"
    allocations = proposal["allocations"]
    assert len(allocations) == 2
    assert {allocation["buyer_name"] for allocation in allocations} == {"Grace Nnamdi", "Kwame Foods Ltd"}
    for allocation in allocations:
        assert allocation["quantity"] == DEMO_ALLOCATION_CRATES
        assert allocation["unit_price"] > 0
        assert allocation["price_provenance"]
    assert proposal["totals"]["quantity"] == 200
    assert proposal["totals"]["subtotal"] > 0

    # 7. visible in the command centre, the trace and the approvals inbox
    centre = client.get(f"{BASE}/command-centre", headers=auth("support")).json()
    assert task["task_id"] in {item["task_id"] for item in centre["running_tasks"]}
    assert task["task_id"] in {item["task_id"] for item in centre["recent_executions"]}

    trace = client.get(f"{BASE}/tasks/{task['task_id']}/trace", headers=auth("farmer_amina")).json()
    node_names = {step["node"] for step in trace["steps"] if step["kind"] == "node"}
    assert {"detect_intent", "planner", "supply", "demand", "market_intelligence", "matching",
            "logistics", "quality", "negotiation", "risk", "approval_prepare"} <= node_names
    assert trace["graph"]["pending"] is True
    assert trace["graph"]["next"] == ["await_approval"]

    inbox = client.get(f"{BASE}/approvals", headers=auth("farmer_amina")).json()["items"]
    assert [item["id"] for item in inbox] == [approval_id]
    assert inbox[0]["proposed_action"]["risk_flags"] is not None

    # 8. nothing is ordered or reserved yet
    assert _orders(db) == []
    listing = db.execute(
        select(ProduceListing).where(ProduceListing.reference == DEMO_LISTING_REFERENCE)
    ).scalar_one()
    assert float(listing.quantity_reserved or 0) == 0.0

    # 9. the wrong user cannot decide the farmer's proposal
    wrong = client.post(f"{BASE}/approvals/{approval_id}/decision", headers=auth("buyer_a"),
                        json={"decision": "approve", "note": "buyer trying to self-approve"})
    assert wrong.status_code == 403, wrong.text

    # 10. the farmer approves -> the graph resumes and creates exactly two orders
    decision = client.post(f"{BASE}/approvals/{approval_id}/decision", headers=auth("farmer_amina"),
                           json={"decision": "approve", "note": "ok, ship both"})
    assert decision.status_code == 200, decision.text
    body = decision.json()
    assert body["task"]["status"] == "completed"
    assert body["approval"]["status"] == "approved"
    orders = _orders(db)
    assert len(orders) == DEMO_EXPECTATIONS["orders_after_approval"]
    assert {float(order.quantity) for order in orders} == {float(DEMO_ALLOCATION_CRATES)}
    assert {order.unit for order in orders} == {"crate"}
    assert all(order.listing_id == listing.id for order in orders)
    assert {order.buyer_id for order in orders} == {allocation["buyer_id"] for allocation in allocations}
    db.refresh(listing)
    assert float(listing.quantity_reserved) == DEMO_EXPECTATIONS["listing_quantity_reserved"]

    # 11. a retried decision is idempotent: no extra orders, no double reservation
    replay = client.post(f"{BASE}/approvals/{approval_id}/decision", headers=auth("farmer_amina"),
                         json={"decision": "approve", "note": "ok, ship both"})
    assert replay.status_code == 200, replay.text
    assert replay.json()["replayed"] is True
    assert len(_orders(db)) == 2
    db.refresh(listing)
    assert float(listing.quantity_reserved) == 200.0
    assert float(listing.quantity) - float(listing.quantity_reserved) == 0.0


def test_demo_modify_applies_changes_and_records_the_diff(client, auth, db):
    task = _run_demo(client, auth)
    approval_id = task["approval_id"]
    allocations = task["result"]["proposal"]["allocations"]
    target = next(allocation for allocation in allocations if allocation["buyer_name"] == "Kwame Foods Ltd")

    decision = client.post(
        f"{BASE}/approvals/{approval_id}/decision",
        headers=auth("farmer_amina"),
        json={
            "decision": "modify",
            "note": "buyer_b asked for a 2.8% discount",
            "modifications": {
                "allocations": [
                    {"demand_id": target["demand_id"], "unit_price": 17500,
                     "quantity": 90, "reason": "repeat buyer discount"},
                ]
            },
        },
    )
    assert decision.status_code == 200, decision.text
    body = decision.json()
    assert body["approval"]["status"] == "modified"
    orders = _orders(db)
    assert len(orders) == 2
    modified = [order for order in orders if order.buyer_id == target["buyer_id"]][0]
    assert float(modified.quantity) == 90.0
    assert float(modified.unit_price) == 17500.0
    untouched = [order for order in orders if order.buyer_id != target["buyer_id"]][0]
    assert float(untouched.quantity) == 100.0

    approval = db.execute(select(HumanApproval).where(HumanApproval.id == approval_id)).scalar_one()
    applied = approval.modifications["applied_diff"]
    assert any(diff["field"] == "unit_price" and diff["to"] == 17500.0 for diff in applied)
    assert any(diff["field"] == "quantity" and diff["to"] == 90.0 for diff in applied)
    assert approval.modifications["requested"]["allocations"][0]["reason"] == "repeat buyer discount"

    listing = db.execute(
        select(ProduceListing).where(ProduceListing.reference == DEMO_LISTING_REFERENCE)
    ).scalar_one()
    assert float(listing.quantity_reserved) == 190.0


def test_demo_reject_creates_no_orders_and_releases_nothing(client, auth, db):
    task = _run_demo(client, auth)
    decision = client.post(f"{BASE}/approvals/{task['approval_id']}/decision",
                           headers=auth("farmer_amina"),
                           json={"decision": "reject", "note": "price too low today"})
    assert decision.status_code == 200, decision.text
    body = decision.json()
    assert body["task"]["status"] == "rejected"
    assert body["orders"] == []
    assert _orders(db) == []
    listing = db.execute(
        select(ProduceListing).where(ProduceListing.reference == DEMO_LISTING_REFERENCE)
    ).scalar_one()
    assert float(listing.quantity_reserved or 0) == 0.0
    assert DEMO_BUYERS == ("buyer_a", "buyer_b")
