"""Tests for the AI orchestration surface (tasks, trace, approvals, health)."""
from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select, update

from app.ai.orchestration.demo import DEMO_MESSAGE
from app.ai.orchestration.providers import HeuristicProvider
from app.models import AgentExecution, HumanApproval, MarketPriceObservation, Order, ProduceListing

BASE = "/api/v1/ai"

SUPPLY_MESSAGE = DEMO_MESSAGE
MARKET_MESSAGE = "What is the market price for tomato in Kwara?"
DEMAND_MESSAGE = "I need 60 crates of tomato in Kwara within 3 days"


def create_task(
    client,
    auth,
    *,
    message: str = SUPPLY_MESSAGE,
    account: str = "farmer_amina",
    context: dict[str, Any] | None = None,
    instructions: list[str] | None = None,
) -> dict[str, Any]:
    response = client.post(
        f"{BASE}/tasks",
        headers=auth(account),
        json={
            "message": message,
            "channel": "web",
            "context": context or {},
            "instructions": instructions or [],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def pending_approvals(client, auth, account: str = "farmer_amina") -> list[dict[str, Any]]:
    response = client.get(f"{BASE}/approvals", headers=auth(account))
    assert response.status_code == 200, response.text
    return response.json()["items"]


# --------------------------------------------------------------------------- #
# Task creation, listing and pagination
# --------------------------------------------------------------------------- #
def test_task_listing_scopes_and_pagination(client, auth):
    supply = create_task(client, auth)
    market = create_task(client, auth, message=MARKET_MESSAGE)
    buyer_task = create_task(client, auth, message=DEMAND_MESSAGE, account="buyer_a")

    own = client.get(f"{BASE}/tasks", headers=auth("farmer_amina"))
    assert own.status_code == 200, own.text
    body = own.json()
    assert body["meta"]["total"] == 2
    assert {item["task_id"] for item in body["items"]} == {supply["task_id"], market["task_id"]}

    page = client.get(f"{BASE}/tasks?per_page=1&page=1", headers=auth("farmer_amina"))
    assert page.json()["meta"]["per_page"] == 1
    assert len(page.json()["items"]) == 1
    assert page.json()["meta"]["total"] == 2

    staff = client.get(f"{BASE}/tasks", headers=auth("support"))
    assert staff.json()["meta"]["total"] == 3
    assert buyer_task["task_id"] in {item["task_id"] for item in staff.json()["items"]}

    filtered = client.get(f"{BASE}/tasks?status=awaiting_approval", headers=auth("farmer_amina"))
    assert filtered.json()["meta"]["total"] >= 1
    assert all(item["status"] == "awaiting_approval" for item in filtered.json()["items"])


def test_task_detail_plan_executions_and_checkpoint(client, auth):
    task = create_task(client, auth, message=MARKET_MESSAGE)
    detail = client.get(f"{BASE}/tasks/{task['task_id']}", headers=auth("farmer_amina"))
    assert detail.status_code == 200, detail.text
    payload = detail.json()
    assert payload["status"] == "completed"
    assert payload["intent"] == "market_query"
    assert payload["result"]["intent"]["name"] == "market_query"
    assert payload["result"]["intent"]["confidence"] > 0
    assert "market_intelligence" in (payload["plan"] or {}).get("agents", [])
    assert payload["checkpoint"]["node"] in {"finalize", "planner", "risk"}
    assert payload["result"]["metrics"]["cost_usd"] == 0.0
    assert payload["cost_usd"] == 0.0

    executions = client.get(f"{BASE}/tasks/{task['task_id']}/executions", headers=auth("farmer_amina"))
    assert executions.status_code == 200
    items = executions.json()["items"]
    assert len(items) >= 4
    assert {item["agent_name"] for item in items} >= {"detect_intent", "planner", "supervisor",
                                                      "market_intelligence", "finalize"}
    for item in items:
        assert item["duration_ms"] is not None
        assert item["status"] in {"success", "failed"}
    planner = next(item for item in items if item["agent_name"] == "planner")
    assert planner["tool_calls"], "the planner must record its context/plan tool invocations"
    assert planner["invocations"][0]["tool_name"].startswith("orchestrator.")


def test_trace_is_ordered_with_tools_and_approval(client, auth):
    task = create_task(client, auth)
    trace = client.get(f"{BASE}/tasks/{task['task_id']}/trace", headers=auth("farmer_amina"))
    assert trace.status_code == 200, trace.text
    body = trace.json()
    kinds = [step["kind"] for step in body["steps"]]
    assert "node" in kinds and "tool" in kinds and "approval" in kinds
    timestamps = [step["at"] for step in body["steps"] if step.get("at")]
    assert timestamps == sorted(timestamps), "trace must be chronological"
    assert {step["node"] for step in body["steps"] if step["kind"] == "node"} >= {
        "planner", "supply", "matching", "approval_prepare",
    }
    tool_names = {step["tool"] for step in body["steps"] if step["kind"] == "tool"}
    assert "matching.rank_and_persist" in tool_names
    assert "market.verified_observations" in tool_names
    assert body["graph"]["pending"] is True
    assert body["graph"]["interrupt"]["approval_id"]


# --------------------------------------------------------------------------- #
# Lifecycle: pause / resume / cancel / retry
# --------------------------------------------------------------------------- #
def test_pause_and_resume_round_trip(client, auth):
    task = create_task(client, auth)
    paused = client.post(f"{BASE}/tasks/{task['task_id']}/pause", headers=auth("farmer_amina"),
                         json={"reason": "waiting for the co-op chair"})
    assert paused.status_code == 200, paused.text
    assert paused.json()["status"] == "paused"

    resumed = client.post(f"{BASE}/tasks/{task['task_id']}/resume", headers=auth("farmer_amina"))
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "awaiting_approval"

    decided = client.post(f"{BASE}/approvals/{task['approval_id']}/decision",
                          headers=auth("farmer_amina"), json={"decision": "reject"})
    assert decided.status_code == 200, decided.text
    conflict = client.post(f"{BASE}/tasks/{task['task_id']}/pause", headers=auth("farmer_amina"))
    assert conflict.status_code == 409, conflict.text


def test_cancel_blocks_decision_and_retry_starts_a_new_run(client, auth):
    task = create_task(client, auth)
    cancelled = client.post(f"{BASE}/tasks/{task['task_id']}/cancel", headers=auth("farmer_amina"),
                            json={"reason": "sold at the farm gate"})
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"

    blocked = client.post(f"{BASE}/approvals/{task['approval_id']}/decision",
                          headers=auth("farmer_amina"), json={"decision": "approve"})
    assert blocked.status_code == 409, blocked.text

    retried = client.post(f"{BASE}/tasks/{task['task_id']}/retry", headers=auth("farmer_amina"))
    assert retried.status_code == 200, retried.text
    body = retried.json()
    assert body["status"] == "awaiting_approval"
    assert body["approval_id"] != task["approval_id"]
    assert body["checkpoint"]["run_id"] == "2"


def test_instruction_capture_and_feedback(client, auth):
    task = create_task(client, auth, instructions=["use the Offa market as reference"])
    instruction = client.post(
        f"{BASE}/tasks/{task['task_id']}/instructions",
        headers=auth("farmer_amina"),
        json={"instruction": "prefer buyer_b if the price is equal"},
    )
    assert instruction.status_code == 200, instruction.text
    captured = instruction.json()["request"]["instructions"]
    assert captured == ["use the Offa market as reference", "prefer buyer_b if the price is equal"]

    feedback = client.post(
        f"{BASE}/tasks/{task['task_id']}/feedback",
        headers=auth("farmer_amina"),
        json={"correct": False, "rating": 2, "comment": "I wanted one buyer only", "expected": "single order"},
    )
    assert feedback.status_code == 200, feedback.text
    entries = feedback.json()["request"]["feedback"]
    assert entries and entries[-1]["comment"] == "I wanted one buyer only"
    assert entries[-1]["correct"] is False
    detail = client.get(f"{BASE}/tasks/{task['task_id']}", headers=auth("farmer_amina")).json()
    assert detail["request"]["feedback"][-1]["rating"] == 2


# --------------------------------------------------------------------------- #
# Failure path and provenance
# --------------------------------------------------------------------------- #
def test_agent_failure_records_error_and_still_returns_partial_result(client, auth, monkeypatch):
    original_reason = HeuristicProvider.reason

    def exploding_reason(self, agent, facts):
        if agent == "market_intelligence":
            raise RuntimeError("provider exploded while narrating market data")
        return original_reason(self, agent, facts)

    monkeypatch.setattr(HeuristicProvider, "reason", exploding_reason)

    task = create_task(client, auth)
    assert task["status"] == "awaiting_approval"
    result = task["result"]
    assert result["partial"] is True
    assert any(err["agent"] == "market_intelligence" for err in result["errors"])
    assert result["matching"]["matches"], "downstream agents must still produce a partial result"
    assert result["proposal"]["allocations"], "the approval proposal survives one failed agent"
    assert "provider exploded" in (task["error"] or "")

    executions = client.get(f"{BASE}/tasks/{task['task_id']}/executions", headers=auth("farmer_amina")).json()["items"]
    failures = [item for item in executions if item["agent_name"] == "market_intelligence"
                and item["status"] == "failed"]
    assert failures, "the failed agent must leave an AgentExecution row"
    assert max(item["retries"] for item in failures) >= 1
    assert all(item["error"] for item in failures)

    trace = client.get(f"{BASE}/tasks/{task['task_id']}/trace", headers=auth("farmer_amina")).json()
    assert any(step["kind"] == "node" and step["node"] == "market_intelligence" and step["status"] == "failed"
               for step in trace["steps"])


def test_every_market_price_carries_provenance(client, auth):
    task = create_task(client, auth)
    observations = task["result"]["market"]["observations"]
    assert observations, "the market agent must quote the seeded verified observations"
    for observation in observations:
        assert observation["source"]
        assert observation["observed_at"]
        assert observation["confidence"] is not None
        assert observation["is_demo"] is True
        assert observation["stale"] is False
        assert observation["verified"] is True
        assert observation["price_per_kg"] is not None
    assert task["result"]["market"]["confidence"] > 0
    assert task["result"]["negotiation"]["range_available"] is True
    assert task["result"]["negotiation"]["observation_count"] >= 2


def test_no_price_is_asserted_without_verified_observations(client, auth, db):
    db.execute(
        update(MarketPriceObservation)
        .where(MarketPriceObservation.crop_name == "tomato")
        .values(verified=False)
    )
    db.commit()

    task = create_task(client, auth)
    market = task["result"]["market"]
    assert market["available"] is False
    assert market["observations"] == []
    assert market["verification"] == "no_verified_observation"
    negotiation = task["result"]["negotiation"]
    assert negotiation["range_available"] is False
    assert negotiation["observation_count"] == 0
    for offer in negotiation["offers"]:
        assert "no verified observation" in offer["price_provenance"]


# --------------------------------------------------------------------------- #
# Observability surface
# --------------------------------------------------------------------------- #
def test_command_centre_agents_and_health(client, auth):
    create_task(client, auth)
    create_task(client, auth, message=MARKET_MESSAGE)

    centre = client.get(f"{BASE}/command-centre", headers=auth("support"))
    assert centre.status_code == 200, centre.text
    body = centre.json()
    assert body["tasks"]["total"] >= 2
    assert body["tasks"]["awaiting_approval"] >= 1
    assert body["approvals"]["pending"] >= 1
    assert body["observability"]["provider"]["mode"] == "deterministic_fallback"
    assert body["recent_tool_calls"]
    assert body["agent_statuses"]

    agents = client.get(f"{BASE}/agents", headers=auth("support"))
    assert agents.status_code == 200
    registry = {item["name"]: item for item in agents.json()["items"]}
    assert {"supply", "demand", "market_intelligence", "matching", "logistics", "quality",
            "negotiation", "risk"} <= set(registry)
    for entry in registry.values():
        assert entry["responsibility"]
        assert entry["tools"]
    assert registry["matching"]["last_run"]["status"] in {"success", "failed"}
    assert "app.services.matching" in registry["matching"]["source"]

    health = client.get(f"{BASE}/health", headers=auth("support"))
    assert health.status_code == 200, health.text
    checks = health.json()
    assert checks["status"] == "ok"
    assert checks["orchestrator"] == "langgraph"
    assert checks["checkpointer"]["backend"]
    assert checks["provider"]["live"] is False
    assert "await_approval" in checks["graph"]["nodes"]
    assert checks["graph"]["conditional_edges"] is True


def test_ai_endpoints_require_permission(client, auth):
    denied = client.get(f"{BASE}/tasks", headers=auth("transporter"))
    assert denied.status_code == 403, denied.text
    allowed = client.get(f"{BASE}/health", headers=auth("buyer_a"))
    assert allowed.status_code == 200


def test_no_order_row_before_approval(client, auth, db):
    task = create_task(client, auth)
    assert task["status"] == "awaiting_approval"
    orders = db.execute(select(Order)).scalars().all()
    assert orders == []
    listing = db.execute(
        select(ProduceListing).where(ProduceListing.reference == "LST-DEMO200")
    ).scalar_one()
    assert float(listing.quantity_reserved or 0) == 0.0
    approvals = db.execute(select(HumanApproval).where(HumanApproval.task_pk == task["id"])).scalars().all()
    assert len(approvals) == 1
    assert approvals[0].status == "pending"
    assert approvals[0].proposed_action["allocations"]
    assert db.execute(select(AgentExecution).where(AgentExecution.task_id == task["task_id"])).scalars().all()
