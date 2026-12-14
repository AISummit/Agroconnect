"""Supply agent: what the requesting farmer can actually commit today."""
from __future__ import annotations

from typing import Any

from app.ai.orchestration.agents.base import AgentContext, BaseAgent
from app.ai.orchestration.state import AGENT_SUPPLY
from app.ai.orchestration import tools


class SupplyAgent(BaseAgent):
    name = AGENT_SUPPLY

    def run(self, ctx: AgentContext) -> dict[str, Any]:
        crop_name = ctx.entities.get("crop_name")
        snapshot = ctx.tracker.tool(
            "supply.list_farmer_stock",
            {"farmer_id": ctx.user.id, "crop_name": crop_name},
            lambda: tools.supply_snapshot(ctx.db, user_id=ctx.user.id, crop_name=crop_name),
            summarise=lambda data: {
                "listing_count": data["listing_count"],
                "available_units": data["available_units"],
                "unit": data["unit"],
            },
        )
        return {
            **snapshot,
            "confidence": 0.9 if snapshot["listing_count"] else 0.4,
            "source": "produce_listings rows owned by the requesting user (unreserved quantity only)",
            "disclosure": (
                "Availability is computed as quantity - quantity_reserved on the farmer's own listings."
                if snapshot["listing_count"]
                else "The requesting user has no sellable listing for this crop."
            ),
        }

    def reason_facts(self, facts: dict[str, Any]) -> dict[str, Any]:
        return {
            "listing_count": facts.get("listing_count", 0),
            "available_units": facts.get("available_units", 0),
            "available_kg": facts.get("available_kg", 0),
            "unit": facts.get("unit"),
            "hours_to_expiry": facts.get("hours_to_expiry"),
            "confidence": facts.get("confidence", 0.5),
        }
