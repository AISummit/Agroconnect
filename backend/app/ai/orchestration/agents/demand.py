"""Demand agent: open buyer demand for the crop in the requested region."""
from __future__ import annotations

from typing import Any

from app.ai.orchestration import tools
from app.ai.orchestration.agents.base import AgentContext, BaseAgent
from app.ai.orchestration.state import AGENT_DEMAND


class DemandAgent(BaseAgent):
    name = AGENT_DEMAND

    def run(self, ctx: AgentContext) -> dict[str, Any]:
        crop_name = ctx.crop_name()
        crop = tools.find_crop(ctx.db, crop_name)
        state = ctx.state_filter()
        crop_id = crop.id if crop is not None else ctx.crop_id()
        rows = ctx.tracker.tool(
            "demand.open_for_crop",
            {"crop_id": crop_id, "state": state, "limit": 20},
            lambda: tools.open_demands(ctx.db, crop_id=crop_id, state=state, limit=20),
            summarise=lambda data: {"demand_count": len(data), "state_filter": state},
        )
        demanded_units = round(sum(row["quantity"] for row in rows), 3)
        ceilings = [row["max_unit_price"] for row in rows if row["max_unit_price"] is not None]
        return {
            "crop_name": crop_name,
            "crop_id": crop_id,
            "state_filter": state,
            "demand_count": len(rows),
            "demanded_units": demanded_units,
            "unit": rows[0]["unit"] if rows else None,
            "max_unit_price": max(ceilings) if ceilings else None,
            "demands": rows,
            "confidence": 0.9 if rows else 0.4,
            "source": "demand_requests rows with status=open",
            "disclosure": (
                "Open demand only; required_by and buyer ceilings are quoted as stored."
                if rows
                else "No open demand row matches this crop/region."
            ),
        }

    def reason_facts(self, facts: dict[str, Any]) -> dict[str, Any]:
        return {
            "demand_count": facts.get("demand_count", 0),
            "demanded_units": facts.get("demanded_units", 0),
            "unit": facts.get("unit"),
            "crop_name": facts.get("crop_name"),
            "max_unit_price": facts.get("max_unit_price"),
            "confidence": facts.get("confidence", 0.5),
        }
