"""Observability for the orchestration run.

Every graph node and every tool call produces a durable row:

* ``AgentExecution`` - one per node execution (orchestration nodes included),
  with duration, retries, error, token and cost estimates.
* ``ToolInvocation`` - one per tool call, with arguments, result summary,
  duration and status (including failed attempts).
* ``HumanApproval`` - written by the approval nodes (see ``graph.py``).

Live progress is pushed to ``TOPIC_AGENTS`` through
``app.services.realtime.manager`` so the command centre / WebSocket clients see
``agent.started`` -> ``agent.finished`` / ``agent.failed`` events as they happen.
"""
from __future__ import annotations

import time
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.ai.orchestration.state import iso_now, json_safe
from app.models import AgentExecution, AiTask, ToolInvocation, utcnow
from app.services.realtime import TOPIC_AGENTS, manager

#: Indicative USD per 1M tokens used only when a live LLM provider is active.
_LIVE_INPUT_USD_PER_MTOKEN = 0.15
_LIVE_OUTPUT_USD_PER_MTOKEN = 0.60


def publish_agent_event(event_type: str, **payload: Any) -> None:
    """Best-effort fan-out on the agents topic (never raises)."""
    message = {"type": event_type, "channel": "agents", "at": iso_now(), **json_safe(payload)}
    try:
        manager.publish(TOPIC_AGENTS, message)
    except Exception:  # pragma: no cover - realtime is best effort
        pass


def estimate_cost(mode: str, tokens_in: int, tokens_out: int) -> tuple[float, str]:
    """Cost estimate with an explicit basis string."""
    if mode in {"deterministic_fallback", "heuristic"}:
        return 0.0, "no LLM call (deterministic provider); cost 0"
    cost = (tokens_in / 1_000_000) * _LIVE_INPUT_USD_PER_MTOKEN + (
        tokens_out / 1_000_000
    ) * _LIVE_OUTPUT_USD_PER_MTOKEN
    return round(cost, 6), "token estimate x published per-million-token rate"


class ExecutionTracker:
    """Wraps one node execution and its tool calls."""

    def __init__(
        self,
        db: Session,
        *,
        task: AiTask,
        agent_name: str,
        step_index: int,
        input_summary: dict[str, Any] | None = None,
        provider_meta: dict[str, Any] | None = None,
        kind: str = "agent",
    ) -> None:
        self.db = db
        self.task = task
        self.agent_name = agent_name
        self.step_index = step_index
        self.kind = kind
        self.provider_meta = json_safe(provider_meta or {})
        self.tool_calls: list[dict[str, Any]] = []
        self.started = time.perf_counter()
        self.execution = AgentExecution(
            task_pk=task.id,
            task_id=task.task_id,
            agent_name=agent_name,
            step_index=step_index,
            status="running",
            input=json_safe(input_summary or {}),
            output={},
            tool_calls=[],
            retries=0,
            started_at=utcnow(),
        )
        db.add(self.execution)
        db.flush()
        publish_agent_event(
            "agent.started",
            task_id=task.task_id,
            agent=agent_name,
            execution_id=self.execution.id,
            step_index=step_index,
            kind=kind,
        )

    # -- tools ------------------------------------------------------------ #
    @property
    def execution_id(self) -> str:
        return self.execution.id

    def tool(
        self,
        name: str,
        arguments: dict[str, Any],
        fn: Callable[[], Any],
        *,
        summarise: Callable[[Any], dict[str, Any]] | None = None,
    ) -> Any:
        """Run one tool call and persist a ``ToolInvocation`` row for it."""
        started = time.perf_counter()
        try:
            result = fn()
        except Exception as exc:
            duration = round((time.perf_counter() - started) * 1000, 2)
            invocation = ToolInvocation(
                agent_execution_id=self.execution.id,
                tool_name=name,
                arguments=json_safe(arguments),
                result={},
                status="error",
                duration_ms=duration,
                error=f"{type(exc).__name__}: {exc}",
            )
            self.db.add(invocation)
            self.db.flush()
            self.tool_calls.append(
                {"tool": name, "status": "error", "duration_ms": duration, "error": str(exc),
                 "invocation_id": invocation.id}
            )
            self.execution.tool_calls = list(self.tool_calls)
            publish_agent_event(
                "tool.failed", task_id=self.task.task_id, agent=self.agent_name, tool=name,
                duration_ms=duration, error=str(exc), invocation_id=invocation.id,
            )
            raise
        duration = round((time.perf_counter() - started) * 1000, 2)
        summary = summarise(result) if summarise else {
            "keys": sorted(result) if isinstance(result, dict) else None
        }
        invocation = ToolInvocation(
            agent_execution_id=self.execution.id,
            tool_name=name,
            arguments=json_safe(arguments),
            result=json_safe(summary),
            status="success",
            duration_ms=duration,
        )
        self.db.add(invocation)
        self.db.flush()
        self.tool_calls.append(
            {"tool": name, "status": "success", "duration_ms": duration, "invocation_id": invocation.id}
        )
        self.execution.tool_calls = list(self.tool_calls)
        publish_agent_event(
            "tool.finished", task_id=self.task.task_id, agent=self.agent_name, tool=name,
            duration_ms=duration, invocation_id=invocation.id,
        )
        return result

    # -- lifecycle -------------------------------------------------------- #
    def finish(
        self,
        output: dict[str, Any],
        *,
        status: str = "success",
        retries: int = 0,
        provider_meta: dict[str, Any] | None = None,
    ) -> AgentExecution:
        duration = round((time.perf_counter() - self.started) * 1000, 2)
        meta = json_safe(provider_meta or self.provider_meta)
        narrative = str(output.get("summary", "") or "")
        tokens_out = int(output.get("tokens_out") or (max(1, len(narrative) // 4) if narrative else 0))
        tokens_in = int(output.get("tokens_in") or 0)
        mode = str(meta.get("mode", "deterministic_fallback"))
        cost, basis = estimate_cost(mode, tokens_in, tokens_out)
        self.execution.status = status
        self.execution.output = json_safe(output)
        self.execution.duration_ms = duration
        self.execution.retries = int(retries)
        self.execution.tokens_in = tokens_in
        self.execution.tokens_out = tokens_out
        self.execution.cost_usd = float(output.get("cost_usd") or cost)
        self.execution.finished_at = utcnow()
        self.execution.tool_calls = list(self.tool_calls)
        self.db.flush()
        publish_agent_event(
            f"agent.{'finished' if status == 'success' else status}",
            task_id=self.task.task_id,
            agent=self.agent_name,
            execution_id=self.execution.id,
            status=status,
            duration_ms=duration,
            retries=int(retries),
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=self.execution.cost_usd,
            cost_basis=basis,
            tool_calls=len(self.tool_calls),
        )
        return self.execution

    def fail(self, exc: BaseException, *, attempts: int,
             duration_ms: float | None = None) -> AgentExecution:
        duration = duration_ms if duration_ms is not None else round((time.perf_counter() - self.started) * 1000, 2)
        self.execution.status = "failed"
        self.execution.error = f"{type(exc).__name__}: {exc}"
        self.execution.duration_ms = round(float(duration), 2)
        self.execution.retries = max(int(attempts) - 1, 0)
        self.execution.finished_at = utcnow()
        self.execution.tool_calls = list(self.tool_calls)
        self.db.flush()
        publish_agent_event(
            "agent.failed",
            task_id=self.task.task_id,
            agent=self.agent_name,
            execution_id=self.execution.id,
            duration_ms=self.execution.duration_ms,
            retries=self.execution.retries,
            error=self.execution.error,
        )
        return self.execution


def save_checkpoint(
    db: Session,
    task: AiTask,
    state: dict[str, Any],
    *,
    node: str,
    next_nodes: list[str] | None = None,
    note: str | None = None,
) -> None:
    """Mirror the LangGraph state into ``AiTask.checkpoint`` (durable carrier).

    The in-process LangGraph checkpointer owns the live suspend/resume cursor;
    this row is what an operator (or a restarted process) reads to see the exact
    step, plan, agent outputs and pending approval of the run.
    """
    checkpoint = {
        "node": node,
        "next": list(next_nodes or []),
        "step_index": int(state.get("step_index", 0) or 0),
        "run_id": state.get("run_id"),
        "thread_id": state.get("thread_id"),
        "intent": state.get("intent", {}),
        "plan": state.get("plan", {}),
        "agent_results": state.get("agent_results", {}),
        "errors": state.get("errors", []),
        "approval_id": state.get("approval_id", ""),
        "approval_required": bool(state.get("approval_required")),
        "decision": state.get("decision", {}),
        "orders": state.get("orders", []),
        "final_status": state.get("final_status"),
        "tokens_in": state.get("tokens_in", 0),
        "tokens_out": state.get("tokens_out", 0),
        "cost_usd": state.get("cost_usd", 0.0),
        "updated_at": iso_now(),
    }
    if note:
        checkpoint["note"] = note
    task.checkpoint = json_safe(checkpoint)
    task.tokens_in = int(state.get("tokens_in", 0) or 0)
    task.tokens_out = int(state.get("tokens_out", 0) or 0)
    task.cost_usd = float(state.get("cost_usd", 0.0) or 0.0)
    db.flush()


def execution_payload(execution: AgentExecution,
                      tool_calls: list[ToolInvocation] | None = None) -> dict[str, Any]:
    payload = {
        "id": execution.id,
        "task_id": execution.task_id,
        "agent_name": execution.agent_name,
        "step_index": execution.step_index,
        "status": execution.status,
        "input": execution.input or {},
        "output": execution.output or {},
        "tool_calls": execution.tool_calls or [],
        "duration_ms": execution.duration_ms,
        "retries": execution.retries,
        "error": execution.error,
        "tokens_in": execution.tokens_in,
        "tokens_out": execution.tokens_out,
        "cost_usd": execution.cost_usd,
        "started_at": execution.started_at.isoformat() if execution.started_at else None,
        "finished_at": execution.finished_at.isoformat() if execution.finished_at else None,
    }
    if tool_calls is not None:
        payload["invocations"] = [
            {
                "id": inv.id,
                "tool_name": inv.tool_name,
                "arguments": inv.arguments or {},
                "result": inv.result or {},
                "status": inv.status,
                "duration_ms": inv.duration_ms,
                "error": inv.error,
                "created_at": inv.created_at.isoformat() if inv.created_at else None,
            }
            for inv in tool_calls
        ]
    return payload
