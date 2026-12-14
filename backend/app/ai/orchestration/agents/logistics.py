"""Logistics agent: documented cost estimate + confirmed availability check."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from app.ai.orchestration import tools
from app.ai.orchestration.agents.base import AgentContext, BaseAgent
from app.ai.orchestration.state import AGENT_LOGISTICS
from app.models import DemandRequest, utcnow
from app.services import units as unit_service


class LogisticsAgent(BaseAgent):
    name = AGENT_LOGISTICS

    def run(self, ctx: AgentContext) -> dict[str, Any]:
        listing = ctx.listing()
        listing_facts = ctx.listing_facts()
        if listing is None:
            return {
                "estimate_available": False,
                "availability_confirmed": False,
                "reason": "no listing to transport",
                "confidence": 0.3,
            }
        factor, factor_source = unit_service.default_kg_per_unit(listing.unit or "kg", listing.crop_name)
        available_units = float(listing_facts.get("available_quantity") or 0.0)
        weight_kg = round(available_units * float(factor), 3)

        demand_id = None
        for match in (ctx.facts_of("matching").get("matches") or []):
            if match.get("feasible"):
                demand_id = match.get("demand_id")
                break
        if demand_id is None:
            rows = ctx.demand_rows()
            demand_id = rows[0]["demand_id"] if rows else None
        demand = ctx.db.get(DemandRequest, demand_id) if demand_id else None

        estimate = ctx.tracker.tool(
            "logistics.transport_estimate",
            {
                "listing_id": listing.id,
                "demand_id": demand_id,
                "weight_kg": weight_kg,
                "unit": listing.unit,
                "kg_per_unit": factor,
            },
            lambda: tools.transport_estimate(
                ctx.db, listing=listing, demand=demand, weight_kg=weight_kg, refrigerated=False
            ),
            summarise=lambda data: {
                "estimate_available": data.get("estimate_available", False),
                "distance_km": data.get("distance_km"),
                "total_cost_ngn": data.get("total_cost_ngn"),
            },
        )

        deadline_hours = float(ctx.entities.get("deadline_hours") or 48)
        required_on = utcnow() + timedelta(hours=deadline_hours)
        destination_state = (demand.state if demand is not None else None) or listing.state
        availability = ctx.tracker.tool(
            "logistics.confirmed_availability",
            {
                "origin_state": listing.state,
                "destination_state": destination_state,
                "weight_kg": weight_kg,
                "required_on": required_on.isoformat(),
            },
            lambda: tools.confirmed_availability(
                ctx.db,
                origin_state=listing.state,
                destination_state=destination_state,
                weight_kg=weight_kg,
                required_on=required_on,
            ),
            summarise=lambda data: {
                "confirmed_availability": data["confirmed_availability"],
                "vehicle_count": data["vehicle_count"],
            },
        )

        return {
            "estimate_available": estimate.get("estimate_available", False),
            "formula": (
                "app.services.logistics.estimate_transport: geo road distance -> base fee + "
                "per-km-per-tonne * distance_km * weight_tonnes + loading/unloading; transporter "
                "availability is claimed only from VehicleAvailability windows that cover weight_kg"
            ),
            "reference": "logistics-v1.0",
            "distance_km": estimate.get("distance_km"),
            "weight_kg": weight_kg,
            "weight_tonnes": estimate.get("weight_tonnes"),
            "kg_per_unit": factor,
            "unit_factor_source": factor_source,
            "breakdown": estimate.get("breakdown", []),
            "total_cost_ngn": estimate.get("total_cost_ngn"),
            "currency": estimate.get("currency", "NGN"),
            "rules_version": estimate.get("rules_version"),
            "provenance": estimate.get("provenance", {}),
            "estimate_note": estimate.get("note"),
            "demand_id": demand_id,
            "destination_state": destination_state,
            "required_on": availability.get("required_on"),
            "availability_confirmed": availability["confirmed_availability"],
            "vehicles": availability.get("vehicles", []),
            "vehicle_count": availability.get("vehicle_count", 0),
            "availability_basis": availability.get("basis"),
            "availability_claim_text": availability.get("claim"),
            "availability_claim": availability["availability_claim"],
            "confidence": 0.85 if estimate.get("estimate_available") else 0.35,
            "source": "app.services.logistics.estimate_transport + available_vehicles",
            "disclosure": estimate.get("note") or (
                "Cost estimate only; availability is claimed only from confirmed VehicleAvailability rows."
            ),
        }

    def reason_facts(self, facts: dict[str, Any]) -> dict[str, Any]:
        return {
            "estimate_available": facts.get("estimate_available", False),
            "distance_km": facts.get("distance_km"),
            "weight_tonnes": facts.get("weight_tonnes"),
            "total_cost_ngn": facts.get("total_cost_ngn"),
            "availability_confirmed": facts.get("availability_confirmed", False),
            "confidence": facts.get("confidence", 0.5),
        }
