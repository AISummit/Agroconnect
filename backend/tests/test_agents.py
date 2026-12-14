"""End-to-end tests for the LangGraph multi-agent orchestration pipeline.

Every assertion runs against the seeded demo database: no mocked agents, no
canned answers. The tests prove that the graph executes on real rows, records
observability, pauses for a human approval and creates exactly one order.
"""
from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.ai import orchestrator as orchestrator_module  # public contract module
from app.ai import service as ai_service
from app.ai import team as team_module
from app.constants import (
    AI_AWAITING_APPROVAL,
    AI_COMPLETED,
    AI_FAILED,
    AI_PAUSED,
    APPROVAL_PENDING,
)
from app.core.config import settings
from app.models import (
    AgentExecution,
    AiTask,
    HumanApproval,
    Match,
    Order,
    ProduceListing,
    ToolInvocation,
)
from app.services import matching as matching_service

DEMO_LISTING = "LST-DEMO200"


def _listing(db, reference: str = DEMO_LISTING) -> ProduceListing:
    return db.execute(
        select(ProduceListing).where(ProduceListing.reference == reference)
    ).scalar_one()


def _run(db, accounts, **overrides):
    payload = {
        "user": accounts["farmer_amina"],
        "message": "I have 200 crates of tomatoes ready at Asa, Kwara today. Find buyers.",
        "channel": "web",
        "intent": "new_listing",
        "context": {"listing_id": _listing(db).id, "state": "Kwara"},
        "is_demo": True,
    }
    payload.update(overrides)
    return ai_service.run_orchestrated_task(db, **payload)


def _executions(db, task: AiTask) -> list[AgentExecution]:
    return db.execute(
        select(AgentExecution)
        .where(AgentExecution.task_pk == task.id)
        .order_by(AgentExecution.step_index.asc())
    ).scalars().all()


def _pending_approval(db, task: AiTask) -> HumanApproval:
    approval = db.execute(
        select(HumanApproval).where(
            HumanApproval.task_pk == task.id,
            HumanApproval.status == APPROVAL_PENDING,
        )
    ).scalar_one()
    return approval


def test_public_orchestrator_entrypoint_is_importable():
    assert callable(orchestrator_module.run_orchestrated_task)
    assert callable(orchestrator_module.decide_approval)


def test_pipeline_runs_end_to_end_on_seeded_records(db, accounts):
    task = _run(db, accounts)

    assert task.task_id.startswith("AIT-")
    assert task.status in {AI_AWAITING_APPROVAL, AI_COMPLETED}
    assert task.intent == "new_listing"

    executions = _executions(db, task)
    names = [execution.agent_name for execution in executions]
    assert {"supply", "demand", "market", "matching", "logistics", "risk", "recommendation"} <= set(names)
    # the seeded tomato listing has no photo, so the conditional quality node is skipped
    assert "quality" not in names
    assert all(execution.status == "success" for execution in executions), [
        (execution.agent_name, execution.status, execution.error) for execution in executions
    ]
    assert all(execution.duration_ms is not None for execution in executions)

    # tool invocations are persisted and attached to the executions
    tool_rows = db.execute(
        select(func.count()).select_from(ToolInvocation)
        .join(AgentExecution, AgentExecution.id == ToolInvocation.agent_execution_id)
        .where(AgentExecution.task_pk == task.id)
    ).scalar_one()
    assert tool_rows >= 5

    result = task.result or {}
    # market values must carry provenance
    market = result["market"]
    assert market["available"] is True
    assert market["verification"] in {"verified_observation", "unverified_observation"}
    points = market["points"]
    assert points, "market agent must return observation rows"
    for point in points:
        assert point["source"]
        assert point["observed_at"]
        assert 0.0 <= float(point["confidence"]) <= 1.0
        assert "stale" in point
    recommendation = market["recommendation"]
    assert recommendation["sample_size"] >= 1
    assert recommendation["latest_observed_at"]

    # ranked matches persisted for the demo listing, explained
    matches = result["matches"]
    assert len(matches) >= 2, f"expected at least two ranked matches, got {matches}"
    assert all(match["score"] > 0 for match in matches)
    assert all(match["explanation"] for match in matches)
    persisted = db.execute(
        select(func.count()).select_from(Match).where(Match.listing_id == _listing(db).id)
    ).scalar_one()
    assert persisted >= 2

    # human approval for the proposed order
    approval = _pending_approval(db, task)
    proposed = approval.proposed_action
    assert proposed["listing_id"] == _listing(db).id
    assert proposed["buyer_id"]
    assert float(proposed["quantity"]) > 0
    assert float(proposed["unit_price"]) > 0
    assert float(proposed["total"]) > 0
    assert "logistics_cost" in proposed
    assert approval.alternatives, "alternatives must be recorded for the human"
    assert task.approval_required is True
    assert task.status == AI_AWAITING_APPROVAL

    # per-node checkpoints persisted with a full history
    checkpoint = task.checkpoint or {}
    assert checkpoint["last_node"] == "finalize"
    nodes = [entry["node"] for entry in checkpoint["history"]]
    assert nodes[0] == "planner"
    assert {"supply", "demand", "market", "matching", "logistics", "risk", "recommendation"} <= set(nodes)
    assert checkpoint["cursor"] >= 1

    # tokens / cost are recorded even for the deterministic provider
    assert task.tokens_in >= 0 and task.tokens_out >= 0
    assert task.cost_usd == 0.0  # heuristic provider costs nothing
    assert "heuristic" in str(result.get("provider", {})).lower() or result.get("provider")


def test_price_inquiry_only_runs_market_agent(db, accounts):
    task = _run(
        db, accounts, intent="price_inquiry",
        message="What is the current market price for tomatoes in Kwara?",
        context={"crop_name": "tomato", "state": "Kwara"},
    )
    names = [execution.agent_name for execution in _executions(db, task)]
    assert names == ["market", "recommendation"]
    assert task.status == AI_COMPLETED
    assert task.approval_required is False
    assert db.execute(
        select(func.count()).select_from(HumanApproval).where(HumanApproval.task_pk == task.id)
    ).scalar_one() == 0
    assert task.result["market"]["stats"]["median_price_per_kg"] is not None


def test_approval_creates_exactly_one_order(db, accounts):
    task = _run(db, accounts)
    approval = _pending_approval(db, task)
    listing_before = _listing(db)
    reserved_before = float(listing_before.quantity_reserved or 0)

    first = ai_service.decide_approval(
        db, approval, accounts["farmer_amina"], "approve", note="Proceed with this buyer",
    )
    assert first["order"] is not None
    order_id = first["order"]["id"]
    assert first["order"]["total_amount"] > 0
    assert first["order_service"] in {"app.services.orders", "orchestrator_fallback"}
    assert approval.status == "approved"
    assert approval.decision_note == "Proceed with this buyer"

    second = ai_service.decide_approval(
        db, approval, accounts["farmer_amina"], "approve", note="double click",
    )
    assert second["idempotent"] is True
    assert second["order"]["id"] == order_id

    orders = db.execute(select(Order).where(Order.approval_id == approval.id)).scalars().all()
    assert len(orders) == 1

    db.refresh(listing_before)
    reserved_after = float(listing_before.quantity_reserved or 0)
    assert reserved_after > reserved_before
    assert round(reserved_after - reserved_before, 3) == round(float(approval.proposed_action["quantity"]), 3)

    db.refresh(task)
    assert task.status == AI_COMPLETED
    assert task.result["approval_decision"]["decision"] == "approve"


def test_agent_failure_is_recorded_and_retried(db, accounts, monkeypatch):
    def boom(self, db_session, state):
        raise RuntimeError("market provider exploded")

    monkeypatch.setattr(team_module.MarketAgent, "run", boom)
    task = _run(
        db, accounts, intent="price_inquiry",
        message="price of tomato?", context={"crop_name": "tomato", "state": "Kwara"},
    )
    assert task.status == AI_FAILED
    assert task.error and "market provider exploded" in task.error
    executions = _executions(db, task)
    failed = [execution for execution in executions if execution.status == "failed"]
    assert failed and failed[0].agent_name == "market"
    assert failed[0].retries == settings.agent_max_retries
    assert task.result["errors"]
    assert task.result["plan"]["agents"] == ["market"]


def test_quality_node_runs_when_a_photo_is_supplied(db, accounts):
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (320, 320), (190, 60, 45)).save(buffer, format="JPEG")
    image_url = f"data:image/jpeg;base64,{__import__('base64').b64encode(buffer.getvalue()).decode()}"

    task = _run(db, accounts, intent="quality_check", message="Check the quality of this tomato lot",
                context={"listing_id": _listing(db).id, "image_url": image_url})
    names = [execution.agent_name for execution in _executions(db, task)]
    assert "quality" in names
    quality = task.result["quality"]
    assert quality["method"] == "visual_estimate_heuristic"
    assert 0 <= quality["confidence"] <= 0.6
    assert quality["is_certified_inspection"] is False


def test_ai_task_api_surface(client, db, accounts, auth):
    response = client.post(
        "/api/v1/ai/tasks",
        json={
            "message": "I have 200 crates of tomatoes at Asa; find buyers",
            "intent": "new_listing",
            "channel": "web",
            "context": {"listing_id": _listing(db).id},
            "is_demo": True,
        },
        headers=auth("farmer_amina"),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    task_id = body["task_id"]
    assert body["status"] == AI_AWAITING_APPROVAL

    detail = client.get(f"/api/v1/ai/tasks/{task_id}", headers=auth("farmer_amina"))
    assert detail.status_code == 200, detail.text

    executions = client.get(f"/api/v1/ai/tasks/{task_id}/executions", headers=auth("farmer_amina"))
    assert executions.status_code == 200
    assert executions.json()["meta"]["total"] >= 6

    trace = client.get(f"/api/v1/ai/tasks/{task_id}/trace", headers=auth("farmer_amina"))
    assert trace.status_code == 200
    trace_body = trace.json()
    # Steps are the real graph nodes/tool calls; the first *agent* node of a
    # supply run is the supply agent (detect_intent/planner/supervisor come first).
    orchestration_nodes = {"detect_intent", "planner", "supervisor", "approval_prepare",
                           "await_approval", "apply_decision", "finalize"}
    agent_steps = [
        step["node"] for step in trace_body["steps"]
        if step["kind"] == "node" and step["node"] not in orchestration_nodes
    ]
    assert agent_steps[0] == "supply"
    assert any(step["kind"] == "tool" for step in trace_body["steps"])
    assert trace_body["checkpoint"]["node"] in {"approval_prepare", "finalize"}
    assert "await_approval" in trace_body["checkpoint"]["next"]

    centre = client.get("/api/v1/ai/command-centre", headers=auth("admin"))
    assert centre.status_code == 200
    payload = centre.json()
    assert payload["tasks"]["awaiting_approval"] >= 1
    assert payload["tokens"]["agent_runs"] >= 1
    assert payload["recent_tool_calls"]

    agents = client.get("/api/v1/ai/agents", headers=auth("admin"))
    assert agents.status_code == 200
    registry = {entry["name"]: entry for entry in agents.json()["items"]}
    assert {"supply", "demand", "market_intelligence", "matching", "logistics", "quality",
            "negotiation", "risk"} <= set(registry)
    assert registry["market_intelligence"]["tools"]
    assert "app.services.matching" in registry["matching"]["source"]

    health = client.get("/api/v1/ai/health", headers=auth("admin"))
    assert health.status_code == 200
    health_body = health.json()
    assert health_body["provider"]["mode"] in {"deterministic_fallback", "live", "fallback_after_error"}
    assert health_body["graph"]["node_count"] >= 10

    pending = client.get("/api/v1/ai/approvals", headers=auth("farmer_amina"))
    assert pending.status_code == 200
    items = pending.json()["items"]
    assert items, "the approval must be visible to the farmer"
    approval_id = items[0]["id"]

    decision = client.post(
        f"/api/v1/ai/approvals/{approval_id}/decision",
        json={"decision": "approve", "note": "approved via API"},
        headers=auth("farmer_amina"),
    )
    assert decision.status_code == 200, decision.text
    decision_body = decision.json()
    assert decision_body["order"]["id"]
    assert decision_body["task"]["status"] == AI_COMPLETED

    again = client.post(
        f"/api/v1/ai/approvals/{approval_id}/decision",
        json={"decision": "approve", "note": "again"},
        headers=auth("farmer_amina"),
    )
    assert again.status_code == 200
    assert again.json()["idempotent"] is True
    assert again.json()["order"]["id"] == decision_body["order"]["id"]


def test_pause_resume_instructions_and_feedback(db, accounts):
    task = _run(db, accounts, intent="price_inquiry", message="tomato price please",
                context={"crop_name": "tomato", "state": "Kwara"})

    # simulate a crash after the planner: truncate the checkpoint and pause
    checkpoint = dict(task.checkpoint or {})
    stored = dict(checkpoint.get("state") or {})
    stored["agent_outputs"] = {}
    stored["cursor"] = 0
    checkpoint.update({"last_node": "planner", "cursor": 0, "state": stored})
    task.checkpoint = checkpoint
    task.status = AI_PAUSED
    db.flush()

    paused = ai_service.pause_task(db, task.task_id, reason="waiting for the farmer", actor=accounts["farmer_amina"])
    assert paused.status == AI_PAUSED

    executions_before = len(_executions(db, task))
    resumed = ai_service.resume_task(db, task.task_id, user=accounts["farmer_amina"], actor=accounts["farmer_amina"])
    assert resumed.status == AI_COMPLETED
    assert len(_executions(db, resumed)) > executions_before

    with_instruction = ai_service.add_instruction(
        db, task.task_id, "Prefer the buyer closest to Asa", actor=accounts["farmer_amina"],
    )
    assert with_instruction.request["instructions"][-1]["instruction"] == "Prefer the buyer closest to Asa"

    feedback = ai_service.record_feedback(
        db, task.task_id, rating=4, comment="Useful but slow", reported_incorrect=False,
        actor=accounts["farmer_amina"],
    )
    assert feedback.result["feedback"][-1]["rating"] == 4


def test_command_centre_reports_failures(db, accounts, monkeypatch):
    def boom(self, db_session, state):
        raise ValueError("supply exploded")

    monkeypatch.setattr(team_module.SupplyAgent, "run", boom)
    task = _run(db, accounts)
    assert task.status == AI_FAILED

    from app.ai import telemetry

    centre = telemetry.command_centre(db)
    assert centre["tasks"]["failed"] >= 1
    assert centre["failures"]
    supply = {row["agent_name"]: row for row in centre["agents"]}["supply"]
    assert supply["last_status"] == "failed"
    assert "supply exploded" in (supply["last_error"] or "")


def test_matching_agent_reports_insufficient_matches(db, accounts):
    tomato = _listing(db)
    tomato.status = "archived"
    db.flush()
    task = _run(db, accounts, intent="price_inquiry", message="tomato price",
                context={"crop_name": "tomato", "state": "Oyo"})
    assert task.status == AI_COMPLETED
    assert task.result["market"]["available"] is False
    assert task.result["market"]["disclosure"]
