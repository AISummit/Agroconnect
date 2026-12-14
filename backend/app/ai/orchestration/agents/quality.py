"""Quality agent: metadata heuristic, explicitly labelled when vision is absent."""
from __future__ import annotations

from typing import Any

from app.ai.orchestration import tools
from app.ai.orchestration.agents.base import AgentContext, BaseAgent
from app.ai.orchestration.state import AGENT_QUALITY


class QualityAgent(BaseAgent):
    name = AGENT_QUALITY

    def run(self, ctx: AgentContext) -> dict[str, Any]:
        listing = ctx.listing()
        if listing is None:
            return {
                "grade_suggestion": None,
                "method": "metadata_heuristic",
                "confidence": 0.3,
                "reason": "no listing to assess",
                "label": "No listing available for a quality heuristic.",
            }
        assessment = ctx.tracker.tool(
            "quality.metadata_heuristic",
            {"listing_id": listing.id, "declared_grade": listing.quality_grade},
            lambda: tools.quality_heuristic(ctx.db, listing=listing),
            summarise=lambda data: {
                "grade_suggestion": data["grade_suggestion"],
                "confidence": data["confidence"],
                "method": data["method"],
            },
        )
        return {**assessment, "listing_reference": listing.reference}

    def reason_facts(self, facts: dict[str, Any]) -> dict[str, Any]:
        return {
            "grade_suggestion": facts.get("grade_suggestion"),
            "declared_grade": facts.get("declared_grade"),
            "method": facts.get("method"),
            "shelf_life_estimate_days": facts.get("shelf_life_estimate_days"),
            "confidence": facts.get("confidence", 0.5),
        }
