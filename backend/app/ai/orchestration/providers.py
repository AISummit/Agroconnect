"""LLM provider abstraction with a deterministic, fully labelled fallback.

Three modes exist and every agent output states which one produced it:

``heuristic``  (default, and the only mode available in the offline test/demo
               environment) - deterministic extraction and reasoning over the
               database rows the agents already fetched. No network call, no
               invented facts, ``cost_usd = 0`` with an explicit ``cost_basis``.
``live``       - an OpenAI-compatible chat completion is asked for strict JSON
               (intent / plan / per-agent narrative). Requires
               ``settings.llm_api_key``.
``fallback_after_error`` - the live provider was configured but the call failed;
               the heuristic answer is used and the failure is recorded in the
               provider metadata instead of being silently swallowed.

The heuristic provider is deliberately *not* a canned script: it parses the
farmer's message (crop, quantity, unit, deadline, verbs) and reasons over
``facts`` dictionaries that come from real SQL queries performed by the agents
(e.g. ``{"verified_observations": 3, "median_price_per_kg": 870.0}``). Every
sentence it emits interpolates those numbers, so a change in the database
changes the output.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from app.ai.orchestration.state import AGENT_MARKET
from app.core.config import settings


class ProviderError(RuntimeError):
    """Raised when a provider cannot produce an answer (retried by the caller)."""


# --------------------------------------------------------------------------- #
# Text extraction helpers (shared by the heuristic provider and agents)
# --------------------------------------------------------------------------- #
_UNIT_ALIASES = {
    "crate": "crate",
    "crates": "crate",
    "bag": "bag_100",
    "bags": "bag_100",
    "basket": "basket",
    "baskets": "basket",
    "kg": "kg",
    "kgs": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
    "tonne": "tonne",
    "tonnes": "tonne",
    "ton": "tonne",
    "tons": "tonne",
    "tuber": "tuber",
    "tubers": "tuber",
    "bunch": "bunch",
    "bunches": "bunch",
}

_QUANTITY_RE = re.compile(
    r"(?P<qty>\d+(?:[.,]\d+)?)\s*(?P<unit>crates?|bags?|baskets?|kgs?|kilograms?|tonnes?|tons?|tubers?|bunches?)\b",
    re.IGNORECASE,
)
_DEADLINE_HOURS_RE = re.compile(
    r"(?:within|in|inside|before)\s+(?P<n>\d+)\s*(?P<scope>hour|hr|day)s?\b", re.IGNORECASE
)
_DEADLINE_DAYS_RE = re.compile(r"(?P<n>\d+)\s*(?:day|days)\b", re.IGNORECASE)

_SUPPLY_VERBS = ("available", "selling", "sell", "i have", "harvest", "supply", "offer", "ready")
_DEMAND_VERBS = ("need", "needs", "looking for", "want to buy", "require", "demand", "buying")
_MARKET_VERBS = ("price", "market", "trend", "worth", "rate")


@dataclass(frozen=True)
class ProviderMeta:
    name: str
    mode: str
    model: str
    live: bool
    note: str
    cost_basis: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "mode": self.mode,
            "model": self.model,
            "live": self.live,
            "note": self.note,
            "cost_basis": self.cost_basis,
        }


class LLMProvider:
    """Contract every provider implements."""

    name = "base"
    mode = "deterministic_fallback"

    def meta(self) -> ProviderMeta:  # pragma: no cover - overridden
        raise NotImplementedError

    def classify_intent(
        self,
        message: str,
        *,
        known_crops: list[str] | None = None,
        known_states: list[str] | None = None,
        context: dict | None = None,
    ) -> dict[str, Any]:  # pragma: no cover - overridden
        raise NotImplementedError

    def plan(
        self,
        intent: dict[str, Any],
        *,
        facts: dict[str, Any],
        available_agents: list[str],
    ) -> dict[str, Any]:  # pragma: no cover - overridden
        raise NotImplementedError

    def reason(self, agent: str, facts: dict[str, Any]) -> dict[str, Any]:  # pragma: no cover
        raise NotImplementedError

    # -- shared helpers --------------------------------------------------- #
    @staticmethod
    def estimate_tokens(text: str) -> int:
        """Cheap, deterministic token estimate (~4 chars/token)."""
        if not text:
            return 0
        return max(1, int(len(text) / 4))


# --------------------------------------------------------------------------- #
# Deterministic provider
# --------------------------------------------------------------------------- #
class HeuristicProvider(LLMProvider):
    """Deterministic extraction + rule reasoning. Never invents a data point."""

    name = "heuristic"
    mode = "deterministic_fallback"

    def meta(self) -> ProviderMeta:
        return ProviderMeta(
            name=self.name,
            mode=self.mode,
            model="rules-v1",
            live=False,
            note=(
                "Deterministic provider: intent/plan/narrative are computed from the message and "
                "from SQL rows the agents fetched. No external LLM call was made."
            ),
            cost_basis="no LLM call; cost reported as 0.0 with this basis",
        )

    # -- intent ----------------------------------------------------------- #
    def classify_intent(
        self,
        message: str,
        *,
        known_crops: list[str] | None = None,
        known_states: list[str] | None = None,
        context: dict | None = None,
    ) -> dict[str, Any]:
        text = (message or "").strip()
        lowered = text.lower()
        signals: list[str] = []

        entities: dict[str, Any] = {}
        quantity_match = _QUANTITY_RE.search(lowered)
        if quantity_match:
            raw_qty = quantity_match.group("qty").replace(",", ".")
            entities["quantity"] = float(raw_qty)
            entities["unit"] = _UNIT_ALIASES.get(quantity_match.group("unit").lower(), "kg")
            signals.append("quantity")

        deadline_match = _DEADLINE_HOURS_RE.search(lowered)
        if deadline_match:
            n = int(deadline_match.group("n"))
            scope = deadline_match.group("scope").lower()
            entities["deadline_hours"] = n * 24 if scope.startswith("day") else n
            signals.append("deadline")
        else:
            days_match = _DEADLINE_DAYS_RE.search(lowered)
            if days_match:
                entities["deadline_hours"] = int(days_match.group("n")) * 24
                signals.append("deadline")

        crop_hit = None
        for crop in known_crops or []:
            if crop and crop.lower() in lowered:
                crop_hit = crop.lower()
                break
        if crop_hit:
            entities["crop_name"] = crop_hit
            signals.append("crop")

        state_hit = None
        for state in known_states or []:
            if state and state.lower() in lowered:
                state_hit = state
                break
        if state_hit:
            entities["state"] = state_hit
            signals.append("state")

        offers = [verb for verb in _SUPPLY_VERBS if verb in lowered]
        wants = [verb for verb in _DEMAND_VERBS if verb in lowered]
        prices = [verb for verb in _MARKET_VERBS if verb in lowered]

        if offers and not wants:
            intent_name = "supply_offer"
            signals.extend(offers[:2])
        elif wants and not offers:
            intent_name = "demand_request"
            signals.extend(wants[:2])
        elif offers and wants:
            intent_name = "supply_offer" if "available" in lowered else "demand_request"
            signals.append("mixed_verbs")
        elif prices:
            intent_name = "market_query"
            signals.extend(prices[:2])
        else:
            intent_name = "general"
            signals.append("no_specific_verb")

        confidence = min(0.45 + 0.12 * len(set(signals)), 0.95)
        missing: list[str] = [key for key in ("crop_name", "quantity") if key not in entities]
        return {
            "name": intent_name,
            "confidence": round(confidence, 2),
            "entities": entities,
            "signals": sorted(set(signals)),
            "missing_entities": missing,
            "basis": "deterministic keyword + entity extraction over the inbound message",
            "provider": self.meta().as_dict(),
        }

    # -- plan ------------------------------------------------------------- #
    def plan(
        self,
        intent: dict[str, Any],
        *,
        facts: dict[str, Any],
        available_agents: list[str],
    ) -> dict[str, Any]:
        name = intent.get("name", "general")
        entities = intent.get("entities", {})
        agents: list[str] = []
        rationale: list[str] = []

        def add(agent: str, why: str) -> None:
            if agent in available_agents and agent not in agents:
                agents.append(agent)
                rationale.append(f"{agent}: {why}")

        if name in {"supply_offer", "demand_request", "general"}:
            add("supply", f"{facts.get('farmer_listing_count', 0)} own listing(s) with unreserved stock")
            add("demand", f"{facts.get('open_demand_count', 0)} open demand row(s) for the crop")
            add(AGENT_MARKET, f"{facts.get('verified_observation_count', 0)} verified price observation(s)")
            add("matching", "pair supply with demand using the shared scoring service")
        if name == "market_query":
            add(AGENT_MARKET, f"{facts.get('verified_observation_count', 0)} verified observation(s)")
        if name in {"supply_offer", "demand_request"}:
            add("quality", "listing metadata grade/loss profile")
            add("negotiation", "fair offer range from verified observations")
        if facts.get("confirmed_availability_count"):
            add("logistics", f"{facts['confirmed_availability_count']} confirmed availability window(s)")
        elif facts.get("distinct_corridor"):
            add("logistics", "transport cost estimate for the corridor")
        add("risk", "review flags across every other agent output")

        if not agents:  # defensive: never return an empty plan
            add(AGENT_MARKET, "fallback agent for an unclassified intent")

        requires_approval = bool(
            name == "supply_offer"
            and entities.get("quantity")
            and facts.get("open_demand_count")
        )
        scenario = {
            "supply_offer": "farmer_supply_coordination",
            "demand_request": "buyer_demand_coordination",
            "market_query": "market_intelligence_query",
        }.get(name, "general_assistance")

        return {
            "scenario": scenario,
            "agents": agents,
            "remaining": list(agents),
            "requires_approval": requires_approval,
            "rationale": rationale,
            "approval_reason": (
                "allocating unreserved stock to buyers creates binding orders, so a human must approve"
                if requires_approval
                else "read-only analysis; no transaction to approve"
            ),
            "provider": self.meta().as_dict(),
        }

    # -- narrative -------------------------------------------------------- #
    def reason(self, agent: str, facts: dict[str, Any]) -> dict[str, Any]:
        """Compose one sentence that only restates numbers from ``facts``."""
        renderer = getattr(self, f"_reason_{agent}", None)
        if renderer is None:
            text = f"{agent} completed with {len(facts)} fact field(s)."
        else:
            text = renderer(facts)
        return {
            "summary": text,
            "confidence": float(facts.get("confidence", 0.6) or 0.6),
            "basis": f"deterministic narrative over {len(facts)} fact field(s)",
            "provider": self.meta().as_dict(),
        }

    # deterministic, fact-interpolating narratives ----------------------- #
    @staticmethod
    def _reason_supply(facts: dict[str, Any]) -> str:
        return (
            f"{facts.get('listing_count', 0)} listing(s) hold "
            f"{facts.get('available_units', 0)} unreserved {facts.get('unit', 'unit')}(s) "
            f"({facts.get('available_kg', 0)} kg); the demo listing expires in "
            f"{facts.get('hours_to_expiry', 'n/a')} hour(s)."
        )

    @staticmethod
    def _reason_demand(facts: dict[str, Any]) -> str:
        return (
            f"{facts.get('demand_count', 0)} open demand row(s) want "
            f"{facts.get('demanded_units', 0)} {facts.get('unit', 'unit')}(s) of "
            f"{facts.get('crop_name', 'the crop')} at up to "
            f"{facts.get('max_unit_price', 'n/a')} NGN per unit."
        )

    @staticmethod
    def _reason_market_intelligence(facts: dict[str, Any]) -> str:
        if not facts.get("available"):
            return "No verified price observation exists for this crop/state; no price is asserted."
        return (
            f"{facts.get('sample_size', 0)} verified observation(s) from "
            f"{facts.get('market_count', 0)} market(s); median "
            f"{facts.get('median_price_per_kg', 'n/a')} NGN/kg with confidence "
            f"{facts.get('mean_confidence', 'n/a')} and latest observation "
            f"{facts.get('latest_observed_at', 'unknown')}."
        )

    @staticmethod
    def _reason_matching(facts: dict[str, Any]) -> str:
        return (
            f"{facts.get('match_count', 0)} feasible pairing(s) scored; best score "
            f"{facts.get('best_score', 'n/a')} for {facts.get('best_buyer', 'no buyer')}."
        )

    @staticmethod
    def _reason_logistics(facts: dict[str, Any]) -> str:
        if not facts.get("estimate_available"):
            return "Transport could not be estimated (coordinates unresolved); no cost is asserted."
        return (
            f"{facts.get('distance_km', 'n/a')} km road estimate for "
            f"{facts.get('weight_tonnes', 'n/a')} tonne(s); total "
            f"{facts.get('total_cost_ngn', 'n/a')} NGN; availability confirmed: "
            f"{'yes' if facts.get('availability_confirmed') else 'no (no confirmed VehicleAvailability window)'}."
        )

    @staticmethod
    def _reason_quality(facts: dict[str, Any]) -> str:
        return (
            f"Metadata heuristic suggests grade {facts.get('grade_suggestion', 'n/a')} "
            f"({facts.get('method', 'heuristic')}); estimated shelf life "
            f"{facts.get('shelf_life_estimate_days', 'n/a')} day(s). No vision provider was used."
        )

    @staticmethod
    def _reason_negotiation(facts: dict[str, Any]) -> str:
        if not facts.get("range_available"):
            return "No verified observation backs a fair range; only the listing asking price is quoted."
        return (
            f"Fair range {facts.get('fair_low', 'n/a')}-{facts.get('fair_high', 'n/a')} NGN per "
            f"{facts.get('unit', 'unit')} from {facts.get('observation_count', 0)} verified "
            f"observation(s); proposed {facts.get('proposed_unit_price', 'n/a')} NGN."
        )

    @staticmethod
    def _reason_risk(facts: dict[str, Any]) -> str:
        return (
            f"{facts.get('flag_count', 0)} flag(s) raised "
            f"({', '.join(facts.get('flag_codes', [])) or 'none'}); highest level "
            f"{facts.get('highest_level', 'none')}. Flags are review prompts, not findings of fault."
        )


# --------------------------------------------------------------------------- #
# Optional live provider (OpenAI-compatible JSON completion)
# --------------------------------------------------------------------------- #
class ChatProvider(LLMProvider):
    """Strict-JSON chat completion provider; falls back to the heuristic rules."""

    name = "openai_compatible"
    mode = "live"

    def __init__(self, *, api_key: str, model: str, base_url: str | None = None,
                 timeout: float = 30.0, temperature: float = 0.2,
                 max_tokens: int = 1200) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = (base_url or "https://api.openai.com/v1").rstrip("/")
        self.timeout = timeout
        self.temperature = temperature
        self.max_tokens = max_tokens
        self._fallback = HeuristicProvider()
        self.last_error: str | None = None
        self.mode = "live"

    def meta(self) -> ProviderMeta:
        mode = "live" if self.last_error is None else "fallback_after_error"
        note = (
            f"Live JSON completion via {self.base_url} ({self.model})."
            if self.last_error is None
            else f"Live provider failed ({self.last_error}); deterministic fallback used."
        )
        return ProviderMeta(
            name=self.name,
            mode=mode,
            model=self.model,
            live=self.last_error is None,
            note=note,
            cost_basis="token-priced estimate (tokens_in/out reported per execution)",
        )

    def _chat(self, system: str, user: str) -> dict[str, Any]:
        payload = {
            "model": self.model,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            raise ProviderError(self.last_error) from exc
        content = body.get("choices", [{}])[0].get("message", {}).get("content", "{}")
        try:
            parsed = json.loads(content)
        except ValueError as exc:
            self.last_error = "non-JSON completion"
            raise ProviderError(self.last_error) from exc
        parsed["_duration_ms"] = round((time.perf_counter() - started) * 1000, 2)
        parsed["_usage"] = body.get("usage", {})
        return parsed

    def classify_intent(self, message, *, known_crops=None, known_states=None, context=None):
        system = (
            "You extract structured intent for a Nigerian agricultural marketplace. "
            "Reply with JSON only: {name, confidence, entities:{crop_name, quantity, unit, "
            "deadline_hours, state}, signals:[...], basis}. Allowed names: supply_offer, "
            "demand_request, market_query, general. Never invent a price."
        )
        user = json.dumps({"message": message, "crops": known_crops or [], "states": known_states or []})
        try:
            data = self._chat(system, user)
            data["provider"] = self.meta().as_dict()
            return data
        except ProviderError:
            fallback = self._fallback.classify_intent(
                message, known_crops=known_crops, known_states=known_states, context=context
            )
            fallback["provider"] = self.meta().as_dict()
            return fallback

    def plan(self, intent, *, facts, available_agents):
        system = (
            "You plan which marketplace agents must run. Reply with JSON only: "
            "{scenario, agents:[...], requires_approval, rationale:[...]}. "
            f"Allowed agents: {available_agents}. Only a farmer supply offer that allocates "
            "stock to buyers requires approval."
        )
        try:
            data = self._chat(system, json.dumps({"intent": intent, "facts": facts}))
            data.setdefault("remaining", list(data.get("agents", [])))
            data["provider"] = self.meta().as_dict()
            return data
        except ProviderError:
            fallback = self._fallback.plan(intent, facts=facts, available_agents=available_agents)
            fallback["provider"] = self.meta().as_dict()
            return fallback

    def reason(self, agent, facts):
        system = (
            "You summarise one agent's facts for a farmer. Reply with JSON only: "
            "{summary, confidence}. Use only the numbers in facts; never invent a price."
        )
        try:
            data = self._chat(system, json.dumps({"agent": agent, "facts": facts}))
            data.setdefault("basis", "live LLM narrative")
            data["provider"] = self.meta().as_dict()
            return data
        except ProviderError:
            fallback = self._fallback.reason(agent, facts)
            fallback["provider"] = self.meta().as_dict()
            return fallback


# --------------------------------------------------------------------------- #
# Factory
# --------------------------------------------------------------------------- #
def get_provider() -> LLMProvider:
    """Return the configured provider, defaulting to the deterministic rules."""
    configured = settings.llm_provider
    if configured != "heuristic" and settings.llm_api_key:
        return ChatProvider(
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            base_url=settings.llm_base_url,
            timeout=settings.llm_timeout_seconds,
            temperature=settings.llm_temperature,
            max_tokens=settings.llm_max_tokens,
        )
    return HeuristicProvider()


def provider_health() -> dict[str, Any]:
    """Payload for ``GET /ai/health`` - states exactly which mode is active."""
    provider = get_provider()
    meta = provider.meta().as_dict()
    configured = settings.llm_provider
    if configured != "heuristic" and not settings.llm_api_key:
        meta["note"] = (
            f"LLM_PROVIDER={configured} but no LLM_API_KEY is configured; "
            "the deterministic provider is serving this deployment."
        )
        meta["mode"] = "deterministic_fallback"
        meta["live"] = False
    return {
        "provider": meta,
        "configured_provider": configured,
        "vision_provider": settings.vision_provider,
        "fallback": "heuristic",
        "deterministic": meta["mode"] == "deterministic_fallback",
    }
