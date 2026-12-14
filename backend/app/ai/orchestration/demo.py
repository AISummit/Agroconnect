"""The demo scenario: Amina's 200 crates of tomatoes in Kwara.

Kept as data (not a script) so the tests, the docs and the command centre all
describe the *same* scenario. Pointers, not invented numbers: the agents read
``LST-DEMO200`` / ``DMD-DEMOA100`` / ``DMD-DEMOB100`` and the seeded
``market_price_observations`` rows from the database.

The orchestrator itself is generic - nothing below special-cases the demo; the
message simply happens to be an unambiguous supply offer that matches two open
demands, so the plan proposes two allocations and asks the farmer to approve.
"""
from __future__ import annotations

from typing import Any

DEMO_LISTING_REFERENCE = "LST-DEMO200"
DEMO_DEMAND_REFERENCES = ("DMD-DEMOA100", "DMD-DEMOB100")
DEMO_CROP = "tomato"
DEMO_QUANTITY_CRATES = 200
DEMO_ALLOCATION_CRATES = 100
DEMO_STATE = "Kwara"

DEMO_FARMER_ACCOUNT = "farmer_amina"
DEMO_BUYERS = ("buyer_a", "buyer_b")
DEMO_WRONG_USER_ACCOUNT = "buyer_a"

DEMO_MESSAGE = "200 crates of tomatoes available within 48 hours in Kwara"
DEMO_CHANNEL = "web"

DEMO_EXPECTATIONS: dict[str, Any] = {
    "task_status_after_run": "awaiting_approval",
    "orders_before_approval": 0,
    "orders_after_approval": 2,
    "orders_per_allocation": DEMO_ALLOCATION_CRATES,
    "listing_quantity_reserved": DEMO_QUANTITY_CRATES,
    "min_agent_executions": 6,
    "market_observations_require": ["source", "observed_at", "confidence", "is_demo", "stale"],
    "buyers": list(DEMO_BUYERS),
}

DEMO_SCENARIO: dict[str, Any] = {
    "name": "kwara_tomato_supply",
    "title": "Amina offers 200 crates of tomatoes; the agents coordinate two buyers",
    "listing_reference": DEMO_LISTING_REFERENCE,
    "demand_references": list(DEMO_DEMAND_REFERENCES),
    "farmer": DEMO_FARMER_ACCOUNT,
    "buyers": list(DEMO_BUYERS),
    "message": DEMO_MESSAGE,
    "steps": [
        "POST /api/v1/ai/tasks with the farmer's message (LangGraph run starts)",
        "intent -> plan -> supply/demand/market/matching/logistics/quality/negotiation/risk nodes",
        "approval_prepare writes one HumanApproval with two allocations - no Order exists yet",
        "the graph suspends at langgraph.types.interrupt (task status awaiting_approval)",
        "the farmer decides on POST /api/v1/ai/approvals/{id}/decision",
        "the graph resumes, creates two orders of 100 crates and reserves 200 crates atomically",
    ],
}


def demo_task_payload() -> dict[str, Any]:
    """Request body for ``POST /ai/tasks`` that reproduces the demo."""
    return {
        "message": DEMO_MESSAGE,
        "channel": DEMO_CHANNEL,
        "context": {
            "listing_reference": DEMO_LISTING_REFERENCE,
            "state": DEMO_STATE,
            "scenario": DEMO_SCENARIO["name"],
        },
        "is_demo": True,
    }
