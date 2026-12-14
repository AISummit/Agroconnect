"""Authoritative typed state for the orchestration graph.

The state is a ``TypedDict`` of JSON-safe values only: that is what makes
``AiTask.checkpoint`` a genuine resume point (a paused task can be reloaded from
the database with no live process, no LLM session and no in-memory graph).

``app.ai.state`` is the public module name; this module holds the definition the
graph, agents and checkpoints import so the two never drift apart.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, TypedDict

INTENTS: tuple[str, ...] = (
    "price_inquiry",
    "new_listing",
    "match_request",
    "quality_check",
    "food_loss",
    "negotiation",
    "risk_review",
    "general",
)

INTENT_SYNONYMS: dict[str, str] = {
    "price": "price_inquiry",
    "price_check": "price_inquiry",
    "market_price": "price_inquiry",
    "pricing": "price_inquiry",
    "sell": "new_listing",
    "supply_offer": "new_listing",
    "listing": "new_listing",
    "new_supply": "new_listing",
    "buy": "match_request",
    "match": "match_request",
    "buyer_request": "match_request",
    "find_buyer": "match_request",
    "quality": "quality_check",
    "inspection": "quality_check",
    "spoilage": "food_loss",
    "foodloss": "food_loss",
    "rescue": "food_loss",
    "offer": "negotiation",
    "counter_offer": "negotiation",
    "quote": "negotiation",
    "risk": "risk_review",
    "fraud": "risk_review",
}


class AgentState(TypedDict, total=False):
    """State carried between graph nodes (JSON-safe by construction)."""

    task_id: str
    task_pk: str
    user_id: str | None
    user_role: str
    user_name: str
    channel: str
    message: str
    intent: str
    intent_source: str
    intent_confidence: float
    intent_reason: str
    context: dict[str, Any]
    instructions: list[str]

    listing_id: str | None
    demand_id: str | None
    crop_id: str | None
    crop_name: str | None

    plan: dict[str, Any]
    cursor: int
    step_index: int
    current_agent: str
    current_execution_id: str | None

    agent_outputs: dict[str, Any]
    tool_trace: list[dict[str, Any]]
    approvals: list[dict[str, Any]]
    errors: list[dict[str, Any]]
    failed_agent: str | None

    requires_approval: bool
    proposed_order: dict[str, Any] | None
    recommendation_brief: dict[str, Any]
    negotiation_proposal: dict[str, Any]

    tokens_in: int
    tokens_out: int
    cost_usd: float
    provider_meta: dict[str, Any]
    is_demo: bool
    status: str
    resume: bool


def json_safe(value: Any) -> Any:
    """Project arbitrary values onto JSON-safe primitives."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(item) for item in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def new_state(
    *,
    task_id: str,
    task_pk: str,
    user_id: str | None,
    user_role: str,
    user_name: str,
    channel: str,
    message: str,
    intent: str | None,
    context: dict[str, Any] | None = None,
    instructions: list[str] | None = None,
    is_demo: bool = False,
) -> AgentState:
    context = dict(context or {})
    listing_id = context.get("listing_id") or context.get("listing")
    demand_id = context.get("demand_id") or context.get("demand")
    return AgentState(
        task_id=task_id,
        task_pk=task_pk,
        user_id=user_id,
        user_role=user_role,
        user_name=user_name,
        channel=channel,
        message=message,
        intent=intent or "",
        intent_source="request" if intent else "pending",
        intent_confidence=1.0 if intent else 0.0,
        context=context,
        instructions=list(instructions or []),
        listing_id=listing_id,
        demand_id=demand_id,
        crop_id=context.get("crop_id"),
        crop_name=context.get("crop_name") or context.get("crop"),
        plan={},
        cursor=0,
        step_index=0,
        current_agent="",
        current_execution_id=None,
        agent_outputs={},
        tool_trace=[],
        approvals=[],
        errors=[],
        failed_agent=None,
        requires_approval=False,
        proposed_order=None,
        recommendation={},
        negotiation={},
        tokens_in=0,
        tokens_out=0,
        cost_usd=0.0,
        provider_meta={},
        is_demo=is_demo,
        status="running",
    )


def normalize_intent(value: str | None) -> str:
    if not value:
        return "general"
    key = value.strip().lower().replace("-", "_").replace(" ", "_")
    if key in INTENTS:
        return key
    return INTENT_SYNONYMS.get(key, "general")


def iso_now() -> str:
    """UTC ISO timestamp helper used by observability payloads."""
    from app.models import utcnow

    return utcnow().isoformat()
