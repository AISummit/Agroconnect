"""Public exports of the AGROCONNECT AI orchestration package."""
from __future__ import annotations

from app.ai.team import AGENTS, AgentOutcome, BaseAgent, agent_catalog
from app.ai.pipeline import Runtime, build_graph, graph_topology, plan_for_intent
from app.ai.llm import (
    AnthropicProvider,
    HeuristicProvider,
    LLMError,
    LLMResult,
    OpenAICompatibleProvider,
    OpenAIProvider,
    classify_intent,
    get_llm,
    provider_status,
)
from app.ai.service import (
    add_instruction,
    approval_payload,
    cancel_task,
    decide_approval,
    execution_payload,
    get_approval,
    get_task,
    health,
    pause_task,
    record_feedback,
    resume_task,
    retry_task,
    run_orchestrated_task,
    task_payload,
)
from app.ai._state import AgentState  # noqa: F401  (authoritative state definition)

__all__ = [
    "AGENTS",
    "AgentOutcome",
    "AgentOutcome",
    "AgentState",
    "BaseAgent",
    "Runtime",
    "add_instruction",
    "agent_catalog",
    "approval_payload",
    "build_graph",
    "cancel_task",
    "classify_intent",
    "decide_approval",
    "execution_payload",
    "get_approval",
    "get_llm",
    "get_task",
    "graph_topology",
    "health",
    "pause_task",
    "plan_for_intent",
    "provider_status",
    "record_feedback",
    "resume_task",
    "retry_task",
    "run_orchestrated_task",
    "task_payload",
    "AnthropicProvider",
    "HeuristicProvider",
    "LLMError",
    "LLMResult",
    "OpenAICompatibleProvider",
    "OpenAIProvider",
]
