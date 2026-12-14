"""Shared agent contract.

An agent is a real LangGraph node *and* a real unit of work: it issues SQL /
service queries through :mod:`app.ai.tools`, returns a JSON-safe fact packet,
and asks the configured provider for the narrative sentence that restates those
facts. Nothing here is a canned script - change the database and the numbers in
the output change with it.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.ai.orchestration.observability import ExecutionTracker
from app.ai.orchestration.providers import LLMProvider
from app.ai.orchestration.state import AGENT_RESPONSIBILITIES, AGENT_TOOLS, json_safe
from app.models import AiTask, ProduceListing, User


@dataclass
class AgentContext:
    """Everything a node needs; assembled by the graph node wrapper."""

    db: Session
    task: AiTask
    state: dict[str, Any]
    user: User
    provider: LLMProvider
    tracker: ExecutionTracker

    # -- convenience access to upstream structured context ---------------- #
    @property
    def entities(self) -> dict[str, Any]:
        return dict((self.state.get("intent") or {}).get("entities") or {})

    @property
    def results(self) -> dict[str, Any]:
        return dict(self.state.get("agent_results") or {})

    def facts_of(self, agent: str) -> dict[str, Any]:
        result = self.results.get(agent) or {}
        if result.get("status") != "ok":
            return {}
        return dict(result.get("facts") or {})

    def supply_facts(self) -> dict[str, Any]:
        return self.facts_of("supply")

    def demand_rows(self) -> list[dict[str, Any]]:
        return list(self.facts_of("demand").get("demands") or [])

    def market_facts(self) -> dict[str, Any]:
        return self.facts_of("market_intelligence")

    def listing_facts(self) -> dict[str, Any]:
        listings = self.supply_facts().get("listings") or []
        return dict(listings[0]) if listings else {}

    def listing(self) -> ProduceListing | None:
        listing_id = self.listing_facts().get("listing_id")
        return self.db.get(ProduceListing, listing_id) if listing_id else None

    def crop_name(self) -> str | None:
        return (
            self.listing_facts().get("crop_name")
            or self.entities.get("crop_name")
            or self.facts_of("demand").get("crop_name")
            or self.market_facts().get("crop_name")
        )

    def crop_id(self) -> str | None:
        return self.listing_facts().get("crop_id") or self.facts_of("demand").get("crop_id")

    def state_filter(self) -> str | None:
        return self.entities.get("state") or self.listing_facts().get("state")


class BaseAgent:
    """Subclasses implement ``run`` and (optionally) ``reason_facts``."""

    name: str = "base"

    @property
    def responsibility(self) -> str:
        return AGENT_RESPONSIBILITIES.get(self.name, "")

    @property
    def tools(self) -> tuple[str, ...]:
        return AGENT_TOOLS.get(self.name, ())

    def run(self, ctx: AgentContext) -> dict[str, Any]:  # pragma: no cover - abstract
        raise NotImplementedError

    def reason_facts(self, facts: dict[str, Any]) -> dict[str, Any]:
        """Narrow the fact packet handed to the provider narrative step."""
        return {k: v for k, v in facts.items() if not isinstance(v, (list, dict)) or k in {"stats"}}

    def execute(self, ctx: AgentContext) -> dict[str, Any]:
        started = time.perf_counter()
        facts = self.run(ctx)
        reason = ctx.provider.reason(self.name, self.reason_facts(facts))
        duration = round((time.perf_counter() - started) * 1000, 2)
        return {
            "agent": self.name,
            "status": "ok",
            "facts": json_safe(facts),
            "reason_facts": json_safe(self.reason_facts(facts)),
            "summary": str(reason.get("summary", "")),
            "confidence": float(reason.get("confidence", 0.6) or 0.6),
            "basis": reason.get("basis"),
            "provider": json_safe(reason.get("provider") or ctx.provider.meta().as_dict()),
            "tool_names": list(self.tools),
            "duration_ms": duration,
        }
