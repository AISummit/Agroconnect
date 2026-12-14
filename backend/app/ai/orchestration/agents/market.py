"""Market intelligence agent: verified observations only, always with provenance."""
from __future__ import annotations

from typing import Any

from app.ai.orchestration import tools
from app.ai.orchestration.agents.base import AgentContext, BaseAgent
from app.ai.orchestration.state import AGENT_MARKET


class MarketIntelligenceAgent(BaseAgent):
    name = AGENT_MARKET

    def run(self, ctx: AgentContext) -> dict[str, Any]:
        crop_name = ctx.crop_name()
        crop = tools.find_crop(ctx.db, crop_name)
        crop_id = crop.id if crop is not None else ctx.crop_id()
        state = ctx.state_filter()
        series = ctx.tracker.tool(
            "market.verified_observations",
            {"crop_id": crop_id, "crop_name": crop_name, "state": state},
            lambda: tools.verified_market_series(
                ctx.db, crop_id=crop_id, crop_name=crop_name, state=state
            ),
            summarise=lambda data: {
                "available": data["available"],
                "sample_size": data["stats"].get("sample_size", 0),
                "markets": data["stats"].get("markets", []),
            },
        )
        stats = series.get("stats", {})
        observations = [
            {
                "observation_id": point["id"],
                "market_name": point["market_name"],
                "state": point.get("state"),
                "unit": point.get("unit"),
                "price_per_unit": point.get("price_per_unit"),
                "price_per_kg": point.get("price_per_kg"),
                "min_price": point.get("min_price"),
                "max_price": point.get("max_price"),
                "currency": point.get("currency"),
                "source": point.get("source"),
                "source_url": point.get("source_url"),
                "observed_at": point.get("observed_at"),
                "confidence": point.get("confidence"),
                "is_demo": point.get("is_demo"),
                "verified": point.get("verified"),
                "stale": point.get("stale"),
                "age_hours": point.get("age_hours"),
            }
            for point in series.get("points", [])
        ]
        return {
            "crop_name": crop_name,
            "crop_id": crop_id,
            "state": state,
            "available": series["available"],
            "verification": series.get("verification"),
            "observations": observations,
            "stats": stats,
            "disclosure": series.get("disclosure"),
            "confidence": float(stats.get("mean_confidence") or 0.4) if series["available"] else 0.3,
            "source": "market_price_observations.verified = true",
            "price_asserted": bool(series["available"]),
        }

    def reason_facts(self, facts: dict[str, Any]) -> dict[str, Any]:
        stats = facts.get("stats") or {}
        return {
            "available": facts.get("available", False),
            "sample_size": stats.get("sample_size", 0),
            "market_count": stats.get("market_count", 0),
            "median_price_per_kg": stats.get("median_price_per_kg"),
            "mean_confidence": stats.get("mean_confidence"),
            "latest_observed_at": stats.get("latest_observed_at"),
            "stale_samples": stats.get("stale_samples", 0),
            "confidence": facts.get("confidence", 0.4),
        }
