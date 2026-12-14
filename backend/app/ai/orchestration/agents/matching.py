"""Matching agent: pairs the farmer's stock with open demand via the shared service."""
from __future__ import annotations

from typing import Any

from app.ai.orchestration import tools
from app.ai.orchestration.agents.base import AgentContext, BaseAgent
from app.ai.orchestration.state import AGENT_MATCHING


class MatchingAgent(BaseAgent):
    name = AGENT_MATCHING

    def run(self, ctx: AgentContext) -> dict[str, Any]:
        listing = ctx.listing()
        if listing is None:
            return {
                "match_count": 0,
                "matches": [],
                "feasible_count": 0,
                "best_score": None,
                "best_buyer": None,
                "reason": "no sellable listing was available to match",
                "confidence": 0.3,
            }
        demand_ids = [row["demand_id"] for row in ctx.demand_rows() if row.get("demand_id")]
        matches = ctx.tracker.tool(
            "matching.rank_and_persist",
            {"listing_id": listing.id, "demand_ids": demand_ids, "limit": 5},
            lambda: tools.rank_and_persist_matches(
                ctx.db, listing=listing, demand_ids=demand_ids, task_id=ctx.task.task_id, limit=5
            ),
            summarise=lambda data: {
                "match_count": len(data),
                "feasible": sum(1 for row in data if row["feasible"]),
                "best_score": data[0]["score"] if data else None,
            },
        )
        feasible = [row for row in matches if row["feasible"]]
        best = feasible[0] if feasible else (matches[0] if matches else None)
        return {
            "listing_id": listing.id,
            "listing_reference": listing.reference,
            "match_count": len(matches),
            "feasible_count": len(feasible),
            "matches": matches,
            "best_score": best["score"] if best else None,
            "best_buyer": best["buyer_name"] if best else None,
            "confidence": 0.85 if feasible else 0.45,
            "weights": matches[0]["weights"] if matches else None,
            "source": "app.services.matching.score_pair (explainable weighted model) persisted to matches",
            "disclosure": "Scores are platform compatibility scores, not guarantees of a deal.",
        }

    def reason_facts(self, facts: dict[str, Any]) -> dict[str, Any]:
        return {
            "match_count": facts.get("match_count", 0),
            "feasible_count": facts.get("feasible_count", 0),
            "best_score": facts.get("best_score"),
            "best_buyer": facts.get("best_buyer"),
            "confidence": facts.get("confidence", 0.5),
        }
