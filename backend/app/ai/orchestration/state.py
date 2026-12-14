"""Typed LangGraph state for the AGROCONNECT multi-agent orchestrator.

The graph is a ``StateGraph`` over :class:`OrchestratorState`. Every field is
JSON-serialisable on purpose: LangGraph checkpoints the state (``MemorySaver``
in-process) and the orchestrator mirrors each step into
``AiTask.checkpoint`` so a suspended run can be inspected after a restart.

Although ``AiTask`` lives in the shared model layer, the *run* is driven by the
LangGraph checkpointer: ``AiTask`` is the durable, queryable checkpoint carrier
(step, plan, agent outputs, pending approval) while LangGraph owns the live
suspend/resume cursor used by :func:`langgraph.types.interrupt`.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, TypedDict

# --------------------------------------------------------------------------- #
# Agents
# --------------------------------------------------------------------------- #
AGENT_SUPPLY = "supply"
AGENT_DEMAND = "demand"
AGENT_MARKET = "market_intelligence"
AGENT_MATCHING = "matching"
AGENT_LOGISTICS = "logistics"
AGENT_QUALITY = "quality"
AGENT_NEGOTIATION = "negotiation"
AGENT_RISK = "risk"

AGENT_NAMES: tuple[str, ...] = (
    AGENT_SUPPLY,
    AGENT_DEMAND,
    AGENT_MARKET,
    AGENT_MATCHING,
    AGENT_LOGISTICS,
    AGENT_QUALITY,
    AGENT_NEGOTIATION,
    AGENT_RISK,
)

#: Node names inside the compiled graph (agents + orchestration nodes).
NODE_DETECT_INTENT = "detect_intent"
NODE_PLAN = "planner"  # node names must differ from state keys
NODE_SUPERVISOR = "supervisor"
NODE_APPROVAL_PREPARE = "approval_prepare"
NODE_AWAIT_APPROVAL = "await_approval"
NODE_APPLY_DECISION = "apply_decision"
NODE_FINALIZE = "finalize"

ORCHESTRATION_NODES: tuple[str, ...] = (
    NODE_DETECT_INTENT,
    NODE_PLAN,
    NODE_SUPERVISOR,
    NODE_APPROVAL_PREPARE,
    NODE_AWAIT_APPROVAL,
    NODE_APPLY_DECISION,
    NODE_FINALIZE,
)

#: Human-readable responsibilities surfaced by ``GET /ai/agents``.
AGENT_RESPONSIBILITIES: dict[str, str] = {
    AGENT_SUPPLY: "Reads the farmer's own listings and quantifies the stock that is actually unreserved.",
    AGENT_DEMAND: "Finds open buyer demand for the crop and region, with buyer identity and timing.",
    AGENT_MARKET: "Aggregates verified MarketPriceObservation rows only, always with source/observed_at/confidence/is_demo/stale.",
    AGENT_MATCHING: "Scores supply against demand with app.services.matching (explainable weights, blocker list).",
    AGENT_LOGISTICS: "Quotes transport with the documented cost rules and only claims availability when a confirmed VehicleAvailability window matches.",
    AGENT_QUALITY: "Assesses grade/loss risk from listing metadata; labelled heuristic when no vision provider is configured.",
    AGENT_NEGOTIATION: "Derives a fair offer range from verified observations (never invents a price).",
    AGENT_RISK: "Produces review flags (expiry, price deviation, availability gap, verification) - flags, never accusations.",
}

#: Tools each agent is expected to call (documented in the registry).
AGENT_TOOLS: dict[str, tuple[str, ...]] = {
    AGENT_SUPPLY: ("supply.list_farmer_stock",),
    AGENT_DEMAND: ("demand.open_for_crop",),
    AGENT_MARKET: ("market.verified_observations",),
    AGENT_MATCHING: ("matching.rank_and_persist",),
    AGENT_LOGISTICS: ("logistics.transport_estimate", "logistics.confirmed_availability"),
    AGENT_QUALITY: ("quality.metadata_heuristic",),
    AGENT_NEGOTIATION: ("negotiation.fair_range",),
    AGENT_RISK: ("risk.evaluate_flags",),
}

#: Provenance: the module(s) that actually compute each agent's facts, so the
#: registry can say where a number came from instead of only what it claims.
AGENT_SOURCES: dict[str, str] = {
    AGENT_SUPPLY: "app.ai.orchestration.agents.supply (produce_listings rows for the requesting farmer)",
    AGENT_DEMAND: "app.ai.orchestration.agents.demand (open demand_requests rows)",
    AGENT_MARKET: "app.ai.orchestration.agents.market -> app.services.market (verified MarketPriceObservation rows)",
    AGENT_MATCHING: "app.ai.orchestration.agents.matching -> app.services.matching (score_pair/upsert_match)",
    AGENT_LOGISTICS: "app.ai.orchestration.agents.logistics -> app.services.logistics (transport rules + vehicle_availability)",
    AGENT_QUALITY: "app.ai.orchestration.agents.quality (listing metadata heuristic; no vision provider called)",
    AGENT_NEGOTIATION: "app.ai.orchestration.agents.negotiation -> app.services.market (observed price range only)",
    AGENT_RISK: "app.ai.orchestration.agents.risk -> app.services.risk (risk alerts/flags)",
}


# --------------------------------------------------------------------------- #
# State
# --------------------------------------------------------------------------- #
class AgentError(TypedDict, total=False):
    agent: str
    error: str
    error_type: str
    attempts: int
    duration_ms: int


class OrchestratorState(TypedDict, total=False):
    """Everything a node may read or write. All values are JSON-safe."""

    task_id: str            # business reference (AIT-...)
    task_pk: str            # AiTask.id
    thread_id: str          # LangGraph thread / checkpoint key
    run_id: str             # increments on retry; keeps approvals idempotent
    user_id: str
    user_role: str
    user_name: str
    message: str
    channel: str
    request_context: dict[str, Any]
    instructions: list[str]
    intent: dict[str, Any]
    plan: dict[str, Any]
    context_facts: dict[str, Any]
    current_agent: str
    agent_results: dict[str, Any]
    errors: list[AgentError]
    proposal: dict[str, Any]
    approval_id: str
    approval_required: bool
    decision: dict[str, Any]
    orders: list[dict[str, Any]]
    final_status: str
    summary: str
    tokens_in: int
    tokens_out: int
    cost_usd: float
    retries: int
    started_at: str
    deadline_epoch: float
    step_index: int
    provider: dict[str, Any]


def iso_now() -> str:
    from app.models import utcnow

    return utcnow().isoformat()


def json_safe(value: Any, *, depth: int = 0) -> Any:
    """Project arbitrary node output into JSON-safe primitives."""
    if depth > 8:
        return str(value)
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): json_safe(v, depth=depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(v, depth=depth + 1) for v in value]
    try:
        from decimal import Decimal

        if isinstance(value, Decimal):
            return float(value)
    except Exception:  # pragma: no cover - defensive
        pass
    return str(value)


def new_state(
    *,
    task,
    user,
    message: str,
    channel: str,
    request_context: dict | None = None,
    instructions: list[str] | None = None,
    thread_id: str,
    run_id: str,
    provider_meta: dict,
    budget_seconds: float,
) -> OrchestratorState:
    import time

    state: OrchestratorState = {
        "task_id": task.task_id,
        "task_pk": task.id,
        "thread_id": thread_id,
        "run_id": run_id,
        "user_id": user.id,
        "user_role": user.role,
        "user_name": user.full_name,
        "message": message,
        "channel": channel,
        "request_context": json_safe(request_context or {}),
        "instructions": list(instructions or []),
        "intent": {},
        "plan": {},
        "context_facts": {},
        "current_agent": "",
        "agent_results": {},
        "errors": [],
        "proposal": {},
        "approval_id": "",
        "approval_required": False,
        "decision": {},
        "orders": [],
        "final_status": "running",
        "summary": "",
        "tokens_in": 0,
        "tokens_out": 0,
        "cost_usd": 0.0,
        "retries": 0,
        "started_at": iso_now(),
        "deadline_epoch": time.time() + float(budget_seconds),
        "step_index": 0,
        "provider": json_safe(provider_meta),
    }
    return state
