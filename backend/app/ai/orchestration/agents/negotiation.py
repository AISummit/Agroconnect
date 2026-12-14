"""Negotiation agent: a fair offer range derived only from verified observations."""
from __future__ import annotations

from typing import Any

from app.ai.orchestration import tools
from app.ai.orchestration.agents.base import AgentContext, BaseAgent
from app.ai.orchestration.state import AGENT_NEGOTIATION


class NegotiationAgent(BaseAgent):
    name = AGENT_NEGOTIATION

    def run(self, ctx: AgentContext) -> dict[str, Any]:
        listing = ctx.listing()
        if listing is None:
            return {
                "range_available": False,
                "unit": None,
                "reason": "no listing to price",
                "offers": [],
                "confidence": 0.3,
            }
        crop_name = listing.crop_name
        state = listing.state
        asking = float(listing.unit_price) if listing.unit_price is not None else None

        def _price_range() -> dict[str, Any]:
            series = tools.verified_market_series(
                ctx.db, crop_id=listing.crop_id, crop_name=crop_name, state=state
            )
            return tools.fair_price_range(
                ctx.db, series=series, unit=listing.unit or "kg", crop_name=crop_name, asking_price=asking
            )

        price = ctx.tracker.tool(
            "negotiation.fair_range",
            {"listing_id": listing.id, "unit": listing.unit, "asking_price": asking, "state": state},
            _price_range,
            summarise=lambda data: {
                "range_available": data["range_available"],
                "fair_low": data.get("fair_low"),
                "fair_high": data.get("fair_high"),
                "proposed_unit_price": data.get("proposed_unit_price"),
                "observation_count": data.get("observation_count", 0),
            },
        )

        offers: list[dict[str, Any]] = []
        for match in (ctx.facts_of("matching").get("matches") or []):
            if not match.get("feasible"):
                continue
            ceiling = match.get("max_unit_price")
            proposed = price.get("proposed_unit_price")
            within = None if ceiling is None or proposed is None else float(proposed) <= float(ceiling)
            offers.append(
                {
                    "demand_id": match.get("demand_id"),
                    "demand_reference": match.get("demand_reference"),
                    "buyer_id": match.get("buyer_id"),
                    "buyer_name": match.get("buyer_name"),
                    "requested_quantity": match.get("requested_quantity"),
                    "unit": match.get("unit") or listing.unit,
                    "buyer_ceiling": ceiling,
                    "proposed_unit_price": proposed,
                    "within_buyer_ceiling": within,
                    "price_provenance": (
                        "verified MarketPriceObservation p25-p75 band"
                        if price.get("range_available")
                        else "listing asking price (no verified observation)"
                    ),
                }
            )

        return {
            **price,
            "listing_id": listing.id,
            "offers": offers,
            "confidence": float(price.get("confidence") or 0.4) if price.get("range_available") else 0.35,
            "source": "market_price_observations (verified) + produce_listings.unit_price",
            "disclosure": price.get("disclosure"),
        }

    def reason_facts(self, facts: dict[str, Any]) -> dict[str, Any]:
        return {
            "range_available": facts.get("range_available", False),
            "fair_low": facts.get("fair_low"),
            "fair_high": facts.get("fair_high"),
            "proposed_unit_price": facts.get("proposed_unit_price"),
            "unit": facts.get("unit"),
            "observation_count": facts.get("observation_count", 0),
            "confidence": facts.get("confidence", 0.4),
        }
