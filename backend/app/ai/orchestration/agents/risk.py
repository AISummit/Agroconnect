"""Risk agent: review flags assembled from every other agent's facts."""
from __future__ import annotations

from typing import Any

from app.ai.orchestration import tools
from app.ai.orchestration.agents.base import AgentContext, BaseAgent
from app.ai.orchestration.state import AGENT_RISK

_LEVEL_ORDER = {"none": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}


class RiskAgent(BaseAgent):
    name = AGENT_RISK

    def run(self, ctx: AgentContext) -> dict[str, Any]:
        listing_facts = ctx.listing_facts()
        if not listing_facts:
            return {
                "flag_count": 0,
                "flags": [],
                "highest_level": "none",
                "confidence": 0.4,
                "note": "no listing facts available; nothing to flag",
            }
        demands = ctx.demand_rows()
        market = ctx.market_facts()
        negotiation = ctx.facts_of("negotiation")
        logistics = ctx.facts_of("logistics")
        quality = ctx.facts_of("quality")
        verified = tools.farmer_verified(ctx.db, listing_facts.get("farmer_id") or ctx.user.id)

        flags = ctx.tracker.tool(
            "risk.evaluate_flags",
            {
                "listing_id": listing_facts.get("listing_id"),
                "demand_count": len(demands),
                "market_available": market.get("available", False),
            },
            lambda: tools.evaluate_flags(
                listing=listing_facts,
                demands=demands,
                market=market,
                negotiation=negotiation,
                logistics=logistics,
                quality=quality,
                farmer_verified=verified,
            ),
            summarise=lambda data: {"flag_count": len(data), "codes": [flag["code"] for flag in data]},
        )
        persisted = ctx.tracker.tool(
            "risk.persist_flags",
            {"flag_count": len(flags), "agent_execution_id": ctx.tracker.execution_id},
            lambda: tools.persist_flags(
                ctx.db, flags=flags, agent_execution_id=ctx.tracker.execution_id, is_demo=True
            ),
            summarise=lambda data: {"persisted": len(data)},
        )
        highest = "none"
        for flag in flags:
            if _LEVEL_ORDER.get(flag["level"], 0) > _LEVEL_ORDER.get(highest, 0):
                highest = flag["level"]
        return {
            "flag_count": len(flags),
            "flags": flags,
            "persisted_alerts": persisted,
            "highest_level": highest,
            "flag_codes": [flag["code"] for flag in flags],
            "confidence": 0.7,
            "source": "rule flags over listing/demand/market/logistics/quality facts",
            "disclosure": "Flags are review prompts for a human; they are not accusations or findings of fault.",
        }

    def reason_facts(self, facts: dict[str, Any]) -> dict[str, Any]:
        return {
            "flag_count": facts.get("flag_count", 0),
            "flag_codes": facts.get("flag_codes", []),
            "highest_level": facts.get("highest_level", "none"),
            "confidence": facts.get("confidence", 0.5),
        }
