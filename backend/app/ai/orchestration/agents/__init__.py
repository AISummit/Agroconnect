"""Agent package: one real LangGraph node per specialist."""
from __future__ import annotations

from app.ai.orchestration.agents.base import AgentContext, BaseAgent
from app.ai.orchestration.agents.demand import DemandAgent
from app.ai.orchestration.agents.logistics import LogisticsAgent
from app.ai.orchestration.agents.market import MarketIntelligenceAgent
from app.ai.orchestration.agents.matching import MatchingAgent
from app.ai.orchestration.agents.negotiation import NegotiationAgent
from app.ai.orchestration.agents.quality import QualityAgent
from app.ai.orchestration.agents.risk import RiskAgent
from app.ai.orchestration.agents.supply import SupplyAgent

_AGENT_CLASSES = (
    SupplyAgent,
    DemandAgent,
    MarketIntelligenceAgent,
    MatchingAgent,
    LogisticsAgent,
    QualityAgent,
    NegotiationAgent,
    RiskAgent,
)

AGENT_INSTANCES: dict[str, BaseAgent] = {cls.name: cls() for cls in _AGENT_CLASSES}


def get_agent(name: str) -> BaseAgent:
    try:
        return AGENT_INSTANCES[name]
    except KeyError as exc:  # pragma: no cover - defensive
        raise KeyError(f"Unknown agent '{name}'") from exc


__all__ = [
    "AGENT_INSTANCES",
    "AgentContext",
    "BaseAgent",
    "get_agent",
]
