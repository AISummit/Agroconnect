"""Pydantic contracts for AI orchestration."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class AiTaskCreate(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    intent: str | None = Field(default=None, max_length=60,
                               description="Optional intent override; otherwise the planner classifies")
    channel: str = Field(default="web", pattern="^(web|whatsapp|voice|sms|api)$")
    context: dict[str, Any] = Field(default_factory=dict,
                                    description="listing_id, demand_id, crop_id, state, quantity_kg, image_url ...")
    is_demo: bool = False


class ToolInvocationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str | None = None
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)
    status: str = "success"
    duration_ms: int | None = None
    error: str | None = None


class AgentExecutionOut(BaseModel):
    id: str
    task_id: str
    agent_name: str
    step_index: int
    status: str
    input: dict[str, Any] = Field(default_factory=dict)
    output: dict[str, Any] = Field(default_factory=dict)
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    tool_call_count: int = 0
    duration_ms: int | None = None
    retries: int = 0
    error: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0
    started_at: str | None = None
    finished_at: str | None = None


class HumanApprovalOut(BaseModel):
    id: str
    task_pk: str
    task_id: str
    kind: str
    title: str
    summary: str | None = None
    proposed_action: dict[str, Any] = Field(default_factory=dict)
    alternatives: list[dict[str, Any]] = Field(default_factory=list)
    status: str
    required_roles: list[str] = Field(default_factory=list)
    requested_by: str = "agent"
    decided_by: str | None = None
    decided_at: str | None = None
    decision_note: str | None = None
    modifications: dict[str, Any] = Field(default_factory=dict)
    expires_at: str | None = None
    created_at: str | None = None


class AiTaskOut(BaseModel):
    id: str
    task_id: str
    user_id: str | None = None
    conversation_id: str | None = None
    intent: str
    channel: str
    status: str
    request: dict[str, Any] = Field(default_factory=dict)
    plan: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    approval_required: bool = False
    approval_id: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0
    duration_ms: int | None = None
    checkpoint: dict[str, Any] = Field(default_factory=dict)
    parent_task_id: str | None = None
    is_demo: bool = False
    started_at: str | None = None
    finished_at: str | None = None
    created_at: str | None = None
    execution_count: int = 0
    pending_approvals: int = 0


class AiTaskDetail(AiTaskOut):
    executions: list[AgentExecutionOut] = Field(default_factory=list)
    approvals: list[HumanApprovalOut] = Field(default_factory=list)


class ApprovalDecisionRequest(BaseModel):
    decision: Literal["approve", "reject", "modify", "escalate", "pause"]
    note: str | None = Field(default=None, max_length=2000)
    modifications: dict[str, Any] = Field(default_factory=dict)


class ApprovalDecisionResult(BaseModel):
    approval: HumanApprovalOut
    task: AiTaskOut
    order: dict[str, Any] | None = None
    order_service: str = "none"
    applied_modifications: dict[str, Any] = Field(default_factory=dict)
    decision: str
    idempotent: bool = False
    note: str | None = None


class TaskActionRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)


class InstructionRequest(BaseModel):
    instruction: str = Field(min_length=1, max_length=2000)


class FeedbackRequest(BaseModel):
    rating: int | None = Field(default=None, ge=1, le=5)
    comment: str | None = Field(default=None, max_length=2000)
    reported_incorrect: bool = False
    execution_id: str | None = Field(default=None, max_length=36)


class TraceStepOut(BaseModel):
    step_index: int
    agent_name: str
    status: str
    duration_ms: int | None = None
    retries: int = 0
    error: str | None = None
    summary: str | None = None
    confidence: float | None = None
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    started_at: str | None = None
    finished_at: str | None = None


class AiTaskTraceOut(BaseModel):
    task_id: str
    intent: str
    status: str
    plan: dict[str, Any] = Field(default_factory=dict)
    steps: list[TraceStepOut] = Field(default_factory=list)
    approvals: list[HumanApprovalOut] = Field(default_factory=list)
    errors: list[dict[str, Any]] = Field(default_factory=list)
    checkpoint: dict[str, Any] = Field(default_factory=dict)
    tokens: dict[str, Any] = Field(default_factory=dict)


class AgentLastRunOut(BaseModel):
    status: str | None = None
    task_id: str | None = None
    duration_ms: int | None = None
    error: str | None = None
    started_at: str | None = None


class AgentToolOut(BaseModel):
    name: str
    description: str = ""


class AgentRegistryEntryOut(BaseModel):
    name: str
    responsibility: str
    tools: list[str] = Field(default_factory=list)
    tool_details: list[AgentToolOut] = Field(default_factory=list)
    last_run: AgentLastRunOut = Field(default_factory=AgentLastRunOut)


class CommandCentreOut(BaseModel):
    generated_at: str
    scope: str
    tasks: dict[str, int] = Field(default_factory=dict)
    running_tasks: list[dict[str, Any]] = Field(default_factory=list)
    agents: list[dict[str, Any]] = Field(default_factory=list)
    tokens: dict[str, Any] = Field(default_factory=dict)
    recent_tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    failures: list[dict[str, Any]] = Field(default_factory=list)
    approvals: dict[str, int] = Field(default_factory=dict)


class AiHealthOut(BaseModel):
    status: str
    orchestrator: str
    graph: dict[str, Any] = Field(default_factory=dict)
    provider: dict[str, Any] = Field(default_factory=dict)
    retry_policy: dict[str, Any] = Field(default_factory=dict)
    checkpoint_backend: str
    counts: dict[str, int] = Field(default_factory=dict)
    orders_bridge: dict[str, Any] = Field(default_factory=dict)
