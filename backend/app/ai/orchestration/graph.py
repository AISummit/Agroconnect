"""The LangGraph orchestration graph.

Topology (all nodes are real, all edges are typed)::

    START
      -> detect_intent            (provider.classify_intent over the message + DB crops/states)
      -> plan                     (provider.plan over live DB facts: stock, demand, observations)
      -> supervisor  <---------------------------+
           |  conditional edge on plan.remaining |
           +--> supply / demand / market / matching / logistics / quality / negotiation / risk
           |                                        (each node returns to supervisor)
           +--> approval_prepare  (builds the structured proposal, writes HumanApproval)
                  | conditional edge: allocations found?
                  +--> await_approval  (langgraph.types.interrupt - the run really suspends)
                         -> apply_decision  (creates orders exactly once via app/ai/orchestration/orders.py)
                  +--> finalize
      -> finalize -> END

Failure handling: every agent node retries ``settings.agent_max_retries`` times,
records each attempt as an ``AgentExecution`` row (duration, retries, error) and,
on final failure, keeps going so the task still returns a *partial* result.

Checkpoints: LangGraph's ``MemorySaver`` owns the live suspend/resume cursor;
``AiTask.checkpoint`` mirrors each step so the run is inspectable (and the
approval can be re-derived) after a process restart.
"""
from __future__ import annotations

import json
import time
from typing import Any, Callable

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.orchestration import tools
from app.ai.orchestration.agents import AgentContext, get_agent
from app.ai.orchestration.observability import ExecutionTracker, estimate_cost, save_checkpoint
from app.ai.orchestration.orders import create_orders_from_approval
from app.ai.orchestration.providers import LLMProvider, get_provider
from app.ai.orchestration.state import (
    AGENT_MARKET,
    AGENT_MATCHING,
    AGENT_NEGOTIATION,
    AGENT_NAMES,
    NODE_APPLY_DECISION,
    NODE_APPROVAL_PREPARE,
    NODE_AWAIT_APPROVAL,
    NODE_DETECT_INTENT,
    NODE_FINALIZE,
    NODE_PLAN,
    NODE_SUPERVISOR,
    OrchestratorState,
    iso_now,
    json_safe,
    new_state,
)
from app.constants import (
    AI_AWAITING_APPROVAL,
    AI_CANCELLED,
    AI_COMPLETED,
    AI_FAILED,
    AI_PAUSED,
    AI_REJECTED,
    AI_RUNNING,
    APPROVAL_APPROVED,
    APPROVAL_ESCALATED,
    APPROVAL_MODIFIED,
    APPROVAL_PAUSED,
    APPROVAL_PENDING,
    APPROVAL_REJECTED,
)
from app.core.config import settings
from app.core.db import SessionLocal
from app.models import (
    AgentExecution,
    AiTask,
    DemandRequest,
    HumanApproval,
    Order,
    ProduceListing,
    User,
    utcnow,
)
from app.services.audit import record as audit_record
from app.services.geo import STATE_CENTROIDS
from app.services.notifications import notify
from app.services.realtime import TOPIC_AGENTS, manager

TERMINAL_STATUSES = {AI_COMPLETED, AI_REJECTED, AI_FAILED, AI_CANCELLED}

# --------------------------------------------------------------------------- #
# Compiled graph (module singleton: the checkpointer must be shared between the
# POST /ai/tasks request and the later approval decision request)
# --------------------------------------------------------------------------- #
_SAVER = MemorySaver()
_COMPILED = None


def _config(thread_id: str, run_id: str) -> dict[str, Any]:
    return {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": 80,
        "metadata": {"run_id": run_id},
    }


def get_graph():
    global _COMPILED
    if _COMPILED is None:
        _COMPILED = build_graph()
    return _COMPILED


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def _step(state: OrchestratorState) -> int:
    return int(state.get("step_index", 0) or 0) + 1


def _upstream(state: OrchestratorState) -> list[str]:
    return sorted((state.get("agent_results") or {}).keys())


def _accumulate_tokens(
    state: OrchestratorState, provider: LLMProvider, *, tokens_in: int, tokens_out: int
) -> dict[str, Any]:
    meta = provider.meta()
    cost, basis = estimate_cost(meta.mode, tokens_in, tokens_out)
    return {
        "tokens_in": int(state.get("tokens_in", 0) or 0) + int(tokens_in),
        "tokens_out": int(state.get("tokens_out", 0) or 0) + int(tokens_out),
        "cost_usd": round(float(state.get("cost_usd", 0.0) or 0.0) + float(cost), 6),
        "cost_basis": basis,
    }


def _record_error(state: OrchestratorState, entry: dict[str, Any]) -> list[dict[str, Any]]:
    errors = list(state.get("errors") or [])
    errors.append(json_safe(entry))
    return errors


def _load(pk: str, actor_id: str | None = None) -> tuple[Session, AiTask, User | None]:
    db = SessionLocal()
    task = db.get(AiTask, pk)
    if task is None:
        db.close()
        raise LookupError(f"AI task '{pk}' no longer exists")
    user = db.get(User, actor_id or task.user_id) if (actor_id or task.user_id) else None
    return db, task, user


# --------------------------------------------------------------------------- #
# Node: intent
# --------------------------------------------------------------------------- #
def detect_intent(state: OrchestratorState) -> dict[str, Any]:
    step = _step(state)
    db, task, _ = _load(state["task_pk"])
    provider = get_provider()
    try:
        tracker = ExecutionTracker(
            db,
            task=task,
            agent_name=NODE_DETECT_INTENT,
            step_index=step,
            input_summary={"message_chars": len(state.get("message") or ""),
                           "channel": state.get("channel")},
            provider_meta=provider.meta().as_dict(),
            kind="orchestration",
        )
        crops = tools.known_crops(db)
        states = sorted(STATE_CENTROIDS)
        intent = tracker.tool(
            "orchestrator.classify_intent",
            {"crops_considered": len(crops), "states_considered": len(states)},
            lambda: provider.classify_intent(
                state.get("message") or "",
                known_crops=crops,
                known_states=states,
                context=state.get("request_context") or {},
            ),
            summarise=lambda data: {
                "intent": data.get("name"),
                "confidence": data.get("confidence"),
                "entities": data.get("entities"),
            },
        )
        tokens_in = provider.estimate_tokens(state.get("message") or "")
        tokens_out = provider.estimate_tokens(json.dumps(intent.get("entities") or {}))
        tracker.finish(
            {
                "summary": f"intent={intent.get('name')} confidence={intent.get('confidence')}",
                "intent": intent.get("name"),
                "entities": intent.get("entities"),
                "tokens_in": tokens_in,
                "tokens_out": tokens_out,
            },
            provider_meta=provider.meta().as_dict(),
        )
        update = {
            "intent": json_safe(intent),
            "step_index": step,
            "provider": provider.meta().as_dict(),
            **_accumulate_tokens(state, provider, tokens_in=tokens_in, tokens_out=tokens_out),
        }
        save_checkpoint(db, task, {**state, **update}, node=NODE_DETECT_INTENT, next_nodes=[NODE_PLAN])
        db.commit()
        return update
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# Node: plan
# --------------------------------------------------------------------------- #
def _context_facts(db: Session, state: OrchestratorState, user: User | None) -> dict[str, Any]:
    intent = state.get("intent") or {}
    entities = dict(intent.get("entities") or {})
    crop = tools.find_crop(db, entities.get("crop_name"))
    supply = tools.supply_snapshot(db, user_id=user.id, crop_name=entities.get("crop_name")) if user else {}
    demand_rows = tools.open_demands(
        db, crop_id=crop.id if crop else None, state=entities.get("state"), limit=20
    )
    market_series = tools.verified_market_series(
        db,
        crop_id=crop.id if crop else None,
        crop_name=entities.get("crop_name"),
        state=entities.get("state"),
    )
    listing_state = (supply.get("listings") or [{}])[0].get("state") if supply.get("listings") else None
    availability = []
    if listing_state:
        availability = tools.confirmed_availability(
            db,
            origin_state=listing_state,
            destination_state=(demand_rows[0].get("state") if demand_rows else listing_state),
            weight_kg=float(supply.get("available_kg") or 0) or 1.0,
        ).get("vehicles", [])
    return {
        "crop_name": crop.name if crop else entities.get("crop_name"),
        "crop_id": crop.id if crop else None,
        "farmer_listing_count": supply.get("listing_count", 0),
        "available_units": supply.get("available_units", 0),
        "open_demand_count": len(demand_rows),
        "verified_observation_count": len(market_series.get("points") or []),
        "confirmed_availability_count": len(availability),
        "distinct_corridor": bool(listing_state and demand_rows and demand_rows[0].get("state")),
        "requested_quantity": entities.get("quantity"),
        "requested_unit": entities.get("unit"),
        "requested_deadline_hours": entities.get("deadline_hours"),
    }


def plan_node(state: OrchestratorState) -> dict[str, Any]:
    step = _step(state)
    db, task, user = _load(state["task_pk"])
    provider = get_provider()
    try:
        tracker = ExecutionTracker(
            db,
            task=task,
            agent_name=NODE_PLAN,
            step_index=step,
            input_summary={"intent": (state.get("intent") or {}).get("name")},
            provider_meta=provider.meta().as_dict(),
            kind="orchestration",
        )
        facts = tracker.tool(
            "orchestrator.context_facts",
            {
                "user_id": state.get("user_id"),
                "crop": ((state.get("intent") or {}).get("entities") or {}).get("crop_name"),
            },
            lambda: _context_facts(db, state, user),
            summarise=lambda data: {
                key: data[key]
                for key in (
                    "farmer_listing_count",
                    "open_demand_count",
                    "verified_observation_count",
                    "confirmed_availability_count",
                )
            },
        )
        plan = tracker.tool(
            "orchestrator.plan",
            {"intent": (state.get("intent") or {}).get("name"), "agents": list(AGENT_NAMES)},
            lambda: provider.plan(
                state.get("intent") or {}, facts=facts, available_agents=list(AGENT_NAMES)
            ),
            summarise=lambda data: {
                "agents": data.get("agents"),
                "requires_approval": data.get("requires_approval"),
            },
        )
        tokens_in = provider.estimate_tokens(json.dumps(facts))
        tokens_out = provider.estimate_tokens(json.dumps(plan.get("agents") or []))
        tracker.finish(
            {
                "summary": (
                    f"plan scenario={plan.get('scenario')} agents={','.join(plan.get('agents') or [])} "
                    f"requires_approval={plan.get('requires_approval')}"
                ),
                "plan": plan,
                "facts": facts,
                "tokens_in": tokens_in,
                "tokens_out": tokens_out,
            },
            provider_meta=provider.meta().as_dict(),
        )
        update = {
            "plan": json_safe(plan),
            "context_facts": json_safe(facts),
            "step_index": step,
            "current_agent": NODE_SUPERVISOR,
            **_accumulate_tokens(state, provider, tokens_in=tokens_in, tokens_out=tokens_out),
        }
        task.plan = json_safe(
            {
                "scenario": plan.get("scenario"),
                "agents": plan.get("agents"),
                "remaining": plan.get("remaining"),
                "requires_approval": plan.get("requires_approval"),
                "rationale": plan.get("rationale"),
                "approval_reason": plan.get("approval_reason"),
                "provider": plan.get("provider"),
                "context_facts": json_safe(facts),
            }
        )
        save_checkpoint(db, task, {**state, **update}, node=NODE_PLAN, next_nodes=[NODE_SUPERVISOR])
        db.commit()
        return update
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# Node: supervisor (conditional routing)
# --------------------------------------------------------------------------- #
def next_node(state: OrchestratorState) -> str:
    """Pure routing decision used by the supervisor node and its conditional edge."""
    plan = state.get("plan") or {}
    remaining = [agent for agent in (plan.get("remaining") or []) if agent in AGENT_NAMES]
    if remaining:
        return remaining[0]
    results = state.get("agent_results") or {}
    if plan.get("requires_approval"):
        ready = any(
            (results.get(agent) or {}).get("status") == "ok"
            for agent in (AGENT_MATCHING, AGENT_NEGOTIATION)
        )
        if ready:
            return NODE_APPROVAL_PREPARE
    return NODE_FINALIZE


def supervisor(state: OrchestratorState) -> dict[str, Any]:
    step = _step(state)
    db, task, _ = _load(state["task_pk"])
    try:
        tracker = ExecutionTracker(
            db,
            task=task,
            agent_name=NODE_SUPERVISOR,
            step_index=step,
            input_summary={"remaining": (state.get("plan") or {}).get("remaining") or []},
            provider_meta=state.get("provider") or {},
            kind="routing",
        )
        nxt = next_node(state)
        tracker.finish({"summary": f"route -> {nxt}", "next": nxt, "tokens_out": 0},
                       provider_meta=state.get("provider") or {})
        update = {"current_agent": nxt, "step_index": step}
        save_checkpoint(db, task, {**state, **update}, node=NODE_SUPERVISOR, next_nodes=[nxt])
        db.commit()
        return update
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# Agent nodes (one per specialist, retries + failure isolation)
# --------------------------------------------------------------------------- #
def make_agent_node(agent_name: str) -> Callable[[OrchestratorState], dict[str, Any]]:
    agent = get_agent(agent_name)

    def node(state: OrchestratorState) -> dict[str, Any]:
        step = _step(state)
        db, task, user = _load(state["task_pk"])
        provider = get_provider()
        max_attempts = max(1, int(settings.agent_max_retries) + 1)
        attempt = 0
        result: dict[str, Any] | None = None
        last_error: BaseException | None = None
        started = time.perf_counter()
        try:
            while attempt < max_attempts:
                attempt += 1
                if time.time() > float(state.get("deadline_epoch") or 0):
                    last_error = TimeoutError(
                        f"agent budget of {settings.agent_timeout_seconds}s exhausted before {agent_name}"
                    )
                    break
                tracker = ExecutionTracker(
                    db,
                    task=task,
                    agent_name=agent_name,
                    step_index=step,
                    input_summary={"attempt": attempt, "upstream": _upstream(state)},
                    provider_meta=provider.meta().as_dict(),
                )
                ctx = AgentContext(
                    db=db, task=task, state=dict(state), user=user, provider=provider, tracker=tracker
                )
                try:
                    result = agent.execute(ctx)
                    tracker.finish(
                        {
                            "summary": result.get("summary"),
                            "confidence": result.get("confidence"),
                            "facts": result.get("facts"),
                            "tokens_in": provider.estimate_tokens(
                                json.dumps(result.get("reason_facts") or {})
                            ),
                            "tokens_out": provider.estimate_tokens(str(result.get("summary") or "")),
                        },
                        status="success",
                        retries=attempt - 1,
                        provider_meta=result.get("provider") or provider.meta().as_dict(),
                    )
                    last_error = None
                    break
                except Exception as exc:  # provider/query failure -> retry, then partial result
                    last_error = exc
                    db.rollback()
                    failure_tracker = ExecutionTracker(
                        db,
                        task=task,
                        agent_name=agent_name,
                        step_index=step,
                        input_summary={"attempt": attempt, "upstream": _upstream(state)},
                        provider_meta=provider.meta().as_dict(),
                    )
                    failure_tracker.fail(exc, attempts=attempt)
                    db.commit()

            if last_error is not None and result is None:
                duration = round((time.perf_counter() - started) * 1000, 2)
                result = {
                    "agent": agent_name,
                    "status": "failed",
                    "error": f"{type(last_error).__name__}: {last_error}",
                    "error_type": type(last_error).__name__,
                    "attempts": attempt,
                    "summary": (
                        f"{agent_name} failed after {attempt} attempt(s): "
                        f"{type(last_error).__name__}: {last_error}"
                    ),
                    "confidence": 0.0,
                    "facts": {},
                    "provider": provider.meta().as_dict(),
                    "duration_ms": duration,
                }
                db.add(
                    AgentExecution(
                        task_pk=task.id,
                        task_id=task.task_id,
                        agent_name=agent_name,
                        step_index=step,
                        status="failed",
                        input={"attempt": attempt, "upstream": _upstream(state)},
                        output=json_safe(result),
                        tool_calls=[],
                        duration_ms=duration,
                        retries=max(attempt - 1, 0),
                        error=result["error"],
                        finished_at=utcnow(),
                    )
                )
                db.flush()

            results = dict(state.get("agent_results") or {})
            results[agent_name] = json_safe(result)
            plan = dict(state.get("plan") or {})
            plan["remaining"] = [
                agent_key for agent_key in (plan.get("remaining") or []) if agent_key != agent_name
            ]
            update: dict[str, Any] = {
                "agent_results": results,
                "plan": plan,
                "current_agent": NODE_SUPERVISOR,
                "step_index": step,
            }
            if result.get("status") == "failed":
                update["errors"] = _record_error(
                    state,
                    {
                        "agent": agent_name,
                        "error": result.get("error"),
                        "error_type": result.get("error_type"),
                        "attempts": result.get("attempts", attempt),
                        "duration_ms": result.get("duration_ms"),
                    },
                )
                task.error = "; ".join(
                    f"{entry.get('agent')}: {entry.get('error')}" for entry in update["errors"]
                )[:2000]
            tokens_in = provider.estimate_tokens(
                json.dumps(result.get("reason_facts") or result.get("facts") or {})
            )
            tokens_out = provider.estimate_tokens(str(result.get("summary") or ""))
            update.update(_accumulate_tokens(state, provider, tokens_in=tokens_in, tokens_out=tokens_out))
            save_checkpoint(db, task, {**state, **update}, node=agent_name,
                            next_nodes=[NODE_SUPERVISOR])
            db.commit()
            return update
        finally:
            db.close()

    node.__name__ = f"node_{agent_name}"
    return node


# --------------------------------------------------------------------------- #
# Node: approval_prepare (writes the structured proposal, no orders yet)
# --------------------------------------------------------------------------- #
def _money(value: float | None) -> float:
    return round(float(value or 0.0), 2)


def build_proposal(db: Session, state: OrchestratorState) -> dict[str, Any]:
    results = state.get("agent_results") or {}
    supply = (results.get("supply") or {}).get("facts") or {}
    matching = (results.get(AGENT_MATCHING) or {}).get("facts") or {}
    negotiation = (results.get(AGENT_NEGOTIATION) or {}).get("facts") or {}
    logistics = (results.get("logistics") or {}).get("facts") or {}
    quality = (results.get("quality") or {}).get("facts") or {}
    risk = (results.get("risk") or {}).get("facts") or {}
    market = (results.get(AGENT_MARKET) or {}).get("facts") or {}

    listings = supply.get("listings") or []
    if not listings:
        return {"allocations": [], "reason": "no sellable listing to allocate"}

    listing_row = listings[0]
    listing = db.get(ProduceListing, listing_row["listing_id"])
    if listing is None:
        return {"allocations": [], "reason": "listing disappeared"}

    offers = {offer.get("demand_id"): offer for offer in (negotiation.get("offers") or [])}
    remaining = float(listing_row.get("available_quantity") or 0.0)
    allocations: list[dict[str, Any]] = []
    for match in matching.get("matches") or []:
        if not match.get("feasible"):
            continue
        if remaining <= 0:
            break
        requested = float(match.get("requested_quantity") or 0)
        quantity = round(min(requested, remaining), 3)
        if quantity <= 0:
            continue
        demand = db.get(DemandRequest, match["demand_id"]) if match.get("demand_id") else None
        offer = offers.get(match.get("demand_id"), {})
        unit_price = offer.get("proposed_unit_price")
        if unit_price is None:
            unit_price = float(listing.unit_price) if listing.unit_price is not None else None
        allocations.append(
            {
                "listing_id": listing.id,
                "listing_reference": listing.reference,
                "demand_id": match.get("demand_id"),
                "demand_reference": match.get("demand_reference"),
                "buyer_id": match.get("buyer_id"),
                "buyer_name": match.get("buyer_name"),
                "quantity": quantity,
                "requested_quantity": requested,
                "unit": match.get("unit") or listing.unit,
                "unit_price": unit_price,
                "buyer_ceiling": match.get("max_unit_price"),
                "match_score": match.get("score"),
                "match_explanation": match.get("explanation"),
                "delivery_address": (demand.delivery_address if demand is not None else None),
                "delivery_latitude": (demand.latitude if demand is not None else None),
                "delivery_longitude": (demand.longitude if demand is not None else None),
                "price_provenance": offer.get("price_provenance")
                or "listing asking price (no verified observation)",
            }
        )
        remaining = round(remaining - quantity, 3)

    price_total = sum(
        float(allocation["quantity"]) * float(allocation["unit_price"] or 0)
        for allocation in allocations
    )
    transport = {
        key: logistics.get(key)
        for key in (
            "distance_km",
            "weight_kg",
            "weight_tonnes",
            "total_cost_ngn",
            "rules_version",
            "breakdown",
            "provenance",
            "availability_confirmed",
            "vehicle_count",
            "availability_claim_text",
            "estimate_note",
        )
        if key in logistics
    }
    flags = risk.get("flags") or []
    observations = market.get("observations") or []
    proposal: dict[str, Any] = {
        "kind": "order_creation",
        "run_id": state.get("run_id"),
        "listing_id": listing.id,
        "listing_reference": listing.reference,
        "crop_name": listing.crop_name,
        "unit": listing.unit,
        "allocations": allocations,
        "totals": {
            "currency": "NGN",
            "quantity": round(sum(float(a["quantity"]) for a in allocations), 3),
            "subtotal": _money(price_total),
            "platform_fee_rate": 0.015,
            "note": "platform fee is computed on creation from platform_config:platform_fee_rate",
        },
        "transport_estimate": transport,
        "risk_flags": [
            {"code": flag.get("code"), "level": flag.get("level"), "message": flag.get("message")}
            for flag in flags
        ],
        "market_basis": {
            "verified_observations": len(observations),
            "median_price_per_kg": (market.get("stats") or {}).get("median_price_per_kg"),
            "fair_range": {
                key: negotiation.get(key)
                for key in ("fair_low", "fair_high", "proposed_unit_price", "unit", "range_available")
            },
            "sources": sorted(
                {observation.get("source") for observation in observations if observation.get("source")}
            ),
        },
        "quality": {
            "grade_suggestion": quality.get("grade_suggestion"),
            "method": quality.get("method"),
            "confidence": quality.get("confidence"),
        },
        "terms": [
            "No order exists until you approve this proposal.",
            "Approval reserves stock atomically; a retried decision does not double-reserve.",
            "Transport is an estimate unless a confirmed vehicle window is shown.",
        ],
        "creator": "AGROCONNECT orchestrator (human approval required)",
    }
    prices = ", ".join(
        "%.2f NGN" % float(allocation["unit_price"])
        for allocation in allocations
        if allocation.get("unit_price") is not None
    ) or "n/a"
    proposal["summary"] = (
        f"{len(allocations)} order(s) proposed for {proposal['totals']['quantity']} "
        f"{listing.unit} of {listing.crop_name} at {prices}; {len(flags)} risk flag(s)."
    )
    proposal["alternatives"] = []
    if len(allocations) > 1:
        proposal["alternatives"].append(
            {
                "option": "approve_single_buyer",
                "detail": f"Approve only {allocations[0]['buyer_name']} ({allocations[0]['quantity']} "
                          f"{allocations[0]['unit']}) by dropping the other allocations.",
            }
        )
    proposal["alternatives"].append(
        {"option": "reject", "detail": "Keep the listing on the marketplace; no order is created."}
    )
    return proposal


def _ensure_approval(db: Session, task: AiTask, proposal: dict[str, Any]) -> HumanApproval:
    run_id = proposal.get("run_id")
    existing = db.execute(
        select(HumanApproval).where(
            HumanApproval.task_pk == task.id,
            HumanApproval.status.in_([APPROVAL_PENDING, APPROVAL_PAUSED]),
        )
    ).scalars().all()
    for approval in existing:
        if (approval.proposed_action or {}).get("run_id") == run_id:
            return approval
    title = f"Approve {len(proposal.get('allocations') or [])} order(s) for {proposal.get('listing_reference')}"
    approval = HumanApproval(
        task_pk=task.id,
        task_id=task.task_id,
        kind="order_creation",
        title=title,
        summary=proposal.get("summary"),
        proposed_action=json_safe(proposal),
        alternatives=json_safe(proposal.get("alternatives") or []),
        status=APPROVAL_PENDING,
        required_roles=["farmer", "cooperative_manager"],
        requested_by="agent",
    )
    db.add(approval)
    db.flush()
    return approval


def approval_prepare(state: OrchestratorState) -> dict[str, Any]:
    step = _step(state)
    db, task, _ = _load(state["task_pk"])
    provider = get_provider()
    try:
        supply_facts = (state.get("agent_results") or {}).get("supply") or {}
        listings = (supply_facts.get("facts") or {}).get("listings") or [{}]
        tracker = ExecutionTracker(
            db,
            task=task,
            agent_name=NODE_APPROVAL_PREPARE,
            step_index=step,
            input_summary={"listing": listings[0].get("reference"), "run_id": state.get("run_id")},
            provider_meta=state.get("provider") or {},
            kind="orchestration",
        )
        proposal = tracker.tool(
            "approval.build_proposal",
            {"listing": listings[0].get("reference")},
            lambda: build_proposal(db, state),
            summarise=lambda data: {
                "allocations": len(data.get("allocations") or []),
                "quantity": data.get("totals", {}).get("quantity"),
            },
        )
        allocations = proposal.get("allocations") or []
        approval = _ensure_approval(db, task, proposal) if allocations else None
        if approval is not None:
            task.approval_required = True
            task.approval_id = approval.id
            task.status = AI_AWAITING_APPROVAL
            notify(
                db,
                user=task.user_id,
                title="AGROCONNECT AI needs your approval",
                body=proposal.get("summary") or "Approve the proposed orders.",
                category="orders",
                channels=("in_app",),
                template="ai.approval.requested",
                payload={"task_id": task.task_id, "approval_id": approval.id,
                         "allocations": len(allocations)},
                dedupe_key=f"ai-approval:{approval.id}:requested",
            )
            manager.publish(
                TOPIC_AGENTS,
                {"type": "approval.requested", "task_id": task.task_id, "approval_id": approval.id,
                 "allocations": len(allocations)},
            )
        if approval is not None:
            # Publish the interim, inspectable result while the run is suspended:
            # every agent fact is already available, only the decision is missing.
            task.result = compose_result(
                db,
                task,
                {**state, "proposal": json_safe(proposal), "approval_id": approval.id},
                final_status=AI_AWAITING_APPROVAL,
                approval=approval,
            )
        tracker.finish(
            {
                "summary": proposal.get("summary"),
                "allocations": len(allocations),
                "approval_id": approval.id if approval else None,
                "tokens_out": provider.estimate_tokens(str(proposal.get("summary") or "")),
            },
            provider_meta=state.get("provider") or {},
        )
        plan = dict(state.get("plan") or {})
        plan["requires_approval"] = bool(allocations)
        update = {
            "proposal": json_safe(proposal),
            "approval_id": approval.id if approval else "",
            "approval_required": bool(allocations),
            "plan": plan,
            "step_index": step,
            **_accumulate_tokens(
                state, provider, tokens_in=0,
                tokens_out=provider.estimate_tokens(str(proposal.get("summary") or "")),
            ),
        }
        save_checkpoint(
            db, task, {**state, **update}, node=NODE_APPROVAL_PREPARE,
            next_nodes=[NODE_AWAIT_APPROVAL] if allocations else [NODE_FINALIZE],
        )
        db.commit()
        return update
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# Node: await_approval (real LangGraph interrupt)
# --------------------------------------------------------------------------- #
def await_approval(state: OrchestratorState) -> dict[str, Any]:
    payload = {
        "type": "approval_required",
        "task_id": state.get("task_id"),
        "approval_id": state.get("approval_id"),
        "proposal": state.get("proposal") or {},
        "instructions": state.get("instructions") or [],
        "message": "Approve, reject, modify, escalate or pause this proposal.",
    }
    while True:
        decision = interrupt(payload)
        decision = json_safe(decision or {})
        if str(decision.get("decision", "")).lower() == "pause":
            # Persist the pause, then wait for the *next* decision on the same node.
            db, task, _ = _load(state["task_pk"])
            try:
                approval = db.get(HumanApproval, state["approval_id"]) if state.get("approval_id") else None
                if approval is not None:
                    approval.status = APPROVAL_PAUSED
                task.status = AI_PAUSED
                save_checkpoint(
                    db, task, {**state, "decision": decision}, node=NODE_AWAIT_APPROVAL,
                    next_nodes=[NODE_AWAIT_APPROVAL], note="paused by human decision",
                )
                db.commit()
            finally:
                db.close()
            continue
        break
    return {
        "decision": decision,
        "step_index": _step(state),
        "current_agent": NODE_APPLY_DECISION,
    }


def route_after_approval_prepare(state: OrchestratorState) -> str:
    return NODE_AWAIT_APPROVAL if state.get("approval_id") else NODE_FINALIZE


# --------------------------------------------------------------------------- #
# Node: apply_decision (creates the orders exactly once)
# --------------------------------------------------------------------------- #
def apply_decision(state: OrchestratorState) -> dict[str, Any]:
    step = _step(state)
    db, task, _ = _load(state["task_pk"])
    decision = dict(state.get("decision") or {})
    kind = str(decision.get("decision") or "").lower()
    actor = db.get(User, decision.get("decided_by")) if decision.get("decided_by") else None
    try:
        tracker = ExecutionTracker(
            db,
            task=task,
            agent_name=NODE_APPLY_DECISION,
            step_index=step,
            input_summary={"decision": kind, "approval_id": state.get("approval_id")},
            provider_meta=state.get("provider") or {},
            kind="orchestration",
        )
        approval = db.get(HumanApproval, state["approval_id"]) if state.get("approval_id") else None
        orders: list[dict[str, Any]] = []
        final_status = AI_COMPLETED
        if approval is None:
            final_status = AI_FAILED
            tracker.finish({"summary": "decision received but the approval no longer exists"},
                           status="failed")
        else:
            approval.decided_by = actor.id if actor else None
            approval.decided_at = utcnow()
            approval.decision_note = decision.get("note")
            if decision.get("modifications"):
                approval.modifications = {"requested": json_safe(decision["modifications"])}
            if decision.get("instructions"):
                approval.modifications = {
                    **(approval.modifications or {}),
                    "instructions": json_safe(decision["instructions"]),
                }
            if kind in {"approve", "modify"}:
                result = tracker.tool(
                    "orders.create_from_approval",
                    {"approval_id": approval.id, "decision": kind},
                    lambda: create_orders_from_approval(
                        db, approval=approval, actor=actor, request_id=f"approval:{approval.id}"
                    ),
                    summarise=lambda data: {
                        "created": data["created"],
                        "replayed": data["replayed"],
                        "order_ids": [order["id"] for order in data["orders"]],
                    },
                )
                orders = result["orders"]
                if kind == "modify":
                    approval.status = APPROVAL_MODIFIED
                    approval.modifications = {
                        **(approval.modifications or {}),
                        "applied_diff": result.get("diff") or [],
                    }
                else:
                    approval.status = APPROVAL_APPROVED
                final_status = AI_COMPLETED
                audit_record(
                    db,
                    action=f"ai.approval.{kind}",
                    entity_type="human_approval",
                    entity_id=approval.id,
                    actor=actor,
                    after={"orders": [order["id"] for order in orders],
                           "diff": result.get("diff") or []},
                    request_id=f"approval:{approval.id}",
                )
                tracker.finish(
                    {
                        "summary": f"{len(orders)} order(s) created ({kind}); replayed={result['replayed']}",
                        "orders": orders,
                        "diff": result.get("diff") or [],
                    },
                    provider_meta=state.get("provider") or {},
                )
            elif kind == "reject":
                approval.status = APPROVAL_REJECTED
                final_status = AI_REJECTED
                tracker.finish({"summary": "proposal rejected; no order created"},
                               provider_meta=state.get("provider") or {})
            elif kind == "escalate":
                approval.status = APPROVAL_ESCALATED
                follow_up = HumanApproval(
                    task_pk=task.id,
                    task_id=task.task_id,
                    kind="order_creation",
                    title=f"Escalated: approve orders for {(state.get('proposal') or {}).get('listing_reference')}",
                    summary=(state.get("proposal") or {}).get("summary"),
                    proposed_action=json_safe(state.get("proposal") or {}),
                    alternatives=json_safe((state.get("proposal") or {}).get("alternatives") or []),
                    status=APPROVAL_PENDING,
                    required_roles=["admin", "support_officer"],
                    requested_by="agent",
                )
                db.add(follow_up)
                db.flush()
                task.approval_id = follow_up.id
                task.approval_required = True
                task.status = AI_AWAITING_APPROVAL
                final_status = AI_AWAITING_APPROVAL
                manager.publish(
                    TOPIC_AGENTS,
                    {"type": "approval.escalated", "task_id": task.task_id,
                     "approval_id": follow_up.id, "from_approval_id": approval.id},
                )
                tracker.finish(
                    {"summary": f"escalated to {follow_up.required_roles}",
                     "approval_id": follow_up.id},
                    provider_meta=state.get("provider") or {},
                )
            else:
                final_status = AI_AWAITING_APPROVAL
                tracker.finish({"summary": f"decision '{kind}' recorded; awaiting a terminal decision"},
                               provider_meta=state.get("provider") or {})

        if final_status == AI_COMPLETED:
            task.status = AI_COMPLETED
        elif final_status == AI_REJECTED:
            task.status = AI_REJECTED
        elif final_status == AI_FAILED:
            task.status = AI_FAILED
            task.error = task.error or "approval missing at decision time"
        update = {
            "orders": json_safe(orders),
            "final_status": final_status,
            "step_index": step,
        }
        save_checkpoint(db, task, {**state, **update}, node=NODE_APPLY_DECISION,
                        next_nodes=[NODE_FINALIZE])
        db.commit()
        return update
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# Result composition (shared by the approval checkpoint and finalize)
# --------------------------------------------------------------------------- #
def compose_result(
    db: Session,
    task: AiTask,
    state: OrchestratorState,
    *,
    final_status: str,
    approval: HumanApproval | None = None,
    orders: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Structured task result: every agent fact, proposal, decision and metric."""
    results = state.get("agent_results") or {}
    provider_meta = state.get("provider") or {}

    def facts(agent: str) -> dict[str, Any]:
        return ((results.get(agent) or {}).get("facts") or {})

    approval = approval if approval is not None else (
        db.get(HumanApproval, state["approval_id"]) if state.get("approval_id") else None
    )
    orders = list(orders or state.get("orders") or [])
    if approval is not None and not orders:
        orders = [
            {
                "id": order.id,
                "order_number": order.order_number,
                "quantity": float(order.quantity or 0),
                "unit": order.unit,
                "unit_price": float(order.unit_price or 0),
                "total_amount": float(order.total_amount or 0),
                "status": order.status,
            }
            for order in db.execute(
                select(Order).where(Order.approval_id == approval.id)
            ).scalars().all()
        ]
    started_at = state.get("started_at")
    duration_ms = None
    if started_at:
        try:
            from datetime import datetime

            started = datetime.fromisoformat(started_at)
            duration_ms = round((utcnow() - started).total_seconds() * 1000, 2)
        except ValueError:  # pragma: no cover - defensive
            duration_ms = None

    agent_summaries = {
        name: {
            "status": (result or {}).get("status"),
            "summary": (result or {}).get("summary"),
            "confidence": (result or {}).get("confidence"),
            "duration_ms": (result or {}).get("duration_ms"),
        }
        for name, result in results.items()
    }
    narrative = [summary["summary"] for summary in agent_summaries.values() if summary.get("summary")]
    return json_safe(
        {
            "task_id": task.task_id,
            "status": final_status,
            "intent": state.get("intent") or {},
            "plan": state.get("plan") or {},
            "context_facts": state.get("context_facts") or {},
            "summary": " ".join(str(item) for item in narrative if item)[:2000],
            "agents": agent_summaries,
            "supply": facts("supply"),
            "demand": facts("demand"),
            "market": facts(AGENT_MARKET),
            "matching": facts(AGENT_MATCHING),
            "logistics": facts("logistics"),
            "quality": facts("quality"),
            "negotiation": facts(AGENT_NEGOTIATION),
            "risk": facts("risk"),
            "proposal": state.get("proposal") or {},
            "approval": (
                {
                    "id": approval.id,
                    "status": approval.status,
                    "kind": approval.kind,
                    "title": approval.title,
                    "required_roles": approval.required_roles,
                    "decided_by": approval.decided_by,
                    "decided_at": approval.decided_at.isoformat() if approval.decided_at else None,
                    "decision_note": approval.decision_note,
                    "modifications": approval.modifications or {},
                }
                if approval is not None
                else None
            ),
            "orders": orders,
            "errors": state.get("errors") or [],
            "partial": bool(state.get("errors")),
            "metrics": {
                "tokens_in": int(state.get("tokens_in", 0) or 0),
                "tokens_out": int(state.get("tokens_out", 0) or 0),
                "cost_usd": float(state.get("cost_usd", 0.0) or 0.0),
                "cost_basis": provider_meta.get("cost_basis"),
                "duration_ms": duration_ms,
                "agents_run": len(results),
                "agents_failed": sum(
                    1 for r in results.values() if (r or {}).get("status") == "failed"
                ),
            },
            "provider": provider_meta,
            "instructions": state.get("instructions") or [],
            "labels": {
                "is_demo": bool(settings.demo_mode),
                "deterministic_provider": (provider_meta or {}).get("mode") == "deterministic_fallback",
                "market_data": "verified MarketPriceObservation rows only",
            },
            "generated_at": iso_now(),
        }
    )


# --------------------------------------------------------------------------- #
# Node: finalize (writes the structured partial/complete result)
# --------------------------------------------------------------------------- #
def finalize(state: OrchestratorState) -> dict[str, Any]:
    step = _step(state)
    db, task, _ = _load(state["task_pk"])
    try:
        tracker = ExecutionTracker(
            db,
            task=task,
            agent_name=NODE_FINALIZE,
            step_index=step,
            input_summary={"agents": _upstream(state), "errors": len(state.get("errors") or [])},
            provider_meta=state.get("provider") or {},
            kind="orchestration",
        )
        final_status = state.get("final_status") or AI_COMPLETED
        if final_status == AI_RUNNING:
            final_status = AI_COMPLETED
        terminal = final_status in TERMINAL_STATUSES
        result_payload = compose_result(db, task, state, final_status=final_status)
        orders = result_payload.get("orders") or []
        results = state.get("agent_results") or {}
        provider_meta = state.get("provider") or {}
        task.result = json_safe(result_payload)
        task.status = final_status
        metrics_duration = (result_payload.get("metrics") or {}).get("duration_ms")
        task.duration_ms = int(metrics_duration) if metrics_duration is not None else None
        task.tokens_in = int(state.get("tokens_in", 0) or 0)
        task.tokens_out = int(state.get("tokens_out", 0) or 0)
        task.cost_usd = float(state.get("cost_usd", 0.0) or 0.0)
        if terminal:
            task.finished_at = utcnow()
        if state.get("errors"):
            task.error = "; ".join(
                f"{entry.get('agent')}: {entry.get('error')}" for entry in state.get("errors") or []
            )[:2000]
        tracker.finish(
            {
                "summary": f"finalized {final_status} with {len(results)} agent result(s)",
                "orders": len(orders),
                "partial": bool(state.get("errors")),
                "tokens_out": 0,
            },
            provider_meta=provider_meta,
        )
        update = {"final_status": final_status, "step_index": step,
                  "summary": result_payload["summary"]}
        save_checkpoint(db, task, {**state, **update}, node=NODE_FINALIZE, next_nodes=[])
        db.commit()
        manager.publish(
            TOPIC_AGENTS,
            {"type": "task.finished", "task_id": task.task_id, "status": final_status,
             "orders": len(orders), "partial": bool(state.get("errors"))},
        )
        return update
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# Graph construction
# --------------------------------------------------------------------------- #
def build_graph():
    graph = StateGraph(OrchestratorState)
    graph.add_node(NODE_DETECT_INTENT, detect_intent)
    graph.add_node(NODE_PLAN, plan_node)
    graph.add_node(NODE_SUPERVISOR, supervisor)
    for agent_name in AGENT_NAMES:
        graph.add_node(agent_name, make_agent_node(agent_name))
    graph.add_node(NODE_APPROVAL_PREPARE, approval_prepare)
    graph.add_node(NODE_AWAIT_APPROVAL, await_approval)
    graph.add_node(NODE_APPLY_DECISION, apply_decision)
    graph.add_node(NODE_FINALIZE, finalize)

    graph.set_entry_point(NODE_DETECT_INTENT)
    graph.add_edge(NODE_DETECT_INTENT, NODE_PLAN)
    graph.add_edge(NODE_PLAN, NODE_SUPERVISOR)

    routing = {agent_name: agent_name for agent_name in AGENT_NAMES}
    routing[NODE_APPROVAL_PREPARE] = NODE_APPROVAL_PREPARE
    routing[NODE_FINALIZE] = NODE_FINALIZE
    graph.add_conditional_edges(NODE_SUPERVISOR, next_node, routing)
    for agent_name in AGENT_NAMES:
        graph.add_edge(agent_name, NODE_SUPERVISOR)

    graph.add_conditional_edges(
        NODE_APPROVAL_PREPARE, route_after_approval_prepare,
        {NODE_AWAIT_APPROVAL: NODE_AWAIT_APPROVAL, NODE_FINALIZE: NODE_FINALIZE},
    )
    graph.add_edge(NODE_AWAIT_APPROVAL, NODE_APPLY_DECISION)
    graph.add_edge(NODE_APPLY_DECISION, NODE_FINALIZE)
    graph.add_edge(NODE_FINALIZE, END)
    return graph.compile(checkpointer=_SAVER)


def graph_topology() -> dict[str, Any]:
    return {
        "nodes": [
            NODE_DETECT_INTENT, NODE_PLAN, NODE_SUPERVISOR, *AGENT_NAMES,
            NODE_APPROVAL_PREPARE, NODE_AWAIT_APPROVAL, NODE_APPLY_DECISION, NODE_FINALIZE,
        ],
        "edges": [
            [NODE_DETECT_INTENT, NODE_PLAN],
            [NODE_PLAN, NODE_SUPERVISOR],
            *[[NODE_SUPERVISOR, "conditional", agent_name] for agent_name in AGENT_NAMES],
            [NODE_SUPERVISOR, "conditional", NODE_APPROVAL_PREPARE],
            [NODE_SUPERVISOR, "conditional", NODE_FINALIZE],
            *[[agent_name, NODE_SUPERVISOR] for agent_name in AGENT_NAMES],
            [NODE_APPROVAL_PREPARE, "conditional", NODE_AWAIT_APPROVAL],
            [NODE_APPROVAL_PREPARE, "conditional", NODE_FINALIZE],
            [NODE_AWAIT_APPROVAL, NODE_APPLY_DECISION],
            [NODE_APPLY_DECISION, NODE_FINALIZE],
            [NODE_FINALIZE, "END"],
        ],
        "interrupt": {
            "node": NODE_AWAIT_APPROVAL,
            "mechanism": "langgraph.types.interrupt + Command(resume=...)",
            "resumed_by": "POST /ai/approvals/{id}/decision",
        },
        "checkpointer": "langgraph.checkpoint.memory.MemorySaver (mirrored to ai_tasks.checkpoint)",
    }


# --------------------------------------------------------------------------- #
# Runtime: start / resume / sync
# --------------------------------------------------------------------------- #
def _interrupt_payload(graph, config) -> dict[str, Any] | None:
    try:
        snapshot = graph.get_state(config)
    except Exception:  # pragma: no cover - defensive
        return None
    for task in snapshot.tasks or ():
        for pending in getattr(task, "interrupts", ()) or ():
            value = getattr(pending, "value", None)
            if isinstance(value, dict):
                return value
    return None


def _sync_after_invoke(graph, config, task_pk: str, *, run_failed: str | None = None) -> dict[str, Any]:
    snapshot = graph.get_state(config)
    values = dict(snapshot.values or {})
    pending = bool(snapshot.next)
    interrupt_payload = _interrupt_payload(graph, config)
    db = SessionLocal()
    try:
        task = db.get(AiTask, task_pk)
        if task is None:
            return {"values": values, "pending": pending}
        if run_failed:
            task.status = AI_FAILED
            task.error = run_failed[:2000]
            task.finished_at = utcnow()
            task.result = json_safe(
                {
                    **(task.result or {}),
                    "status": AI_FAILED,
                    "errors": [{"agent": "orchestrator", "error": run_failed}],
                    "partial": True,
                    "checkpoint": task.checkpoint,
                }
            )
        elif pending:
            task.status = AI_AWAITING_APPROVAL if values.get("approval_id") else AI_RUNNING
            task.approval_required = bool(values.get("approval_required"))
            task.approval_id = values.get("approval_id") or task.approval_id
        else:
            final = values.get("final_status") or AI_COMPLETED
            task.status = final
            if final in TERMINAL_STATUSES and task.finished_at is None:
                task.finished_at = utcnow()
        task.tokens_in = int(values.get("tokens_in", 0) or 0)
        task.tokens_out = int(values.get("tokens_out", 0) or 0)
        task.cost_usd = float(values.get("cost_usd", 0.0) or 0.0)
        db.commit()
        return {
            "values": json_safe(values),
            "pending": pending,
            "interrupt": json_safe(interrupt_payload) if interrupt_payload else None,
            "status": task.status,
            "task_id": task.task_id,
        }
    finally:
        db.close()


def start_run(*, task_pk: str, message: str, channel: str, request_context: dict,
              instructions: list[str] | None = None, run_id: str = "1") -> dict[str, Any]:
    """Create the initial state, invoke the graph and persist the outcome."""
    db, task, user = _load(task_pk)
    try:
        if user is None:
            raise LookupError("AI task has no user")
        provider = get_provider()
        thread_id = f"{task.task_id}:{run_id}"
        state = new_state(
            task=task,
            user=user,
            message=message,
            channel=channel,
            request_context=request_context,
            instructions=instructions or [],
            thread_id=thread_id,
            run_id=run_id,
            provider_meta=provider.meta().as_dict(),
            budget_seconds=float(settings.agent_timeout_seconds) * max(1, len(AGENT_NAMES) + 2),
        )
        task.status = AI_RUNNING
        task.started_at = utcnow()
        task.finished_at = None
        task.error = None
        task.checkpoint = {"node": "start", "run_id": run_id, "thread_id": thread_id,
                           "started_at": iso_now()}
        db.commit()
    finally:
        db.close()

    graph = get_graph()
    config = _config(thread_id, run_id)
    failure: str | None = None
    try:
        graph.invoke(state, config)
    except Exception as exc:  # pragma: no cover - defensive: graph crash
        failure = f"{type(exc).__name__}: {exc}"
    return _sync_after_invoke(graph, config, task_pk, run_failed=failure)


def resume_run(*, task_pk: str, decision: dict[str, Any]) -> dict[str, Any]:
    """Resume the interrupted graph with the human decision."""
    db, task, _ = _load(task_pk)
    try:
        checkpoint = dict(task.checkpoint or {})
        run_id = str(checkpoint.get("run_id") or "1")
        thread_id = str(checkpoint.get("thread_id") or f"{task.task_id}:{run_id}")
    finally:
        db.close()
    graph = get_graph()
    config = _config(thread_id, run_id)
    if not graph.get_state(config).next:
        return {"values": {}, "pending": False, "interrupt": None, "status": None,
                "task_id": task_pk, "already_finished": True}
    failure: str | None = None
    try:
        graph.invoke(Command(resume=decision), config)
    except Exception as exc:  # pragma: no cover - defensive
        failure = f"{type(exc).__name__}: {exc}"
    return _sync_after_invoke(graph, config, task_pk, run_failed=failure)


def graph_state(task_pk: str) -> dict[str, Any]:
    """Read the live LangGraph state for a task (used by the trace endpoint)."""
    db, task, _ = _load(task_pk)
    try:
        checkpoint = dict(task.checkpoint or {})
        run_id = str(checkpoint.get("run_id") or "1")
        thread_id = str(checkpoint.get("thread_id") or f"{task.task_id}:{run_id}")
    finally:
        db.close()
    graph = get_graph()
    config = _config(thread_id, run_id)
    try:
        snapshot = graph.get_state(config)
    except Exception:  # pragma: no cover - defensive
        return {"pending": False, "next": [], "interrupt": None, "values": {}}
    return {
        "pending": bool(snapshot.next),
        "next": list(snapshot.next or ()),
        "interrupt": _interrupt_payload(graph, config),
        "values": json_safe(dict(snapshot.values or {})),
    }
