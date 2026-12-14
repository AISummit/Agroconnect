"""The AGROCONNECT multi-agent team.

Each agent is a class with a name, a documented responsibility and a
``run(db, state) -> AgentOutcome`` method. Agents read real rows through
:mod:`app.ai.tools` (every call is recorded for the ``tool_invocations`` trace)
and return an output envelope that always carries provenance, a confidence value
and explicit disclosures. An agent returns ``status="insufficient_data"``
instead of inventing a number when the data is not there; genuine errors raise
and are handled by the graph's retry/failure path.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import llm as llm_module
from app.ai._state import AgentState, json_safe
from app.ai.toolkit import Toolbox, get_demand, get_listing, listing_summary, tool_catalog
from app.constants import (
    CURRENCY,
    DEFAULT_SHELF_LIFE_DAYS,
    LISTING_SELLABLE,
    PLATFORM_FEE_RATE,
    QUALITY_GRADES,
)
from app.core.errors import ValidationFailed
from app.models import Crop, DemandRequest, ProduceListing, QualityAssessment, User, utcnow
from app.services import units as unit_service
from app.services.geo import KWARA_LGAS, STATE_CENTROIDS

APPROVAL_INTENTS = {"new_listing", "match_request"}
QUALITY_IMPORTANT_INTENTS = {"new_listing", "quality_check"}
RISK_LEVEL_WEIGHT = {"low": 0.95, "medium": 0.85, "high": 0.7, "critical": 0.5}

_UNIT_ALIASES: dict[str, str] = {
    "crate": "crate", "crates": "crate", "carton": "crate", "cartons": "crate",
    "kg": "kg", "kilogram": "kg", "kilograms": "kg", "kilo": "kg", "kilos": "kg",
    "tonne": "tonne", "tonnes": "tonne", "ton": "tonne", "tons": "tonne",
    "basket": "basket", "baskets": "basket", "tuber": "tuber", "tubers": "tuber",
    "bunch": "bunch", "bunches": "bunch", "piece": "piece", "pieces": "piece",
    "litre": "litre", "litres": "litre", "liter": "litre", "liters": "litre",
    "bag": "bag", "bags": "bag",
}

_QUANTITY_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(crates?|cartons?|kilograms?|kilos?|kg|tonnes?|tons?|baskets?|"
    r"tubers?|bunches?|pieces?|litres?|liters?|bags?)",
    re.IGNORECASE,
)


@dataclass
class AgentOutcome:
    """What an agent returns to the orchestrating node."""

    output: dict[str, Any]
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    provider_meta: dict[str, Any] = field(default_factory=dict)
    updates: dict[str, Any] = field(default_factory=dict)

    @property
    def status(self) -> str:
        return str(self.output.get("status", "ok"))


def _envelope(
    agent: str,
    *,
    status: str,
    summary: str,
    data: dict[str, Any] | None = None,
    provenance: list[dict[str, Any]] | None = None,
    confidence: float = 0.5,
    disclosures: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "agent": agent,
        "status": status,
        "summary": summary,
        "data": json_safe(data or {}),
        "provenance": json_safe(provenance or []),
        "confidence": round(float(confidence), 3),
        "disclosures": list(disclosures or []),
        "generated_at": utcnow().isoformat(),
    }


# --------------------------------------------------------------------------- #
# deterministic extraction helpers
# --------------------------------------------------------------------------- #
def crop_index(db: Session) -> list[Crop]:
    return list(db.execute(select(Crop).where(Crop.is_active.is_(True))).scalars().all())


def _crop_from_context(db: Session, context: dict[str, Any]) -> tuple[Crop | None, str | None]:
    crop_id = context.get("crop_id")
    if crop_id:
        crop = db.get(Crop, crop_id)
        if crop:
            return crop, "context.crop_id"
    name = context.get("crop_name") or context.get("crop")
    if name:
        crop = next((c for c in crop_index(db) if c.name.lower() == str(name).strip().lower()), None)
        if crop:
            return crop, "context.crop_name"
    return None, None


def _crop_from_text(db: Session, text: str) -> tuple[Crop | None, str | None]:
    lowered = (text or "").lower()
    for crop in crop_index(db):
        if re.search(rf"\b{re.escape(crop.name.lower())}\b", lowered):
            return crop, "message"
    return None, None


def _extract_quantity_unit(text: str, crop: Crop | None) -> tuple[float | None, str | None, str | None]:
    match = _QUANTITY_RE.search(text or "")
    if not match:
        return None, None, None
    quantity = float(match.group(1).replace(",", ""))
    alias = match.group(2).lower()
    unit = _UNIT_ALIASES.get(alias, "kg")
    if unit == "bag":
        default = (crop.default_unit if crop else None) or "bag_50"
        unit = default if default.startswith("bag") else "bag_50"
    return quantity, unit, f"message token '{match.group(0)}'"


def _extract_location(text: str) -> tuple[str | None, str | None, str | None]:
    lowered = (text or "").lower()
    for name in KWARA_LGAS:
        if name.lower() in lowered:
            return "Kwara", name, f"message LGA match '{name}'"
    for name in STATE_CENTROIDS:
        if name.lower() in lowered:
            return name, None, f"message state match '{name}'"
    return None, None, None


def _extract_harvest(text: str) -> tuple[date | None, str | None]:
    lowered = (text or "").lower()
    today = utcnow().date()
    if "harvest today" in lowered or "harvested today" in lowered or "ready today" in lowered:
        return today, "message: harvested today"
    if "harvest tomorrow" in lowered or "ready tomorrow" in lowered:
        return today + timedelta(days=1), "message: harvest tomorrow"
    match = re.search(r"(\d{4}-\d{2}-\d{2})", text or "")
    if match:
        try:
            return date.fromisoformat(match.group(1)), f"message date '{match.group(1)}'"
        except ValueError:  # pragma: no cover - regex already constrains shape
            return None, None
    return None, None


class ListingExtraction(BaseModel):
    crop_name: str = ""
    quantity: float = 0.0
    unit: str = "kg"
    quality_grade: str = ""
    state: str = ""
    lga: str = ""
    harvest_date: str = ""
    notes: str = ""


def _extract_listing(
    db: Session,
    *,
    message: str,
    context: dict[str, Any],
    listing: ProduceListing | None,
    user: User | None,
    llm_result: llm_module.LLMResult | None = None,
) -> dict[str, Any]:
    """Rule-based extraction, optionally refined by the configured LLM."""
    crop: Crop | None = None
    crop_source: str | None = None
    if listing is not None and listing.crop_id:
        crop = db.get(Crop, listing.crop_id)
        crop_source = "listing record" if crop else None
    if crop is None:
        crop, crop_source = _crop_from_context(db, context)
    if crop is None:
        crop, crop_source = _crop_from_text(db, message)

    quantity: float | None = float(listing.quantity) if listing and listing.quantity else None
    unit: str | None = listing.unit if listing else None
    quantity_source = "listing record" if listing else None
    msg_qty, msg_unit, msg_source = _extract_quantity_unit(message, crop)
    if msg_qty is not None:
        quantity, unit, quantity_source = msg_qty, msg_unit, msg_source
    unit = unit or (crop.default_unit if crop else "kg")

    state, lga, location_source = _extract_location(message)
    if not state:
        if listing and listing.state:
            state, lga, location_source = listing.state, listing.lga, "listing record"
        elif context.get("state"):
            state, lga, location_source = context.get("state"), context.get("lga"), "request context"
        elif user is not None and user.state:
            state, lga, location_source = user.state, user.lga, "user profile"

    harvest_date, harvest_source = _extract_harvest(message)
    if harvest_date is None and listing is not None and listing.harvest_date:
        harvest_date, harvest_source = listing.harvest_date, "listing record"

    grade = context.get("quality_grade") if context.get("quality_grade") in QUALITY_GRADES else None
    if grade is None and listing is not None:
        grade = listing.quality_grade

    notes: list[str] = []
    if llm_result is not None and llm_result.provider != "heuristic":
        refined = ListingExtraction(**llm_result.data)
        if refined.crop_name and crop is None:
            candidate = next((c for c in crop_index(db) if c.name.lower() == refined.crop_name.lower()), None)
            if candidate:
                crop, crop_source = candidate, f"llm:{llm_result.provider}"
        if refined.quantity and quantity is None:
            quantity, quantity_source = refined.quantity, f"llm:{llm_result.provider}"
        if refined.unit:
            unit = refined.unit
        if refined.state and not state:
            state, location_source = refined.state, f"llm:{llm_result.provider}"
        if refined.lga and not lga:
            lga = refined.lga
        if refined.quality_grade in QUALITY_GRADES and not grade:
            grade = refined.quality_grade
        if refined.harvest_date and not harvest_date:
            try:
                harvest_date = date.fromisoformat(refined.harvest_date)
                harvest_source = f"llm:{llm_result.provider}"
            except ValueError:
                notes.append("LLM returned an unparseable harvest_date; ignored.")
        if refined.notes:
            notes.append(refined.notes)

    factor, factor_source = unit_service.kg_per_unit(
        db, unit or "kg", crop.id if crop else None, crop.name if crop else None
    )
    quantity_kg = round(float(quantity) * float(factor), 3) if quantity else None
    return {
        "crop": crop.name if crop else None,
        "crop_id": crop.id if crop else None,
        "crop_source": crop_source,
        "quantity": quantity,
        "unit": unit,
        "quantity_kg": quantity_kg,
        "quantity_source": quantity_source,
        "kg_per_unit": factor,
        "unit_factor_source": factor_source,
        "quality_grade": grade,
        "state": state,
        "lga": lga,
        "location_source": location_source,
        "harvest_date": harvest_date.isoformat() if harvest_date else None,
        "harvest_source": harvest_source,
        "notes": notes,
    }


# --------------------------------------------------------------------------- #
# base agent
# --------------------------------------------------------------------------- #
class BaseAgent:
    name = "base"
    responsibility = ""
    tool_names: tuple[str, ...] = ()

    def run(self, db: Session, state: AgentState) -> AgentOutcome:  # pragma: no cover - abstract
        raise NotImplementedError

    def toolbox(self, db: Session) -> Toolbox:
        return Toolbox(db, agent=self.name)

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "responsibility": self.responsibility,
            "tools": list(self.tool_names),
        }


# --------------------------------------------------------------------------- #
# supply
# --------------------------------------------------------------------------- #
class SupplyAgent(BaseAgent):
    name = "supply"
    responsibility = (
        "Extract crop/quantity/unit/location/harvest from the request, validate the listing, "
        "normalise units and report local supply balance."
    )
    tool_names = ("open_listings", "market_series")

    def run(self, db: Session, state: AgentState) -> AgentOutcome:
        tb = self.toolbox(db)
        context = dict(state.get("context") or {})
        message = state.get("message", "")
        user = db.get(User, state["user_id"]) if state.get("user_id") else None

        listing: ProduceListing | None = None
        listing_id = state.get("listing_id") or context.get("listing_id")
        if listing_id:
            listing = tb.call("listing_lookup", {"listing_id": listing_id},
                              lambda: get_listing(db, listing_id))

        rules = _extract_listing(db=db, message=message, context=context, listing=listing, user=user)
        llm_result: llm_module.LLMResult | None = None
        provider_meta: dict[str, Any] = {}
        tokens_in = tokens_out = 0
        cost = 0.0
        try:
            llm = llm_module.get_llm()
            llm_result = llm.structured(
                "Extract the produce listing fields from the message. Use only what the message or "
                "context supports; leave fields blank when unknown.",
                ListingExtraction,
                {
                    "message": message,
                    "context": context,
                    "heuristic_hint": {
                        "crop_name": rules["crop"] or "",
                        "quantity": rules["quantity"] or 0.0,
                        "unit": rules["unit"] or "kg",
                        "quality_grade": rules["quality_grade"] or "",
                        "state": rules["state"] or "",
                        "lga": rules["lga"] or "",
                        "harvest_date": rules["harvest_date"] or "",
                        "notes": "",
                    },
                },
            )
            provider_meta = llm_result.meta
            tokens_in, tokens_out, cost = llm_result.tokens_in, llm_result.tokens_out, llm_result.cost_usd
        except llm_module.LLMError as exc:
            provider_meta = {"provider": "heuristic", "model": "deterministic-rules-v1",
                             "fallback_reason": f"structured extraction failed: {exc}"}

        extraction = _extract_listing(
            db=db, message=message, context=context, listing=listing, user=user, llm_result=llm_result
        )

        validation: dict[str, Any] = {"ok": True, "checks": [], "issues": []}
        if listing is not None:
            available = max(float(listing.quantity_kg or 0) - float(listing.quantity_reserved or 0), 0.0)
            checks = [
                ("sellable_status", listing.status in LISTING_SELLABLE,
                 f"status '{listing.status}'"),
                ("unreserved_stock", available > 0, f"{round(available, 2)} kg unreserved"),
                ("price_present", listing.unit_price is not None, "unit price recorded"),
                ("expiry_in_future",
                 bool(listing.expires_at and listing.expires_at.replace(tzinfo=listing.expires_at.tzinfo or timezone.utc) > utcnow()),
                 f"expires_at {json_safe(listing.expires_at)}"),
            ]
            for key, passed, detail in checks:
                validation["checks"].append({"check": key, "passed": bool(passed), "detail": detail})
                if not passed:
                    validation["issues"].append(f"{key}: {detail}")
            if extraction["crop_id"] and listing.crop_id and extraction["crop_id"] != listing.crop_id:
                validation["issues"].append("message crop does not match the listing crop")
            validation["ok"] = not validation["issues"]

        crop_id = extraction["crop_id"] or (listing.crop_id if listing else None)
        open_rows: dict[str, Any] = {"count": 0, "total_available_kg": 0.0, "open_listings": []}
        if crop_id:
            open_rows = tb.call(
                "open_listings",
                {"crop_id": crop_id, "state": extraction["state"], "limit": 25,
                 "exclude_listing_id": listing.id if listing else None},
            )
        qty_kg = extraction["quantity_kg"] or 0.0
        local_supply = float(open_rows.get("total_available_kg") or 0.0)
        if qty_kg:
            if local_supply >= qty_kg * 3:
                position = "surplus"
            elif local_supply < qty_kg:
                position = "shortage"
            else:
                position = "balanced"
        else:
            position = "unknown"

        disclosures: list[str] = []
        if not extraction["crop_id"]:
            disclosures.append("Crop could not be identified from the message or context.")
        if extraction["quantity_kg"] is None:
            disclosures.append("Quantity could not be determined; no volume was assumed.")
        if listing is None:
            disclosures.append("No listing record is attached to this request; extraction is unverified.")
        if not validation["ok"]:
            disclosures.append("Listing validation reported issues: " + "; ".join(validation["issues"]))
        if extraction["state"] is None:
            disclosures.append("Location unknown; supply balance is not state-scoped.")

        confidence = 0.35
        if extraction["crop_id"]:
            confidence += 0.2
        if extraction["quantity_kg"] is not None:
            confidence += 0.15
        if listing is not None:
            confidence += 0.2
        if extraction["state"]:
            confidence += 0.05
        confidence = min(confidence, 0.95)

        data = {
            "extraction": extraction,
            "listing": listing_summary(db, listing) if listing else None,
            "validation": validation,
            "market_supply": {
                "open_listings": open_rows.get("count", 0),
                "available_kg": round(local_supply, 3),
                "position": position,
                "basis": "other open listings for the same crop"
                         + (f" in {extraction['state']}" if extraction["state"] else " (all states)"),
            },
            "provider": provider_meta,
        }
        summary = (
            f"Supply intake: {extraction['quantity'] or '?'} {extraction['unit']} "
            f"of {extraction['crop'] or 'unknown crop'} at {extraction['lga'] or extraction['state'] or 'unknown location'}; "
            f"listing {'validated' if validation['ok'] else 'has issues'}"
            + ("" if listing else " (no listing record)")
            + f"; local {position} position ({round(local_supply, 1)} kg competing supply)."
        )
        updates: dict[str, Any] = {}
        if extraction["crop_id"]:
            updates["crop_id"] = extraction["crop_id"]
        if extraction["crop"]:
            updates["crop_name"] = extraction["crop"]
        if listing is not None:
            updates["listing_id"] = listing.id

        return AgentOutcome(
            output=_envelope(self.name, status="ok" if validation["ok"] else "needs_review",
                             summary=summary, data=data, confidence=confidence,
                             provenance=[{"source": "produce_listings", "record": listing.reference if listing else None},
                                         {"source": "message + rules", "record": "deterministic extraction",
                                          "confidence": confidence}],
                             disclosures=disclosures),
            tool_calls=tb.calls,
            tokens_in=tokens_in, tokens_out=tokens_out, cost_usd=cost,
            provider_meta=provider_meta,
            updates=updates,
        )


# --------------------------------------------------------------------------- #
# demand
# --------------------------------------------------------------------------- #
class DemandAgent(BaseAgent):
    name = "demand"
    responsibility = (
        "Aggregate buyer demand, recurring demand and unmet volume; forecast only from observed demand rows."
    )
    tool_names = ("open_demands",)

    def run(self, db: Session, state: AgentState) -> AgentOutcome:
        tb = self.toolbox(db)
        crop_id = state.get("crop_id")
        crop_name = state.get("crop_name")
        listing_id = state.get("listing_id")
        if not crop_id and listing_id:
            listing = get_listing(db, listing_id)
            crop_id, crop_name = listing.crop_id, listing.crop_name
        if not crop_id and not crop_name:
            supply = (state.get("agent_outputs") or {}).get("supply", {})
            extraction = (supply.get("data") or {}).get("extraction") or {}
            crop_id = extraction.get("crop_id")
            crop_name = extraction.get("crop")

        if not crop_id and not crop_name:
            return AgentOutcome(
                output=_envelope(self.name, status="insufficient_data",
                                 summary="No crop anchor is available, so buyer demand cannot be aggregated.",
                                 data={"open_demands": [], "count": 0},
                                 confidence=0.2,
                                 disclosures=["Provide crop_id/crop_name or a listing id."]),
                tool_calls=tb.calls,
            )

        result = tb.call(
            "open_demands",
            {"crop_id": crop_id, "crop_name": None if crop_id else crop_name,
             "state": state.get("context", {}).get("state"), "limit": 50,
             "exclude_demand_id": state.get("demand_id")},
        )
        demands = result.get("open_demands", [])
        by_state: dict[str, float] = {}
        by_buyer: dict[str, float] = {}
        recurring: list[dict[str, Any]] = []
        for item in demands:
            by_state[item["state"] or "unknown"] = round(
                by_state.get(item["state"] or "unknown", 0.0) + item["unmet_kg"], 3)
            by_buyer[item["buyer_id"]] = round(by_buyer.get(item["buyer_id"], 0.0) + item["unmet_kg"], 3)
            if item["is_recurring"]:
                recurring.append({"demand_id": item["id"], "reference": item["reference"],
                                  "unmet_kg": item["unmet_kg"]})
        total_unmet = round(sum(item["unmet_kg"] for item in demands), 3)

        outlook = None
        dated = [item for item in demands if item.get("required_by")]
        if len(dated) >= 2 and total_unmet > 0:
            soonest = min(date.fromisoformat(item["required_by"]) for item in dated if item["required_by"])
            days = max((soonest - utcnow().date()).days, 1)
            outlook = {
                "is_estimate": True,
                "basis": f"{total_unmet} kg unmet across {len(demands)} open demands; soonest requirement in {days} day(s)",
                "weekly_run_rate_kg": round(total_unmet * 7 / max(days, 1), 3),
                "note": "Run-rate projection from open demands; use POST /forecast/run for a trained projection.",
            }

        disclosures = []
        if not demands:
            disclosures.append("No open demand exists for this crop yet.")
        if outlook is None:
            disclosures.append("Fewer than two dated demands: no demand outlook is projected.")

        confidence = min(0.35 + 0.1 * min(len(demands), 4) + (0.1 if total_unmet else 0.0), 0.85)
        data = {
            "count": result.get("count", 0),
            "total_unmet_kg": total_unmet,
            "recurring": recurring,
            "aggregate_by_state": by_state,
            "aggregate_by_buyer": by_buyer,
            "open_demands": demands[:10],
            "demand_outlook": outlook,
        }
        summary = (
            f"{len(demands)} open demand(s) for {crop_name or crop_id}: {total_unmet} kg unmet"
            + (f" across {len(by_state)} state(s)" if by_state else "")
            + (f", {len(recurring)} recurring" if recurring else "")
            + "."
        )
        updates: dict[str, Any] = {}
        if not state.get("crop_id") and crop_id:
            updates["crop_id"] = crop_id
        return AgentOutcome(
            output=_envelope(self.name, status="ok" if demands else "insufficient_data",
                             summary=summary, data=data, confidence=confidence,
                             disclosures=disclosures,
                             provenance=[{"source": "demand_requests", "records": len(demands)}]),
            tool_calls=tb.calls,
            updates=updates,
        )


# --------------------------------------------------------------------------- #
# market
# --------------------------------------------------------------------------- #
class MarketAgent(BaseAgent):
    name = "market"
    responsibility = (
        "Retrieve verified price observations with provenance, compare markets, compute trend and "
        "recommend a price; disclose stale or missing data instead of inventing a price."
    )
    tool_names = ("market_series", "market_recommendation", "market_comparison", "market_trend")

    def run(self, db: Session, state: AgentState) -> AgentOutcome:
        tb = self.toolbox(db)
        crop_id = state.get("crop_id")
        crop_name = state.get("crop_name")
        listing = get_listing(db, state["listing_id"]) if state.get("listing_id") else None
        if listing is not None:
            crop_id, crop_name = listing.crop_id, listing.crop_name
        if not crop_id and not crop_name:
            supply = (state.get("agent_outputs") or {}).get("supply", {})
            extraction = (supply.get("data") or {}).get("extraction") or {}
            crop_id, crop_name = extraction.get("crop_id"), extraction.get("crop")

        if not crop_id and not crop_name:
            return AgentOutcome(
                output=_envelope(self.name, status="insufficient_data",
                                 summary="No crop is identified, so no market observation can be retrieved.",
                                 data={"available": False,
                                       "disclosure": "No crop identified: no market price is looked up or reported."},
                                 confidence=0.1,
                                 disclosures=["Provide a crop or a listing so market data can be looked up."]),
                tool_calls=tb.calls,
            )

        context = state.get("context") or {}
        region = context.get("state") or (listing.state if listing else None)
        series = tb.call("market_series", {"crop_id": crop_id, "crop_name": None if crop_id else crop_name,
                                           "state": region, "limit": 50})
        stats = series.get("stats") or {}
        grade = context.get("quality_grade") or (listing.quality_grade if listing else None)
        quantity_kg = context.get("quantity_kg")
        if listing is not None and quantity_kg is None:
            supply = (state.get("agent_outputs") or {}).get("supply", {})
            quantity_kg = ((supply.get("data") or {}).get("extraction") or {}).get("quantity_kg")
        recommendation = tb.call(
            "market_recommendation",
            {"crop_id": crop_id, "crop_name": None if crop_id else crop_name, "state": region,
             "grade": grade, "quantity_kg": quantity_kg,
             "unit": listing.unit if listing else "kg"},
        )
        comparison = tb.call("market_comparison", {"crop_id": crop_id, "crop_name": None if crop_id else crop_name,
                                                   "state": region})
        trend = tb.call("market_trend", {"crop_id": crop_id, "crop_name": None if crop_id else crop_name,
                                         "state": region, "days": 30})

        points = series.get("points") or []
        provenance = [
            {"source": point["source"], "observed_at": point["observed_at"],
             "confidence": point["confidence"], "market": point["market_name"],
             "verified": point["verified"], "stale": point["stale"]}
            for point in points[:5]
        ]
        disclosures: list[str] = []
        if not series.get("available"):
            disclosures.append("No market price observation exists for this crop; no price was produced.")
        elif series.get("verification") != "verified_observation":
            disclosures.append("No verified observation: the figures come from unverified observations.")
        if stats.get("stale_samples") and not stats.get("fresh_samples"):
            disclosures.append(
                f"All {stats['stale_samples']} observation(s) are older than the "
                f"{stats.get('freshness_policy_hours', 72)}h freshness policy."
            )
        if recommendation.get("is_estimate"):
            disclosures.append("The recommendation is an estimate (see its notes).")
        if comparison.get("spread_pct") is None and comparison.get("markets"):
            disclosures.append("Market spread could not be computed from the available medians.")

        available = bool(series.get("available"))
        confidence = 0.2
        if available:
            confidence = min(0.9, 0.35 + 0.5 * float(stats.get("mean_confidence") or 0.4))
            if series.get("verification") != "verified_observation":
                confidence *= 0.8
        data = {
            "available": available,
            "verification": series.get("verification"),
            "stats": stats,
            "points_count": len(points),
            "points": points[:10],
            "recommendation": recommendation,
            "comparison": {
                "best_market": comparison.get("best_market"),
                "worst_market": comparison.get("worst_market"),
                "spread_pct": comparison.get("spread_pct"),
                "markets": comparison.get("markets", [])[:5],
            },
            "trend": {
                "direction": trend.get("direction"),
                "slope_per_day": trend.get("slope_per_day"),
                "r2": trend.get("r2"),
                "points": trend.get("points", [])[:10],
                "notes": trend.get("notes"),
            },
            "region_filter": region,
        }
        # One-sentence, human-readable disclosure so a consumer always knows how
        # the figures were obtained (or why none were).
        data["disclosure"] = (
            " ".join(disclosures)
            if disclosures
            else (
                f"{stats.get('sample_size', 0)} observation(s) from "
                f"{stats.get('market_count', 0)} market(s); "
                f"verification={series.get('verification')}."
            )
        )
        if not available:
            summary = (
                f"No market observation exists yet for {crop_name or crop_id}"
                + (f" in {region}" if region else "")
                + "; no price is reported."
            )
        else:
            median = stats.get("median_price_per_kg")
            summary = (
                f"{stats.get('sample_size', 0)} observation(s) from {stats.get('market_count', 0)} market(s): "
                f"median {median} {CURRENCY}/kg"
                + (f", trend {trend.get('direction')}" if trend.get("direction") else "")
                + (f"; best market {comparison.get('best_market')}" if comparison.get("best_market") else "")
                + f"; verification={series.get('verification')}."
            )
        updates: dict[str, Any] = {}
        if not state.get("crop_id") and crop_id:
            updates["crop_id"] = crop_id
        return AgentOutcome(
            output=_envelope(self.name, status="ok" if available else "insufficient_data",
                             summary=summary, data=data, provenance=provenance,
                             confidence=confidence, disclosures=disclosures),
            tool_calls=tb.calls,
            updates=updates,
        )


# --------------------------------------------------------------------------- #
# matching
# --------------------------------------------------------------------------- #
class MatchingAgent(BaseAgent):
    name = "matching"
    responsibility = (
        "Rank supply/demand pairs with the explainable scoring service, persist the matches and "
        "report insufficient coverage instead of forcing a match."
    )
    tool_names = ("rank_listing_matches", "rank_demand_matches", "persist_match")

    def run(self, db: Session, state: AgentState) -> AgentOutcome:
        tb = self.toolbox(db)
        listing_id = state.get("listing_id")
        demand_id = state.get("demand_id")
        if not listing_id:
            supply = (state.get("agent_outputs") or {}).get("supply", {})
            listing_id = (((supply.get("data") or {}).get("listing") or {}).get("id"))
        if not listing_id and not demand_id:
            return AgentOutcome(
                output=_envelope(self.name, status="insufficient_data",
                                 summary="No listing or demand anchor is available to match.",
                                 data={"matches": [], "count": 0}, confidence=0.15,
                                 disclosures=["Provide listing_id or demand_id."]),
                tool_calls=tb.calls,
            )

        if listing_id:
            ranking = tb.call("rank_listing_matches", {"listing_id": listing_id, "limit": 10})
        else:
            ranking = tb.call("rank_demand_matches", {"demand_id": demand_id, "limit": 10})

        matches = ranking.get("matches", [])
        persisted = {"created": 0, "updated": 0, "match_ids": []}
        for match in matches[:5]:
            if not match.get("feasible"):
                continue
            record = tb.call(
                "persist_match",
                {"listing_id": match["listing_id"], "demand_id": match["demand_id"],
                 "agent_task_id": state.get("task_id")},
            )
            persisted["created" if record.get("created") else "updated"] += 1
            persisted["match_ids"].append(record.get("match_id"))

        disclosures: list[str] = []
        if not matches:
            disclosures.append("No candidate pairing reached the scoring threshold.")
        elif ranking.get("insufficient"):
            disclosures.append(
                f"Only {len(matches)} candidate(s) found; coverage is thin for this request."
            )
        if matches and not any(m.get("feasible") for m in matches):
            disclosures.append("All candidate pairings are blocked; see the blockers on each match.")

        confidence = 0.3 + 0.1 * min(len(matches), 4) + (0.15 if persisted["created"] or persisted["updated"] else 0.0)
        best = matches[0] if matches else None
        data = {
            "anchor": ranking.get("anchor"),
            "count": len(matches),
            "feasible_count": ranking.get("feasible_count", 0),
            "insufficient": ranking.get("insufficient"),
            "matches": matches[:10],
            "best_match": best,
            "persisted": persisted,
            "weights": (best or {}).get("weights"),
        }
        summary = (
            f"{len(matches)} ranked pairing(s) ({ranking.get('feasible_count', 0)} feasible)"
            + (f"; best {best['score']}/100 with {best['demand_reference']}" if best else "")
            + f"; {persisted['created']} new match row(s)."
        )
        updates: dict[str, Any] = {}
        if best and not state.get("demand_id"):
            updates["demand_id"] = best["demand_id"]
        return AgentOutcome(
            output=_envelope(self.name, status="ok" if matches else "insufficient_data",
                             summary=summary, data=data, confidence=min(confidence, 0.9),
                             disclosures=disclosures,
                             provenance=[{"source": "app.services.matching.rank_matches",
                                          "weights": (best or {}).get("weights")}]),
            tool_calls=tb.calls,
            updates=updates,
        )


# --------------------------------------------------------------------------- #
# logistics
# --------------------------------------------------------------------------- #
class LogisticsAgent(BaseAgent):
    name = "logistics"
    responsibility = (
        "Estimate transport cost and route, and report confirmed vehicle availability only when a "
        "VehicleAvailability row exists."
    )
    tool_names = ("transport_estimate", "available_vehicles")

    def run(self, db: Session, state: AgentState) -> AgentOutcome:
        tb = self.toolbox(db)
        outputs = state.get("agent_outputs") or {}
        listing_id = state.get("listing_id") or (((outputs.get("supply") or {}).get("data") or {}).get("listing") or {}).get("id")
        matching_data = ((outputs.get("matching") or {}).get("data") or {})
        best_match = matching_data.get("best_match") or {}
        demand_id = state.get("demand_id") or best_match.get("demand_id")

        if not listing_id:
            return AgentOutcome(
                output=_envelope(self.name, status="insufficient_data",
                                 summary="No listing is available, so transport cannot be estimated.",
                                 data={"confirmed_availability": False}, confidence=0.15,
                                 disclosures=["Provide a listing (and ideally a matched buyer)."]),
                tool_calls=tb.calls,
            )

        listing = get_listing(db, listing_id)
        available_kg = max(float(listing.quantity_kg or 0) - float(listing.quantity_reserved or 0), 0.0)
        weight_kg = available_kg
        if best_match.get("demand", {}).get("unmet_kg"):
            weight_kg = min(available_kg, float(best_match["demand"]["unmet_kg"]))
        context = state.get("context") or {}
        if context.get("quantity_kg"):
            weight_kg = min(weight_kg, float(context["quantity_kg"]))

        estimate = tb.call(
            "transport_estimate",
            {"listing_id": listing.id, "demand_id": demand_id, "weight_kg": weight_kg,
             "refrigerated": bool(context.get("refrigerated", True))},
        )
        vehicles = tb.call(
            "available_vehicles",
            {"origin_state": listing.state, "destination_state": None,
             "weight_kg": weight_kg, "required_on": None},
        )

        disclosures: list[str] = []
        if not vehicles.get("confirmed"):
            disclosures.append(
                "No VehicleAvailability row confirms a transporter for this route/weight; "
                "availability is unconfirmed."
            )
        if estimate.get("source", "").startswith("app.ai.toolkit"):
            disclosures.append(
                "Transport cost uses the documented platform cost rule (fallback), not a carrier quote."
            )
        confidence = 0.55 + (0.15 if vehicles.get("confirmed") else 0.0)
        data = {
            "route": {
                "listing_reference": listing.reference,
                "origin_state": listing.state,
                "origin_lga": listing.lga,
                "demand_id": demand_id,
                "destination_state": (best_match.get("demand") or {}).get("state"),
            },
            "weight_kg": round(weight_kg, 3),
            "distance_km": estimate.get("distance_km"),
            "estimated_cost": estimate.get("cost"),
            "cost_breakdown": estimate.get("cost_breakdown"),
            "cost_provenance": estimate.get("provenance"),
            "is_estimate": True,
            "vehicles": vehicles,
            "confirmed_availability": bool(vehicles.get("confirmed")),
        }
        summary = (
            f"Transport for {round(weight_kg, 1)} kg over {estimate.get('distance_km') or 0} km is about "
            f"{CURRENCY} {estimate.get('cost')}; "
            + (f"{vehicles.get('count')} confirmed vehicle(s) available."
               if vehicles.get("confirmed") else "no confirmed vehicle availability yet.")
        )
        return AgentOutcome(
            output=_envelope(self.name, status="ok", summary=summary, data=data,
                             confidence=min(confidence, 0.85), disclosures=disclosures,
                             provenance=[{"source": estimate.get("provenance")},
                                         {"source": vehicles.get("basis")}]),
            tool_calls=tb.calls,
        )


# --------------------------------------------------------------------------- #
# quality
# --------------------------------------------------------------------------- #
class QualityAgent(BaseAgent):
    name = "quality"
    responsibility = (
        "Assess produce quality from images with the configured provider; the heuristic provider is "
        "labelled and never presented as a certified inspection."
    )
    tool_names = ("quality_image_stats",)

    def run(self, db: Session, state: AgentState) -> AgentOutcome:
        from app.services import quality as quality_service

        tb = self.toolbox(db)
        outputs = state.get("agent_outputs") or {}
        listing_id = state.get("listing_id") or (((outputs.get("supply") or {}).get("data") or {}).get("listing") or {}).get("id")
        if not listing_id:
            return AgentOutcome(
                output=_envelope(self.name, status="insufficient_data",
                                 summary="No listing is attached, so there is nothing to assess.",
                                 data={"method": quality_service.NO_IMAGE_METHOD}, confidence=0.15,
                                 disclosures=["Provide a listing id or a listing in context."]),
                tool_calls=tb.calls,
            )

        listing = get_listing(db, listing_id)
        context = state.get("context") or {}
        image_url = context.get("image_url")
        image_bytes = None
        if isinstance(image_url, str) and image_url.startswith("data:"):
            import base64 as _base64

            _, _, encoded = image_url.partition(",")
            try:
                image_bytes = _base64.b64decode(encoded)
                image_url = None
            except Exception:  # keep the data url and let the service try it
                image_bytes = None
        stats = tb.call("quality_image_stats", {"listing_id": listing.id})
        try:
            assessment, payload = quality_service.assess_listing(
                db, listing,
                image_bytes=image_bytes,
                image_url=image_url,
                agent_execution_id=state.get("current_execution_id"),
                assessed_by="agent",
            )
        except ValidationFailed:
            # No image anywhere: persist an explicit "no image" assessment so the
            # absence of visual evidence is itself recorded and labelled.
            crop = db.get(Crop, listing.crop_id) if listing.crop_id else None
            shelf_days = float(
                getattr(crop, "default_shelf_life_days", None)
                or getattr(crop, "shelf_life_days", None)
                or DEFAULT_SHELF_LIFE_DAYS
            )
            assessment = QualityAssessment(
                listing_id=listing.id,
                image_url=None,
                agent_execution_id=state.get("current_execution_id"),
                grade_suggestion=None,
                confidence=0.15,
                visible_indicators={
                    "provider": "heuristic",
                    "reason": "no image attached to the listing or supplied in context",
                },
                damage_detected=False,
                damage_notes="Not assessed: no image was available.",
                shelf_life_estimate_days=shelf_days,
                method=quality_service.NO_IMAGE_METHOD,
                assessed_by="agent",
                is_demo=bool(listing.is_demo),
            )
            db.add(assessment)
            db.flush()
            payload = quality_service.assessment_payload(db, assessment)
        disclosures = [
            payload.get("disclosure") or quality_service.DISCLOSURE,
        ]
        if payload.get("recommend_inspection"):
            disclosures.append("Confidence is low or damage is possible: recommend a certified inspection.")
        data = {
            "assessment_id": payload["id"],
            "method": payload["method"],
            "grade_suggestion": payload["grade_suggestion"],
            "confidence": payload["confidence"],
            "damage_detected": payload["damage_detected"],
            "damage_notes": payload["damage_notes"],
            "shelf_life_estimate_days": payload["shelf_life_estimate_days"],
            "visible_indicators": payload["visible_indicators"],
            "recommend_inspection": payload["recommend_inspection"],
            "is_certified_inspection": False,
            "image_stats_tool": stats,
        }
        if payload["method"] == quality_service.NO_IMAGE_METHOD:
            status = "insufficient_data"
            summary = "No image is attached to the listing; only the crop shelf-life profile is reported."
        else:
            status = "ok"
            summary = (
                f"Visual quality estimate for {listing.reference}: grade suggestion "
                f"{payload['grade_suggestion']} at confidence {payload['confidence']} "
                f"({payload['method']}); recommend inspection={payload['recommend_inspection']}."
            )
        return AgentOutcome(
            output=_envelope(self.name, status=status, summary=summary, data=data,
                             confidence=float(payload["confidence"] or 0.2),
                             disclosures=disclosures,
                             provenance=[{"source": "quality_assessments", "record": payload["id"]}]),
            tool_calls=tb.calls,
        )


# --------------------------------------------------------------------------- #
# negotiation
# --------------------------------------------------------------------------- #
class NegotiationAgent(BaseAgent):
    name = "negotiation"
    responsibility = (
        "Build a fair, non-binding offer range strictly from verified market observations and record "
        "a structured proposal; it never sends a binding offer."
    )
    tool_names = ("offer_range",)

    def run(self, db: Session, state: AgentState) -> AgentOutcome:
        tb = self.toolbox(db)
        outputs = state.get("agent_outputs") or {}
        listing_id = state.get("listing_id") or (((outputs.get("supply") or {}).get("data") or {}).get("listing") or {}).get("id")
        listing = get_listing(db, listing_id) if listing_id else None
        crop_id = state.get("crop_id") or (listing.crop_id if listing else None)
        crop_name = state.get("crop_name") or (listing.crop_name if listing else None)
        if not crop_id and not crop_name:
            return AgentOutcome(
                output=_envelope(self.name, status="insufficient_data",
                                 summary="No crop is known, so no fair offer range can be derived.",
                                 data={"proposal": None}, confidence=0.15,
                                 disclosures=["Provide a crop or listing."]),
                tool_calls=tb.calls,
            )

        context = state.get("context") or {}
        quantity_kg = context.get("quantity_kg") or (
            max(float(listing.quantity_kg or 0) - float(listing.quantity_reserved or 0), 0.0) if listing else None
        )
        unit = listing.unit if listing else "kg"
        range_result = tb.call(
            "offer_range",
            {"crop_id": crop_id, "crop_name": None if crop_id else crop_name,
             "state": context.get("state") or (listing.state if listing else None),
             "grade": context.get("quality_grade") or (listing.quality_grade if listing else None),
             "quantity_kg": quantity_kg, "unit": unit},
        )
        recommendation = range_result["recommendation"]
        verified_only = range_result.get("verified_only") or {}
        matching_data = ((outputs.get("matching") or {}).get("data") or {})
        best_match = matching_data.get("best_match") or {}

        proposal = None
        disclosures: list[str] = []
        if recommendation.get("recommended_price_per_unit") is None:
            disclosures.append("No observed price exists: no numeric offer range is proposed.")
        elif not range_result.get("verified_only_available"):
            disclosures.append("Verified-only series is unavailable; the range uses unverified observations.")
        else:
            proposal = {
                "listing_id": listing.id if listing else None,
                "listing_reference": listing.reference if listing else None,
                "demand_id": best_match.get("demand_id"),
                "buyer_id": best_match.get("buyer_id"),
                "quantity_kg": quantity_kg,
                "unit": unit,
                "unit_price_low": recommendation["range"].get("low"),
                "unit_price_high": recommendation["range"].get("high"),
                "unit_price_point": recommendation.get("recommended_price_per_unit"),
                "currency": recommendation.get("currency", CURRENCY),
                "basis": "observed median/p25/p75 per kg with documented grade and volume rules",
                "sample_size": recommendation.get("sample_size"),
                "sources": recommendation.get("sources", []),
                "latest_observed_at": recommendation.get("latest_observed_at"),
                "confidence": recommendation.get("confidence"),
                "non_binding": True,
                "delivery": "structured proposal only; no binding offer has been sent",
            }
        data = {
            "proposal": proposal,
            "recommendation": recommendation,
            "verified_only_available": range_result.get("verified_only_available"),
            "verified_only_stats": (verified_only or {}).get("stats"),
            "non_binding": True,
        }
        summary = (
            f"Fair offer range for {crop_name or crop_id}: "
            + (f"{proposal['unit_price_low']} - {proposal['unit_price_high']} {CURRENCY}/{unit} "
               f"(point {proposal['unit_price_point']})" if proposal else "not available (no verified price)")
            + "; proposal is non-binding."
        )
        return AgentOutcome(
            output=_envelope(self.name, status="ok" if proposal else "insufficient_data",
                             summary=summary, data=data,
                             confidence=float(recommendation.get("confidence") or 0.2),
                             disclosures=disclosures,
                             provenance=[{"source": s} for s in (recommendation.get("sources") or [])][:5]
                             or [{"source": "no observation"}]),
            tool_calls=tb.calls,
            updates={"negotiation_proposal": data} if proposal else {},
        )


# --------------------------------------------------------------------------- #
# risk
# --------------------------------------------------------------------------- #
class RiskAgent(BaseAgent):
    name = "risk"
    responsibility = (
        "Scan duplicate listings, unusual pricing, unverified accounts and payment anomalies; persist "
        "deduplicated alerts that flag items for review without accusing anyone."
    )
    tool_names = ("listing_evidence", "risk_scan")

    def run(self, db: Session, state: AgentState) -> AgentOutcome:
        tb = self.toolbox(db)
        outputs = state.get("agent_outputs") or {}
        listing_id = state.get("listing_id") or (((outputs.get("supply") or {}).get("data") or {}).get("listing") or {}).get("id")
        evidence = None
        if listing_id:
            evidence = tb.call("listing_evidence", {"listing_id": listing_id})
        scan = tb.call(
            "risk_scan",
            {"listing_id": listing_id, "limit": 200,
             "agent_execution_id": state.get("current_execution_id")},
        )
        alerts = scan.get("alerts") or []
        highest_level = "low"
        order = {"low": 0, "medium": 1, "high": 2, "critical": 3}
        for alert in alerts:
            if order.get(alert.get("level", "low"), 0) > order[highest_level]:
                highest_level = alert["level"]
        disclosures = []
        if not alerts:
            disclosures.append("No risk signal fired for this scope; this is not proof of integrity.")
        if evidence and evidence.get("duplicate_candidates"):
            disclosures.append(
                f"{len(evidence['duplicate_candidates'])} potential duplicate listing(s) share crop/quantity/price."
            )
        confidence = 0.6 if alerts else 0.5
        data = {
            "created": scan.get("created", 0),
            "updated": scan.get("updated", 0),
            "findings": scan.get("findings", 0),
            "by_risk_type": scan.get("by_risk_type", {}),
            "highest_level": highest_level,
            "alerts": alerts[:10],
            "evidence": evidence,
            "thresholds": scan.get("thresholds"),
            "wording": "alerts flag items for review; they are not determinations of fraud",
        }
        summary = (
            f"Risk scan: {scan.get('findings', 0)} finding(s), {scan.get('created', 0)} new alert(s), "
            f"{scan.get('updated', 0)} updated; highest level {highest_level}."
        )
        return AgentOutcome(
            output=_envelope(self.name, status="ok", summary=summary, data=data,
                             confidence=confidence, disclosures=disclosures,
                             provenance=[{"source": "risk_alerts + produce_listings",
                                          "thresholds": scan.get("thresholds")}]),
            tool_calls=tb.calls,
        )


# --------------------------------------------------------------------------- #
# recommendation
# --------------------------------------------------------------------------- #
class RecommendationAgent(BaseAgent):
    name = "recommendation"
    responsibility = (
        "Compose the final recommendation from the other agents' outputs, build a proposed order when a "
        "financial commitment is implied, and expose every provenance trail."
    )
    tool_names = ("offer_range",)

    def run(self, db: Session, state: AgentState) -> AgentOutcome:
        tb = self.toolbox(db)
        outputs = state.get("agent_outputs") or {}
        intent = state.get("intent", "general")
        supply = (outputs.get("supply") or {}).get("data") or {}
        market = (outputs.get("market") or {}).get("data") or {}
        matching_data = (outputs.get("matching") or {}).get("data") or {}
        logistics = (outputs.get("logistics") or {}).get("data") or {}
        risk = (outputs.get("risk") or {}).get("data") or {}
        quality = (outputs.get("quality") or {}).get("data") or {}
        negotiation = (outputs.get("negotiation") or {}).get("data") or {}

        listing = supply.get("listing") or None
        best_match = matching_data.get("best_match") or None
        recommendation = market.get("recommendation")
        if recommendation is None and (state.get("crop_id") or state.get("crop_name")):
            recommendation = tb.call(
                "offer_range",
                {"crop_id": state.get("crop_id"), "crop_name": state.get("crop_name"),
                 "state": (state.get("context") or {}).get("state"),
                 "grade": (state.get("context") or {}).get("quality_grade"),
                 "quantity_kg": (state.get("context") or {}).get("quantity_kg"),
                 "unit": listing["unit"] if listing else "kg"},
            )["recommendation"]

        disclosures: list[str] = []
        for key in ("supply", "demand", "market", "matching", "logistics", "quality", "risk", "negotiation"):
            disclosures.extend((outputs.get(key) or {}).get("disclosures") or [])
        provenance: list[dict[str, Any]] = []
        for key in ("market", "matching", "logistics", "risk"):
            provenance.extend((outputs.get(key) or {}).get("provenance") or [])

        proposed_order = None
        if listing and best_match:
            factor, factor_source = unit_service.kg_per_unit(
                db, listing["unit"] or "kg", listing.get("crop_id"), listing.get("crop_name"))
            weight_kg = min(
                float(listing.get("available_kg") or 0)
                or float(listing.get("quantity_kg") or 0),
                float((best_match.get("demand") or {}).get("unmet_kg") or 0) or float(listing.get("quantity_kg") or 0),
            )
            quantity_units = round(weight_kg / factor, 3) if factor else weight_kg
            unit_price = None
            price_basis = None
            if recommendation and recommendation.get("recommended_price_per_unit") is not None:
                unit_price = float(recommendation["recommended_price_per_unit"])
                price_basis = "market recommendation from observed prices"
            elif listing.get("unit_price") is not None:
                unit_price = float(listing["unit_price"])
                price_basis = "listing asking price (no market recommendation available)"
                disclosures.append("No market-derived price: the proposal uses the listing asking price.")
            if unit_price and quantity_units > 0:
                subtotal = round(quantity_units * unit_price, 2)
                logistics_cost = float(logistics.get("estimated_cost") or 0.0)
                platform_fee = round(subtotal * PLATFORM_FEE_RATE, 2)
                total = round(subtotal + logistics_cost + platform_fee, 2)
                proposed_order = {
                    "kind": "order_creation",
                    "listing_id": listing.get("id"),
                    "listing_reference": listing.get("reference"),
                    "demand_id": best_match.get("demand_id"),
                    "demand_reference": best_match.get("demand_reference"),
                    "buyer_id": best_match.get("buyer_id"),
                    "farmer_id": listing.get("farmer_id"),
                    "crop_name": listing.get("crop_name"),
                    "quantity": quantity_units,
                    "unit": listing.get("unit"),
                    "quantity_kg": round(quantity_units * factor, 3) if factor else quantity_units,
                    "unit_price": round(unit_price, 2),
                    "price_basis": price_basis,
                    "subtotal": subtotal,
                    "logistics_cost": round(logistics_cost, 2),
                    "platform_fee": platform_fee,
                    "total": total,
                    "currency": listing.get("currency") or CURRENCY,
                    "match_score": best_match.get("score"),
                    "distributor_note": "proposed by the AI orchestration; requires human approval",
                }
        elif not best_match:
            disclosures.append("No feasible match: no order can be proposed.")

        requires_approval = bool(
            proposed_order and intent in APPROVAL_INTENTS and float(proposed_order["total"]) > 0
        )
        confidence_parts = []
        if market:
            confidence_parts.append(float((market.get("stats") or {}).get("mean_confidence") or 0.0))
        if best_match:
            confidence_parts.append(float(best_match.get("score") or 0) / 100.0)
        if logistics:
            confidence_parts.append(0.6)
        if risk:
            confidence_parts.append(RISK_LEVEL_WEIGHT.get(risk.get("highest_level", "low"), 0.8))
        if quality:
            confidence_parts.append(float(quality.get("confidence") or 0.0))
        confidence = round(sum(confidence_parts) / len(confidence_parts), 3) if confidence_parts else 0.3

        if proposed_order:
            action = (
                f"Propose an order of {proposed_order['quantity']} {proposed_order['unit']} "
                f"({proposed_order['quantity_kg']} kg) of {proposed_order['crop_name']} to "
                f"{proposed_order['demand_reference']} at {CURRENCY} {proposed_order['unit_price']} per "
                f"{proposed_order['unit']} (total {CURRENCY} {proposed_order['total']})."
            )
        elif recommendation and recommendation.get("recommended_price_per_unit") is not None:
            action = (
                f"Report a verified price range of {recommendation['range']['low']} - "
                f"{recommendation['range']['high']} {CURRENCY} per {recommendation['unit']}."
            )
        else:
            action = "Provide the data that is missing; no price or order can be recommended yet."

        next_steps = []
        if requires_approval:
            next_steps.append("A human decision is required before the order is created.")
        if logistics and not logistics.get("confirmed_availability"):
            next_steps.append("Confirm a transporter (no vehicle availability is recorded).")
        if quality.get("recommend_inspection"):
            next_steps.append("Request a certified quality inspection.")
        if (market.get("verification") != "verified_observation"):
            next_steps.append("Record a verified market observation to strengthen the price evidence.")
        if not next_steps:
            next_steps.append("Proceed with the next marketplace step.")

        summary_text = " ".join(filter(None, [
            (outputs.get("supply") or {}).get("summary"),
            (outputs.get("matching") or {}).get("summary"),
            action,
        ]))
        data = {
            "action": action,
            "summary": summary_text,
            "proposed_order": proposed_order,
            "requires_approval": requires_approval,
            "alternatives": [
                {
                    "demand_id": match.get("demand_id"),
                    "demand_reference": match.get("demand_reference"),
                    "buyer_id": match.get("buyer_id"),
                    "score": match.get("score"),
                    "feasible": match.get("feasible"),
                }
                for match in (matching_data.get("matches") or [])[1:5]
            ],
            "price_recommendation": recommendation,
            "negotiation": negotiation or None,
            "confidence": confidence,
            "provenance": json_safe(provenance),
            "disclosures": list(dict.fromkeys(disclosures)),
            "next_steps": next_steps,
            "intent": intent,
        }
        return AgentOutcome(
            output=_envelope(self.name, status="ok", summary=action, data=data,
                             provenance=provenance, confidence=confidence,
                             disclosures=list(dict.fromkeys(disclosures))),
            tool_calls=tb.calls,
            updates={
                "requires_approval": requires_approval,
                "proposed_order": proposed_order,
                "recommendation_brief": data,
            },
        )


# --------------------------------------------------------------------------- #
# registry
# --------------------------------------------------------------------------- #
AGENT_CLASSES = [
    SupplyAgent,
    DemandAgent,
    MarketAgent,
    MatchingAgent,
    LogisticsAgent,
    QualityAgent,
    NegotiationAgent,
    RiskAgent,
    RecommendationAgent,
]

AGENTS: dict[str, BaseAgent] = {cls.name: cls() for cls in AGENT_CLASSES}


def agent_catalog() -> list[dict[str, Any]]:
    tools = {entry["name"]: entry["description"] for entry in tool_catalog()}
    catalog = []
    for agent in AGENTS.values():
        entry = agent.describe()
        entry["tool_details"] = [{"name": name, "description": tools.get(name, "")} for name in agent.tool_names]
        catalog.append(entry)
    return catalog
