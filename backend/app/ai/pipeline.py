"""The LangGraph orchestration graph.

Topology
--------
``planner`` → conditional dispatch to the agents the intent needs:
``supply`` → ``demand`` → ``market`` → ``matching`` → ``logistics`` →
``quality`` (conditional) → ``negotiation`` → ``risk`` → ``recommendation`` →
``approval`` (only when the plan implies a financial commitment) → ``finalize``

Conditional edges do three things: they skip agents the intent does not need,
they skip ``quality`` when there is no photo to assess, and they route to
``failure`` as soon as an agent exhausts its retries.

Every node persists an ``AgentExecution`` row, its ``ToolInvocation`` rows and a
checkpoint inside ``AiTask.checkpoint`` before it returns, so the graph can be
resumed from the database.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from langgraph.graph import END, StateGraph
from sqlalchemy.orm import Session

from app.ai import checkpointing as checkpoints, telemetry as observability
from app.ai.team import AGENTS, AgentOutcome
from app.ai._state import AgentState, json_safe
from app.constants import AI_AWAITING_APPROVAL, AI_COMPLETED, AI_FAILED, AI_RUNNING
from app.core.config import settings
from app.models import AiTask, HumanApproval, ProduceListing, User, utcnow

log = logging.getLogger("agroconnect.ai.graph")

INTENT_PLANS: dict[str, dict[str, Any]] = {
    "price_inquiry": {
        "agents": ["market"],
        "approval": False,
        "reason": "A price question only needs verified market intelligence.",
    },
    "new_listing": {
        "agents": ["supply", "demand", "market", "matching", "logistics", "quality", "risk"],
        "approval": True,
        "reason": (
            "A new listing needs intake validation, demand aggregation, verified market pricing, "
            "ranked matches, transport estimation, an optional quality check and a risk scan."
        ),
    },
    "match_request": {
        "agents": ["demand", "supply", "market", "matching", "logistics", "risk"],
        "approval": True,
        "reason": (
            "A match request needs demand and supply context, market pricing, ranked matches, "
            "transport estimation and a risk scan."
        ),
    },
    "quality_check": {
        "agents": ["quality"],
        "approval": False,
        "reason": "A quality question only needs the image assessment.",
    },
    "food_loss": {
        "agents": ["market", "logistics", "risk"],
        "approval": False,
        "reason": "Rescue questions need market options, transport feasibility and a risk scan.",
    },
    "negotiation": {
        "agents": ["market", "negotiation"],
        "approval": False,
        "reason": "Negotiation needs verified prices and a non-binding structured proposal.",
    },
    "risk_review": {
        "agents": ["risk"],
        "approval": False,
        "reason": "A risk review only needs the risk agent.",
    },
    "general": {
        "agents": ["market", "matching"],
        "approval": False,
        "reason": "An unspecified request gets market intelligence and matching context.",
    },
}

AGENT_NODES: tuple[str, ...] = tuple(AGENTS.keys())
APPROVAL_REQUIRED_ROLES = [
    "farmer", "wholesaler", "retailer", "restaurant", "buyer",
    "cooperative_manager", "admin", "support_officer",
]


# --------------------------------------------------------------------------- #
# runtime
# --------------------------------------------------------------------------- #
@dataclass
class Runtime:
    """Per-execution handles the nodes need (kept out of the serialisable state)."""

    db: Session
    task: AiTask
    user: User | None = None
    publish: bool = True
    step_counter: int = 0
    started_at: float = field(default_factory=time.perf_counter)

    def emit(self, event_type: str, *, agent_name: str | None = None,
             payload: dict[str, Any] | None = None) -> None:
        if self.publish:
            observability.publish(event_type, task=self.task, agent_name=agent_name, payload=payload)

    def refresh_task(self) -> None:
        refreshed = self.db.get(AiTask, self.task.id)
        if refreshed is not None:
            self.task = refreshed


def plan_for_intent(intent: str, state: AgentState) -> dict[str, Any]:
    spec = INTENT_PLANS.get(intent, INTENT_PLANS["general"])
    agents = list(spec["agents"])
    return {
        "intent": intent,
        "agents": agents,
        "approval_expected": bool(spec["approval"]),
        "reason": spec["reason"],
        "conditional": {"quality": "runs only when the listing has an assessable image"},
        "channel": state.get("channel"),
    }


def _quality_applicable(runtime: Runtime, state: AgentState) -> bool:
    if state.get("intent") == "quality_check":
        return True
    context = state.get("context") or {}
    if context.get("image_url"):
        return True
    listing_id = state.get("listing_id")
    if not listing_id:
        supply = (state.get("agent_outputs") or {}).get("supply") or {}
        listing_id = ((supply.get("data") or {}).get("listing") or {}).get("id")
    if not listing_id:
        return False
    listing = runtime.db.get(ProduceListing, listing_id)
    return bool(listing and (listing.primary_photo_url or listing.photos))


def _next_planned_node(runtime: Runtime, state: AgentState) -> str:
    plan = (state.get("plan") or {}).get("agents") or []
    cursor = int(state.get("cursor") or 0)
    while cursor < len(plan):
        name = plan[cursor]
        if name not in AGENTS:
            cursor += 1
            continue
        if name == "quality" and not _quality_applicable(runtime, state):
            cursor += 1
            continue
        return name
    return "recommendation"


# --------------------------------------------------------------------------- #
# nodes
# --------------------------------------------------------------------------- #
def _planner_node(runtime: Runtime):
    def node(state: AgentState) -> dict[str, Any]:
        db = runtime.db
        resumed_plan = (state.get("plan") or {}).get("agents")
        if state.get("resume") and resumed_plan:
            payload = {
                "plan": state["plan"],
                "intent": state.get("intent") or runtime.task.intent,
                "status": AI_RUNNING,
                "cursor": int(state.get("cursor") or 0),
            }
            runtime.task.plan = state["plan"]
            checkpoints.save(db, runtime.task, {**state, **payload}, "planner")
            db.commit()
            runtime.emit("task.resumed", payload={"cursor": payload["cursor"], "intent": payload["intent"]})
            return payload

        from app.ai import llm as llm_module

        requested = state.get("intent") or runtime.task.intent
        provider_meta: dict[str, Any] = {}
        tokens_in = tokens_out = 0
        cost = 0.0
        if not requested or requested == "general" and state.get("message"):
            result = llm_module.classify_intent(
                state.get("message", ""),
                {"channel": state.get("channel"), "user_role": state.get("user_role")},
            )
            intent = result.data.get("intent", "general")
            confidence = float(result.data.get("confidence") or 0.3)
            source = f"llm:{result.provider}"
            reason = result.data.get("reason", "")
            provider_meta = result.meta
            tokens_in, tokens_out, cost = result.tokens_in, result.tokens_out, result.cost_usd
        else:
            from app.ai._state import normalize_intent

            intent = normalize_intent(requested)
            confidence = 1.0
            source = "request"
            reason = "intent supplied by the caller"

        plan = plan_for_intent(intent, state)
        runtime.task.plan = plan
        runtime.task.intent = intent
        runtime.task.status = AI_RUNNING
        runtime.task.started_at = runtime.task.started_at or utcnow()
        payload = {
            "plan": plan,
            "intent": intent,
            "intent_source": source,
            "intent_confidence": round(confidence, 3),
            "intent_reason": reason,
            "cursor": 0,
            "status": AI_RUNNING,
            "provider_meta": provider_meta,
            "tokens_in": int(state.get("tokens_in") or 0) + tokens_in,
            "tokens_out": int(state.get("tokens_out") or 0) + tokens_out,
            "cost_usd": round(float(state.get("cost_usd") or 0) + cost, 8),
        }
        checkpoints.save(db, runtime.task, {**state, **payload}, "planner")
        db.commit()
        runtime.emit("task.started", payload={"intent": intent, "agents": plan["agents"],
                                             "confidence": payload["intent_confidence"]})
        return payload

    return node


def _agent_node(runtime: Runtime, agent_name: str):
    agent = AGENTS[agent_name]

    def node(state: AgentState) -> dict[str, Any]:
        db = runtime.db
        step_index = int(state.get("step_index") or 0)
        execution = observability.start_execution(
            db, runtime.task, agent_name, step_index,
            {
                "intent": state.get("intent"),
                "message": state.get("message"),
                "listing_id": state.get("listing_id"),
                "demand_id": state.get("demand_id"),
                "crop_id": state.get("crop_id"),
                "cursor": state.get("cursor"),
            },
        )
        db.commit()  # durable execution id (also linked by QualityAssessment/RiskAlert rows)

        attempt_state: AgentState = {**state, "current_execution_id": execution.id}
        attempts = 0
        started = time.perf_counter()
        outcome: AgentOutcome | None = None
        last_error: str | None = None
        while attempts <= int(settings.agent_max_retries):
            attempts += 1
            try:
                outcome = agent.run(db, attempt_state)
                elapsed_ms = (time.perf_counter() - started) * 1000
                if elapsed_ms > float(settings.agent_timeout_seconds) * 1000:
                    raise TimeoutError(
                        f"{agent_name} exceeded the {settings.agent_timeout_seconds}s agent budget"
                    )
                last_error = None
                break
            except Exception as exc:  # retry, then surface through the failure edge
                last_error = f"{type(exc).__name__}: {exc}"
                outcome = None
                log.warning("agent %s attempt %s failed: %s", agent_name, attempts, last_error)
                try:
                    db.rollback()
                except Exception:  # pragma: no cover - defensive
                    pass
                runtime.refresh_task()
                db_execution = db.get(type(execution), execution.id)
                if db_execution is not None:
                    execution = db_execution

        duration_ms = int((time.perf_counter() - started) * 1000)
        retries = max(0, attempts - 1)
        plan = (state.get("plan") or {}).get("agents") or []
        cursor = plan.index(agent_name) + 1 if agent_name in plan else int(state.get("cursor") or 0) + 1
        step_next = step_index + 1

        if outcome is None:
            message = last_error or "unknown agent error"
            observability.finish_execution(
                db, execution, output={"agent": agent_name, "status": "failed"},
                tool_calls=[], status="failed", duration_ms=duration_ms,
                retries=retries, error=message,
            )
            runtime.task.error = f"{agent_name}: {message}"[:2000]
            runtime.task.tokens_in = int(runtime.task.tokens_in or 0)
            runtime.task.tokens_out = int(runtime.task.tokens_out or 0)
            error_entry = {"agent": agent_name, "error": message, "retries": retries,
                           "at": utcnow().isoformat()}
            payload = {
                "errors": [*(state.get("errors") or []), error_entry],
                "failed_agent": agent_name,
                "cursor": cursor,
                "step_index": step_next,
                "current_agent": agent_name,
                "current_execution_id": None,
                "status": AI_FAILED,
            }
            checkpoints.save(db, runtime.task, {**state, **payload}, agent_name, status=AI_FAILED)
            db.commit()
            runtime.emit("agent.failed", agent_name=agent_name,
                         payload={"error": message, "retries": retries, "duration_ms": duration_ms})
            return payload

        observability.finish_execution(
            db, execution,
            output=outcome.output,
            tool_calls=outcome.tool_calls,
            status="success" if outcome.status in {"ok", "needs_review"} else outcome.status,
            duration_ms=duration_ms,
            tokens_in=outcome.tokens_in,
            tokens_out=outcome.tokens_out,
            cost_usd=outcome.cost_usd,
            retries=retries,
            error=None,
        )
        runtime.task.tokens_in = int(runtime.task.tokens_in or 0) + int(outcome.tokens_in or 0)
        runtime.task.tokens_out = int(runtime.task.tokens_out or 0) + int(outcome.tokens_out or 0)
        runtime.task.cost_usd = round(float(runtime.task.cost_usd or 0) + float(outcome.cost_usd or 0), 8)

        payload: dict[str, Any] = {
            "agent_outputs": {**(state.get("agent_outputs") or {}), agent_name: outcome.output},
            "tool_trace": [*(state.get("tool_trace") or []), *outcome.tool_calls],
            "tokens_in": int(state.get("tokens_in") or 0) + int(outcome.tokens_in or 0),
            "tokens_out": int(state.get("tokens_out") or 0) + int(outcome.tokens_out or 0),
            "cost_usd": round(float(state.get("cost_usd") or 0) + float(outcome.cost_usd or 0), 8),
            "provider_meta": outcome.provider_meta or state.get("provider_meta") or {},
            "cursor": cursor,
            "step_index": step_next,
            "current_agent": agent_name,
            "current_execution_id": execution.id,
        }
        payload.update(json_safe(outcome.updates or {}))
        checkpoints.save(db, runtime.task, {**state, **payload}, agent_name)
        db.commit()
        runtime.emit(
            "agent.completed",
            agent_name=agent_name,
            payload={
                "status": outcome.status,
                "summary": outcome.output.get("summary"),
                "confidence": outcome.output.get("confidence"),
                "duration_ms": duration_ms,
                "tool_calls": len(outcome.tool_calls),
                "step_index": step_index,
            },
        )
        return payload

    return node


def _recommendation_node(runtime: Runtime):
    inner = _agent_node(runtime, "recommendation")

    def node(state: AgentState) -> dict[str, Any]:
        payload = inner(state)
        if payload.get("failed_agent"):
            return payload
        plan = (state.get("plan") or {}).get("agents") or []
        payload["cursor"] = len(plan)
        return payload

    return node


def _approval_node(runtime: Runtime):
    def node(state: AgentState) -> dict[str, Any]:
        db = runtime.db
        proposed = state.get("proposed_order") or {}
        if not proposed:
            return {"status": AI_RUNNING, "approvals": state.get("approvals") or []}
        alternatives = [
            {
                "demand_id": alternative.get("demand_id"),
                "demand_reference": alternative.get("demand_reference"),
                "buyer_id": alternative.get("buyer_id"),
                "score": alternative.get("score"),
            }
            for alternative in ((state.get("recommendation_brief") or {}).get("alternatives") or [])
        ]
        title = (
            f"Approve order: {proposed.get('quantity')} {proposed.get('unit')} "
            f"{proposed.get('crop_name')} to {proposed.get('demand_reference')}"
        )
        summary = (
            f"AI proposes an order of {proposed.get('quantity_kg')} kg at "
            f"{proposed.get('unit_price')} {proposed.get('currency')}/{proposed.get('unit')} "
            f"(subtotal {proposed.get('subtotal')}, logistics {proposed.get('logistics_cost')}, "
            f"platform fee {proposed.get('platform_fee')}, total {proposed.get('total')}). "
            f"Match score {proposed.get('match_score')}. Price basis: {proposed.get('price_basis')}."
        )
        approval = HumanApproval(
            task_pk=runtime.task.id,
            task_id=runtime.task.task_id,
            kind="order_creation",
            title=title[:200],
            summary=summary,
            proposed_action=json_safe(proposed),
            alternatives=json_safe(alternatives),
            status="pending",
            required_roles=APPROVAL_REQUIRED_ROLES,
            requested_by="agent",
        )
        db.add(approval)
        db.flush()
        runtime.task.approval_required = True
        runtime.task.approval_id = approval.id
        runtime.task.status = AI_AWAITING_APPROVAL
        payload = {
            "approvals": [*(state.get("approvals") or []), {
                "approval_id": approval.id,
                "kind": approval.kind,
                "title": approval.title,
                "status": approval.status,
                "proposed_action": json_safe(proposed),
                "alternatives": json_safe(alternatives),
            }],
            "status": AI_AWAITING_APPROVAL,
        }
        checkpoints.save(db, runtime.task, {**state, **payload}, "approval", status=AI_AWAITING_APPROVAL)
        db.commit()
        runtime.emit("approval.requested", payload={"approval_id": approval.id, "title": approval.title,
                                                    "total": proposed.get("total")})
        return payload

    return node


def _failure_node(runtime: Runtime):
    def node(state: AgentState) -> dict[str, Any]:
        errors = state.get("errors") or []
        message = errors[-1].get("error") if errors else "agent failure"
        runtime.task.status = AI_FAILED
        runtime.task.error = (runtime.task.error or message)[:2000]
        payload = {"status": AI_FAILED, "cursor": len((state.get("plan") or {}).get("agents") or [])}
        checkpoints.save(db=runtime.db, task=runtime.task, state={**state, **payload}, node_name="failure",
                         status=AI_FAILED)
        runtime.db.commit()
        runtime.emit("task.failed", payload={"errors": errors})
        return payload

    return node


def build_result(state: AgentState, task: AiTask, *, status: str) -> dict[str, Any]:
    outputs = state.get("agent_outputs") or {}
    recommendation_data = (outputs.get("recommendation") or {}).get("data") or state.get("recommendation_brief") or {}
    market = (outputs.get("market") or {}).get("data") or {}
    matching = (outputs.get("matching") or {}).get("data") or {}
    summary = recommendation_data.get("summary") or recommendation_data.get("action")
    if not summary:
        summary = (outputs.get("market") or {}).get("summary") or "Task processed."
    return {
        "task_id": task.task_id,
        "intent": state.get("intent"),
        "intent_source": state.get("intent_source"),
        "intent_confidence": state.get("intent_confidence"),
        "status": status,
        "summary": summary,
        "action": recommendation_data.get("action"),
        "recommendation": recommendation_data,
        "proposed_order": state.get("proposed_order"),
        "approvals": state.get("approvals") or [],
        "matches": matching.get("matches") or [],
        "market": market,
        "supply": (outputs.get("supply") or {}).get("data") or {},
        "demand": (outputs.get("demand") or {}).get("data") or {},
        "logistics": (outputs.get("logistics") or {}).get("data") or {},
        "quality": (outputs.get("quality") or {}).get("data") or {},
        "negotiation": (outputs.get("negotiation") or {}).get("data") or state.get("negotiation_proposal") or {},
        "risk": (outputs.get("risk") or {}).get("data") or {},
        "agents": {
            name: {
                "status": output.get("status"),
                "summary": output.get("summary"),
                "confidence": output.get("confidence"),
                "disclosures": output.get("disclosures") or [],
            }
            for name, output in outputs.items()
        },
        "provenance": recommendation_data.get("provenance") or [],
        "disclosures": recommendation_data.get("disclosures") or [],
        "plan": state.get("plan") or {},
        "provider": state.get("provider_meta") or {},
        "tokens": {
            "tokens_in": int(state.get("tokens_in") or 0),
            "tokens_out": int(state.get("tokens_out") or 0),
            "cost_usd": round(float(state.get("cost_usd") or 0), 8),
        },
        "errors": state.get("errors") or [],
        "is_demo": bool(task.is_demo),
        "finished_at": utcnow().isoformat(),
    }


def _finalize_node(runtime: Runtime):
    def node(state: AgentState) -> dict[str, Any]:
        db = runtime.db
        task = runtime.task
        failed = bool(state.get("failed_agent")) or state.get("status") == AI_FAILED
        if failed:
            status = AI_FAILED
        elif state.get("requires_approval") and state.get("proposed_order"):
            status = AI_AWAITING_APPROVAL
        else:
            status = AI_COMPLETED
        result = build_result(state, task, status=status)
        task.result = json_safe(result)
        task.status = status
        task.started_at = task.started_at or utcnow()
        task.finished_at = utcnow()
        started = task.started_at
        if started is not None and started.tzinfo is None:
            started = started.replace(tzinfo=utcnow().tzinfo)
        if started is not None:
            task.duration_ms = int((task.finished_at - started).total_seconds() * 1000)
        task.tokens_in = int(state.get("tokens_in") or 0)
        task.tokens_out = int(state.get("tokens_out") or 0)
        task.cost_usd = round(float(state.get("cost_usd") or 0), 8)
        if failed:
            task.error = (task.error or "agent failure")[:2000]
        payload = {"status": status, "recommendation": result.get("recommendation") or {}}
        checkpoints.save(db, task, {**state, **payload}, "finalize", status=status)
        db.commit()
        runtime.emit(
            "task.awaiting_approval" if status == AI_AWAITING_APPROVAL else
            "task.failed" if status == AI_FAILED else "task.completed",
            payload={"status": status, "summary": result.get("summary"),
                     "approval_required": task.approval_required,
                     "duration_ms": task.duration_ms,
                     "tokens": result.get("tokens")},
        )
        return payload

    return node


# --------------------------------------------------------------------------- #
# routing
# --------------------------------------------------------------------------- #
def _route_from_planner(runtime: Runtime):
    def route(state: AgentState) -> str:
        if state.get("failed_agent"):
            return "failure"
        return _next_planned_node(runtime, state)

    return route


def _route_after_agent(runtime: Runtime):
    def route(state: AgentState) -> str:
        if state.get("failed_agent"):
            return "failure"
        return _next_planned_node(runtime, state)

    return route


def _route_after_recommendation(state: AgentState) -> str:
    if state.get("failed_agent"):
        return "failure"
    if state.get("requires_approval") and state.get("proposed_order"):
        return "approval"
    return "finalize"


def build_graph(runtime: Runtime):
    """Compile the state graph for one execution."""
    builder = StateGraph(AgentState)
    builder.add_node("planner", _planner_node(runtime))
    for name in AGENT_NODES:
        if name == "recommendation":
            continue
        builder.add_node(name, _agent_node(runtime, name))
    builder.add_node("recommendation", _recommendation_node(runtime))
    builder.add_node("approval", _approval_node(runtime))
    builder.add_node("failure", _failure_node(runtime))
    builder.add_node("finalize", _finalize_node(runtime))

    builder.set_entry_point("planner")

    destinations = {name: name for name in AGENT_NODES}
    destinations.update({"approval": "approval", "failure": "failure", "finalize": "finalize",
                         "recommendation": "recommendation"})
    builder.add_conditional_edges("planner", _route_from_planner(runtime), destinations)
    for name in AGENT_NODES:
        if name == "recommendation":
            continue
        builder.add_conditional_edges(name, _route_after_agent(runtime), destinations)
    builder.add_conditional_edges(
        "recommendation", _route_after_recommendation,
        {"approval": "approval", "failure": "failure", "finalize": "finalize"},
    )
    builder.add_edge("approval", "finalize")
    builder.add_edge("failure", "finalize")
    builder.add_edge("finalize", END)
    return builder.compile()


def graph_topology() -> dict[str, Any]:
    """Static description of the graph for ``GET /ai/health``."""
    return {
        "entry": "planner",
        "agents": list(AGENT_NODES),
        "nodes": ["planner", *AGENT_NODES, "approval", "failure", "finalize"],
        "edges": [
            "planner -> (conditional) first planned agent",
            "each agent -> (conditional) next planned agent | failure",
            "recommendation -> (conditional) approval | finalize",
            "approval -> finalize",
            "failure -> finalize",
            "finalize -> END",
        ],
        "intent_plans": {intent: plan["agents"] for intent, plan in INTENT_PLANS.items()},
        "approval_intents": [intent for intent, plan in INTENT_PLANS.items() if plan["approval"]],
        "state_type": "app.ai.state.AgentState (TypedDict, JSON-safe)",
        "checkpoint_backend": settings.agent_checkpoint_backend,
    }
