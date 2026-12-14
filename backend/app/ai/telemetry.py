"""Observability for the orchestration run.

Every graph node and every tool call produces a durable row:

* ``AgentExecution`` - one per node execution (orchestration nodes included),
  with duration, retries, error, token and cost estimates.
* ``ToolInvocation`` - one per tool call, with arguments, result summary,
  duration and status (including failed attempts).
* ``HumanApproval`` - written by the approval nodes (see ``app/ai/pipeline.py``).

Live progress is pushed to ``TOPIC_AGENTS`` through
``app.services.realtime.manager`` so the command centre / WebSocket clients see
``agent.started`` -> ``agent.finished`` / ``agent.failed`` events as they happen.
"""
from __future__ import annotations

import time
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai._state import iso_now, json_safe
from app.models import AgentExecution, AiTask, HumanApproval, ToolInvocation, utcnow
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
    if mode == "deterministic_fallback" or mode == "heuristic":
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
        summary = summarise(result) if summarise else {"keys": sorted(result) if isinstance(result, dict) else None}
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

    def fail(self, exc: BaseException, *, attempts: int, duration_ms: float | None = None) -> AgentExecution:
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
    this row is what an operator (or a restarted process) can read to see the
    exact step, plan, agent outputs and pending approval of the run.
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


def execution_payload(execution: AgentExecution, tool_calls: list[ToolInvocation] | None = None) -> dict[str, Any]:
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


# --------------------------------------------------------------------------- #
# Orchestrator-facing observability API (used by app.ai.pipeline / app.ai.service)
# --------------------------------------------------------------------------- #
def publish(event_type: str, *, task: Any = None, agent_name: str | None = None,
            payload: dict[str, Any] | None = None) -> None:
    """Publish a task/agent event on the agents topic (never raises)."""
    body: dict[str, Any] = {"task_id": getattr(task, "task_id", None), "agent": agent_name}
    body.update(payload or {})
    publish_agent_event(event_type, **body)


def start_execution(db: Session, task: AiTask, agent_name: str, step_index: int,
                    input_summary: dict[str, Any] | None = None) -> AgentExecution:
    """Create the durable AgentExecution row for one node/agent step."""
    execution = AgentExecution(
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
    db.add(execution)
    db.flush()
    publish("agent.started", task=task, agent_name=agent_name,
            payload={"execution_id": execution.id, "step_index": step_index})
    return execution


def record_tool_calls(db: Session, execution: AgentExecution,
                      tool_calls: list[dict[str, Any]] | None) -> list[ToolInvocation]:
    """Persist one ``ToolInvocation`` row per recorded tool call."""
    rows: list[ToolInvocation] = []
    for call in tool_calls or []:
        row = ToolInvocation(
            agent_execution_id=execution.id,
            tool_name=str(call.get("tool_name") or "unknown")[:80],
            arguments=json_safe(call.get("arguments") or {}),
            result=json_safe(call.get("result") or {}),
            status=str(call.get("status") or "success"),
            duration_ms=call.get("duration_ms"),
            error=(str(call.get("error"))[:2000] if call.get("error") else None),
        )
        db.add(row)
        rows.append(row)
    if rows:
        db.flush()
    return rows


def finish_execution(
    db: Session,
    execution: AgentExecution,
    *,
    output: dict[str, Any] | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    status: str = "success",
    duration_ms: int | None = None,
    retries: int = 0,
    error: str | None = None,
    tokens_in: int = 0,
    tokens_out: int = 0,
    cost_usd: float = 0.0,
) -> AgentExecution:
    """Close an execution row: output, durations, token/cost and tool rows."""
    record_tool_calls(db, execution, tool_calls)
    execution.output = json_safe(output or {})
    execution.tool_calls = json_safe([
        {
            "tool_name": call.get("tool_name"),
            "status": call.get("status"),
            "duration_ms": call.get("duration_ms"),
            "arguments": call.get("arguments") or {},
            "error": call.get("error"),
        }
        for call in (tool_calls or [])
    ])
    execution.status = status
    execution.duration_ms = int(duration_ms or 0)
    execution.retries = int(retries or 0)
    execution.error = (error[:4000] if error else None)
    execution.tokens_in = int(tokens_in or 0)
    execution.tokens_out = int(tokens_out or 0)
    execution.cost_usd = float(cost_usd or 0.0)
    execution.finished_at = utcnow()
    db.flush()
    task = db.get(AiTask, execution.task_pk)
    publish("agent.finished" if status in {"success", "ok"} else "agent.failed",
            task=task, agent_name=execution.agent_name,
            payload={"execution_id": execution.id, "status": status,
                     "duration_ms": execution.duration_ms, "retries": execution.retries,
                     "error": execution.error})
    return execution


def command_centre(db: Session, *, scope_user_id: str | None = None) -> dict[str, Any]:
    """Live orchestration dashboard, computed entirely from persisted rows."""
    from app.ai.team import agent_catalog

    task_stmt = select(AiTask)
    if scope_user_id:
        task_stmt = task_stmt.where(AiTask.user_id == scope_user_id)
    tasks = db.execute(task_stmt).scalars().all()
    counts = {status: 0 for status in (
        "pending", "running", "awaiting_approval", "approved", "rejected", "completed",
        "failed", "cancelled", "paused",
    )}
    for task in tasks:
        counts[task.status] = counts.get(task.status, 0) + 1

    execution_stmt = (
        select(AgentExecution)
        .join(AiTask, AiTask.id == AgentExecution.task_pk)
    )
    if scope_user_id:
        execution_stmt = execution_stmt.where(AiTask.user_id == scope_user_id)
    executions = db.execute(execution_stmt).scalars().all()

    by_agent: dict[str, list[AgentExecution]] = {}
    for execution in executions:
        by_agent.setdefault(execution.agent_name, []).append(execution)

    agent_rows = []
    for entry in agent_catalog():
        rows = sorted(by_agent.get(entry["name"], []), key=lambda row: row.started_at, reverse=True)
        last = rows[0] if rows else None
        durations = [row.duration_ms for row in rows if row.duration_ms is not None]
        agent_rows.append({
            "agent_name": entry["name"],
            "responsibility": entry["responsibility"],
            "runs": len(rows),
            "success": sum(1 for row in rows if row.status == "success"),
            "failed": sum(1 for row in rows if row.status == "failed"),
            "last_status": last.status if last else None,
            "last_task_id": last.task_id if last else None,
            "last_duration_ms": last.duration_ms if last else None,
            "last_error": last.error if last else None,
            "last_run_at": last.started_at.isoformat() if last and last.started_at else None,
            "avg_duration_ms": int(sum(durations) / len(durations)) if durations else None,
        })

    approval_stmt = (
        select(HumanApproval).join(AiTask, AiTask.id == HumanApproval.task_pk)
    )
    if scope_user_id:
        approval_stmt = approval_stmt.where(AiTask.user_id == scope_user_id)
    approvals = db.execute(approval_stmt).scalars().all()
    today = utcnow().date()

    failure_rows = [
        {
            "task_id": row.task_id,
            "agent_name": row.agent_name,
            "error": row.error,
            "retries": row.retries,
            "at": row.started_at.isoformat() if row.started_at else None,
        }
        for row in sorted(
            (row for row in executions if row.status == "failed"),
            key=lambda row: row.started_at, reverse=True,
        )[:10]
    ]

    tool_stmt = (
        select(ToolInvocation, AgentExecution)
        .join(AgentExecution, AgentExecution.id == ToolInvocation.agent_execution_id)
        .order_by(ToolInvocation.created_at.desc())
        .limit(15)
    )
    recent_tools = [
        {
            "tool_name": invocation.tool_name,
            "agent_name": execution.agent_name,
            "task_id": execution.task_id,
            "status": invocation.status,
            "duration_ms": invocation.duration_ms,
            "created_at": invocation.created_at.isoformat() if invocation.created_at else None,
        }
        for invocation, execution in db.execute(tool_stmt).all()
    ]

    running = [
        {
            "task_id": task.task_id,
            "intent": task.intent,
            "channel": task.channel,
            "status": task.status,
            "created_at": task.created_at.isoformat() if task.created_at else None,
            "checkpoint_node": (task.checkpoint or {}).get("last_node"),
        }
        for task in sorted(tasks, key=lambda row: row.created_at, reverse=True)
        if task.status in {"running", "pending", "awaiting_approval", "paused"}
    ][:10]

    return {
        "generated_at": utcnow().isoformat(),
        "scope": "all" if scope_user_id is None else "own",
        "tasks": {**counts, "total": len(tasks)},
        "running_tasks": running,
        "agents": agent_rows,
        "tokens": {
            "tokens_in": int(sum(task.tokens_in or 0 for task in tasks)),
            "tokens_out": int(sum(task.tokens_out or 0 for task in tasks)),
            "cost_usd": round(sum(float(task.cost_usd or 0) for task in tasks), 8),
            "agent_runs": len(executions),
            "tool_calls": int(sum(len(row.tool_calls or []) for row in executions)),
        },
        "recent_tool_calls": recent_tools,
        "failures": failure_rows,
        "approvals": {
            "pending": sum(1 for row in approvals if row.status == "pending"),
            "approved": sum(1 for row in approvals if row.status == "approved"),
            "modified": sum(1 for row in approvals if row.status == "modified"),
            "rejected": sum(1 for row in approvals if row.status == "rejected"),
            "decided_today": sum(
                1 for row in approvals
                if row.decided_at is not None and row.decided_at.date() == today
            ),
        },
    }


def agent_registry(db: Session, *, scope_user_id: str | None = None) -> list[dict[str, Any]]:
    """Agent registry (responsibility + tools) with the last observed run."""
    from app.ai.team import agent_catalog

    entries = agent_catalog()
    stmt = select(AgentExecution)
    if scope_user_id:
        stmt = stmt.join(AiTask, AiTask.id == AgentExecution.task_pk).where(AiTask.user_id == scope_user_id)
    executions = db.execute(stmt).scalars().all()
    by_agent: dict[str, list[AgentExecution]] = {}
    for execution in executions:
        by_agent.setdefault(execution.agent_name, []).append(execution)
    for entry in entries:
        rows = sorted(by_agent.get(entry["name"], []), key=lambda row: row.started_at, reverse=True)
        last = rows[0] if rows else None
        entry["last_run"] = {
            "status": last.status if last else None,
            "task_id": last.task_id if last else None,
            "duration_ms": last.duration_ms if last else None,
            "error": last.error if last else None,
            "started_at": last.started_at.isoformat() if last and last.started_at else None,
        }
    return entries
