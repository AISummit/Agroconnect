"""Service layer for the AI orchestration API.

Keeps the router thin and puts every authorisation/ownership rule in one place.
The graph itself lives in :mod:`app.ai.orchestration.graph`; this module creates
task rows, runs/resumes the graph, and shapes the read models used by the
command centre, trace and approval endpoints.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.ai.orchestration import graph as graph_module
from app.ai.orchestration.observability import estimate_cost, execution_payload
from app.ai.orchestration.orders import create_orders_from_approval, order_payload
from app.ai.orchestration.providers import get_provider, provider_health
from app.ai.orchestration.state import (
    AGENT_NAMES,
    AGENT_RESPONSIBILITIES,
    AGENT_SOURCES,
    AGENT_TOOLS,
    ORCHESTRATION_NODES,
    json_safe,
)
from app.constants import (
    AI_AWAITING_APPROVAL,
    AI_CANCELLED,
    AI_COMPLETED,
    AI_FAILED,
    AI_PAUSED,
    AI_PENDING,
    AI_REJECTED,
    AI_RUNNING,
    APPROVAL_APPROVED,
    APPROVAL_ESCALATED,
    APPROVAL_MODIFIED,
    APPROVAL_PAUSED,
    APPROVAL_PENDING,
    APPROVAL_REJECTED,
)
from app.core.config import settings
from app.core.db import healthcheck
from app.core.errors import ConflictError, NotFoundError, PermissionDenied, ValidationFailed
from app.core.pagination import PageParams, page_meta, paginate_query
from app.models import (
    AgentExecution,
    AiTask,
    AuditLog,
    HumanApproval,
    Order,
    ToolInvocation,
    User,
    utcnow,
)
from app.services import audit
from app.services.ids import business_reference

DECISIONS = {"approve", "reject", "modify", "escalate", "pause"}
TERMINAL_TASK_STATUSES = {AI_COMPLETED, AI_REJECTED, AI_FAILED, AI_CANCELLED}
APPROVAL_ROLES_BY_DECISION = {
    "approve": {APPROVAL_APPROVED},
    "modify": {APPROVAL_MODIFIED},
    "reject": {APPROVAL_REJECTED},
    "escalate": {APPROVAL_ESCALATED},
    "pause": {APPROVAL_PAUSED},
}


# --------------------------------------------------------------------------- #
# Task creation & run
# --------------------------------------------------------------------------- #
def create_task(
    db: Session,
    *,
    user: User,
    message: str,
    channel: str = "web",
    intent_hint: str | None = None,
    context: dict[str, Any] | None = None,
    instructions: list[str] | None = None,
) -> AiTask:
    task = AiTask(
        task_id=business_reference("ai_task"),
        user_id=user.id,
        intent=(intent_hint or "auto")[:60],
        channel=channel,
        status=AI_PENDING,
        request={
            "message": message,
            "context": json_safe(context or {}),
            "intent_hint": intent_hint,
            "instructions": list(instructions or []),
            "feedback": [],
            "channel": channel,
            "requested_by": user.email,
        },
        plan={},
        result={},
        approval_required=False,
        is_demo=bool(settings.demo_mode),
        checkpoint={},
    )
    db.add(task)
    db.commit()
    db.refresh(task)

    graph_module.start_run(
        task_pk=task.id,
        message=message,
        channel=channel,
        request_context={"context": json_safe(context or {}), "intent_hint": intent_hint,
                         "user_role": user.role},
        instructions=list(instructions or []),
        run_id="1",
    )
    db.expire_all()
    db.refresh(task)
    if task.intent == "auto" and (task.result or {}).get("intent"):
        task.intent = str((task.result or {})["intent"].get("name") or "general")[:60]
        db.commit()
        db.refresh(task)
    return task


def retry_task(db: Session, task: AiTask, *, user: User) -> AiTask:
    if task.status not in {AI_FAILED, AI_CANCELLED}:
        raise ConflictError(
            f"Only failed or cancelled tasks can be retried (task is {task.status})",
            code="task_not_retryable",
        )
    try:
        run_id = int((task.checkpoint or {}).get("run_id") or 1) + 1
    except (TypeError, ValueError):  # pragma: no cover - defensive
        run_id = 2
    request = dict(task.request or {})
    graph_module.start_run(
        task_pk=task.id,
        message=request.get("message") or "",
        channel=request.get("channel") or task.channel,
        request_context={"context": request.get("context") or {}, "retry": run_id},
        instructions=list(request.get("instructions") or []),
        run_id=str(run_id),
    )
    db.expire_all()
    db.refresh(task)
    audit.record(db, action="ai.task.retried", entity_type="ai_task", entity_id=task.id, actor=user,
                 after={"run_id": run_id, "status": task.status})
    db.commit()
    return task


# --------------------------------------------------------------------------- #
# Authorisation helpers
# --------------------------------------------------------------------------- #
def can_observe(db: Session, user: User) -> bool:
    from app.core.deps import user_permissions

    return "ai:observe" in user_permissions(db, user)


def is_staff(user: User) -> bool:
    return user.role in {"admin", "support_officer"}


def can_view(db: Session, task: AiTask, user: User) -> bool:
    return task.user_id == user.id or can_observe(db, user) or is_staff(user)


def get_task(db: Session, identifier: str, *, user: User | None = None) -> AiTask:
    task = db.get(AiTask, identifier) if len(identifier) == 36 else None
    if task is None:
        task = db.execute(select(AiTask).where(AiTask.task_id == identifier)).scalar_one_or_none()
    if task is None:
        raise NotFoundError(f"AI task '{identifier}' not found", code="ai_task_not_found")
    if user is not None and not can_view(db, task, user):
        raise PermissionDenied("You cannot read this AI task", code="ai_task_forbidden")
    return task


def can_decide(db: Session, approval: HumanApproval, user: User) -> bool:
    roles = set(approval.required_roles or [])
    if user.role in roles or user.role == "admin":
        return True
    task = db.get(AiTask, approval.task_pk)
    return bool(task is not None and task.user_id == user.id)


# --------------------------------------------------------------------------- #
# Read models
# --------------------------------------------------------------------------- #
def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def task_payload(db: Session, task: AiTask, *, include_result: bool = True) -> dict[str, Any]:
    result = dict(task.result or {})
    executions = int(
        db.execute(
            select(func.count()).select_from(AgentExecution).where(AgentExecution.task_pk == task.id)
        ).scalar()
        or 0
    )
    tool_calls = int(
        db.execute(
            select(func.count())
            .select_from(ToolInvocation)
            .join(AgentExecution, AgentExecution.id == ToolInvocation.agent_execution_id)
            .where(AgentExecution.task_pk == task.id)
        ).scalar()
        or 0
    )
    approvals = db.execute(
        select(HumanApproval).where(HumanApproval.task_pk == task.id).order_by(HumanApproval.created_at)
    ).scalars().all()
    payload: dict[str, Any] = {
        "id": task.id,
        "task_id": task.task_id,
        "intent": task.intent,
        "channel": task.channel,
        "status": task.status,
        "user_id": task.user_id,
        "is_demo": bool(task.is_demo),
        "approval_required": bool(task.approval_required),
        "approval_id": task.approval_id,
        "error": task.error,
        "duration_ms": task.duration_ms,
        "tokens_in": task.tokens_in,
        "tokens_out": task.tokens_out,
        "cost_usd": task.cost_usd,
        "created_at": _iso(task.created_at),
        "started_at": _iso(task.started_at),
        "finished_at": _iso(task.finished_at),
        "request": task.request or {},
        "plan": task.plan or {},
        "checkpoint": {
            key: (task.checkpoint or {}).get(key)
            for key in ("node", "next", "step_index", "run_id", "approval_id", "updated_at", "note")
        },
        "summary": result.get("summary"),
        "counters": {
            "executions": executions,
            "tool_calls": tool_calls,
            "approvals": len(approvals),
            "pending_approvals": sum(1 for approval in approvals if approval.status == APPROVAL_PENDING),
            "errors": len(result.get("errors") or []),
        },
        "approvals": [approval_payload(approval) for approval in approvals],
    }
    if include_result:
        payload["result"] = result
    return payload


def approval_payload(approval: HumanApproval) -> dict[str, Any]:
    return {
        "id": approval.id,
        "task_id": approval.task_id,
        "kind": approval.kind,
        "title": approval.title,
        "summary": approval.summary,
        "status": approval.status,
        "required_roles": approval.required_roles or [],
        "requested_by": approval.requested_by,
        "decided_by": approval.decided_by,
        "decided_at": _iso(approval.decided_at),
        "decision_note": approval.decision_note,
        "proposed_action": approval.proposed_action or {},
        "alternatives": approval.alternatives or [],
        "modifications": approval.modifications or {},
        "created_at": _iso(approval.created_at),
    }


def list_tasks(
    db: Session,
    *,
    user: User,
    params: PageParams,
    status: str | None = None,
    intent: str | None = None,
    mine: bool | None = None,
) -> dict[str, Any]:
    stmt = select(AiTask)
    observe = can_observe(db, user)
    if mine or not observe:
        stmt = stmt.where(AiTask.user_id == user.id)
    if status:
        stmt = stmt.where(AiTask.status == status)
    if intent:
        stmt = stmt.where(AiTask.intent == intent)
    stmt = stmt.order_by(AiTask.created_at.desc())
    rows, total = paginate_query(db, stmt, params)
    return {
        "items": [task_payload(db, task, include_result=False) for task in rows],
        "meta": page_meta(total, params).model_dump(),
        "filters": {"status": status, "intent": intent, "scope": "all" if observe and not mine else "own"},
    }


def executions_for_task(db: Session, task: AiTask) -> list[dict[str, Any]]:
    rows = db.execute(
        select(AgentExecution)
        .where(AgentExecution.task_pk == task.id)
        .order_by(AgentExecution.started_at, AgentExecution.step_index)
    ).scalars().all()
    ids = [row.id for row in rows]
    invocations: dict[str, list[ToolInvocation]] = {row_id: [] for row_id in ids}
    if ids:
        for invocation in db.execute(
            select(ToolInvocation)
            .where(ToolInvocation.agent_execution_id.in_(ids))
            .order_by(ToolInvocation.created_at)
        ).scalars().all():
            invocations.setdefault(invocation.agent_execution_id, []).append(invocation)
    return [execution_payload(row, invocations.get(row.id, [])) for row in rows]


def trace_for_task(db: Session, task: AiTask) -> dict[str, Any]:
    executions = executions_for_task(db, task)
    approvals = db.execute(
        select(HumanApproval).where(HumanApproval.task_pk == task.id).order_by(HumanApproval.created_at)
    ).scalars().all()
    steps: list[dict[str, Any]] = []
    for execution in executions:
        steps.append(
            {
                "at": execution.get("started_at"),
                "kind": "node",
                "node": execution["agent_name"],
                "status": execution["status"],
                "duration_ms": execution["duration_ms"],
                "retries": execution["retries"],
                "error": execution["error"],
                "execution_id": execution["id"],
                "summary": (execution.get("output") or {}).get("summary"),
            }
        )
        for invocation in execution.get("invocations", []):
            steps.append(
                {
                    "at": invocation.get("created_at"),
                    "kind": "tool",
                    "node": execution["agent_name"],
                    "tool": invocation["tool_name"],
                    "status": invocation["status"],
                    "duration_ms": invocation["duration_ms"],
                    "error": invocation["error"],
                }
            )
    for approval in approvals:
        steps.append(
            {
                "at": _iso(approval.created_at),
                "kind": "approval",
                "node": "approval",
                "status": approval.status,
                "approval_id": approval.id,
                "summary": approval.title,
            }
        )
        if approval.decided_at is not None:
            steps.append(
                {
                    "at": _iso(approval.decided_at),
                    "kind": "decision",
                    "node": "apply_decision",
                    "status": approval.status,
                    "approval_id": approval.id,
                    "summary": approval.decision_note or f"decision recorded: {approval.status}",
                }
            )
    steps.sort(key=lambda step: (step.get("at") or "", step.get("kind") != "node"))
    live = graph_module.graph_state(task.id)
    return {
        "task_id": task.task_id,
        "status": task.status,
        "steps": steps,
        "executions": executions,
        "approvals": [approval_payload(approval) for approval in approvals],
        "checkpoint": task.checkpoint or {},
        "graph": {
            "topology": graph_module.graph_topology(),
            "pending": live.get("pending"),
            "next": live.get("next"),
            "interrupt": live.get("interrupt"),
        },
    }


def approvals_for_task(db: Session, task: AiTask) -> list[dict[str, Any]]:
    rows = db.execute(
        select(HumanApproval).where(HumanApproval.task_pk == task.id).order_by(HumanApproval.created_at)
    ).scalars().all()
    return [approval_payload(row) for row in rows]


def pending_approvals(db: Session, user: User, params: PageParams) -> dict[str, Any]:
    stmt = select(HumanApproval, AiTask).join(AiTask, AiTask.id == HumanApproval.task_pk).where(
        HumanApproval.status.in_([APPROVAL_PENDING, APPROVAL_PAUSED]),
        AiTask.status.not_in([AI_CANCELLED, AI_REJECTED, AI_COMPLETED]),
    ).order_by(HumanApproval.created_at.desc())
    pairs = db.execute(stmt).all()
    if not is_staff(user):
        pairs = [
            (approval, task)
            for approval, task in pairs
            if task.user_id == user.id or user.role in (approval.required_roles or [])
        ]
    total = len(pairs)
    window = pairs[params.offset: params.offset + params.limit]
    return {
        "items": [approval_payload(approval) for approval, _task in window],
        "meta": page_meta(total, params).model_dump(),
        "filters": {"status": "pending", "scope": "staff" if is_staff(user) else "role_or_owner"},
    }


# --------------------------------------------------------------------------- #
# Decisions
# --------------------------------------------------------------------------- #
def _orders_for_approval(db: Session, approval: HumanApproval) -> list[dict[str, Any]]:
    rows = db.execute(
        select(Order).where(Order.approval_id == approval.id).order_by(Order.created_at)
    ).scalars().all()
    return [order_payload(order) for order in rows]


def decide(
    db: Session,
    *,
    approval: HumanApproval,
    actor: User,
    decision: str,
    note: str | None = None,
    modifications: dict[str, Any] | None = None,
) -> dict[str, Any]:
    decision = (decision or "").strip().lower()
    if decision not in DECISIONS:
        raise ValidationFailed(
            f"Unknown decision '{decision}'", code="invalid_decision", details={"allowed": sorted(DECISIONS)}
        )
    task = db.get(AiTask, approval.task_pk)
    if task is None:  # pragma: no cover - FK guarantees it
        raise NotFoundError("Task for this approval no longer exists", code="ai_task_not_found")
    if not can_decide(db, approval, actor):
        raise PermissionDenied(
            "You are not allowed to decide this approval",
            code="approval_forbidden",
            details={"required_roles": approval.required_roles, "your_role": actor.role},
        )
    if task.status == AI_CANCELLED:
        raise ConflictError("The task was cancelled; its approval can no longer be decided",
                            code="task_cancelled")

    if approval.status in {APPROVAL_APPROVED, APPROVAL_MODIFIED} and decision in {"approve", "modify"}:
        orders = _orders_for_approval(db, approval)
        return {
            "approval": approval_payload(approval),
            "task": task_payload(db, task, include_result=False),
            "order": orders[0] if orders else None,
            "orders": orders,
            "replayed": True,
            "idempotent": True,
            "note": "Approval was already decided; no additional order was created.",
        }

    if approval.status not in {APPROVAL_PENDING, APPROVAL_PAUSED}:
        raise ConflictError(
            f"Approval is {approval.status} and cannot be decided again",
            code="approval_not_pending",
        )

    instructions = list((task.request or {}).get("instructions") or [])
    resume_decision = {
        "decision": decision,
        "note": note,
        "modifications": json_safe(modifications or {}),
        "decided_by": actor.id,
        "decided_by_role": actor.role,
        "instructions": instructions,
        "at": utcnow().isoformat(),
    }

    was_pending = bool(graph_module.graph_state(task.id).get("pending"))
    if was_pending:
        graph_module.resume_run(task_pk=task.id, decision=resume_decision)
    else:
        # The graph already reached END for this approval (an escalated
        # follow-up approval): apply the decision directly, still exactly once.
        _apply_decision_without_graph(
            db, task=task, approval=approval, actor=actor, decision=decision,
            note=note, modifications=modifications,
        )

    db.expire_all()
    db.refresh(approval)
    db.refresh(task)
    orders = _orders_for_approval(db, approval)
    return {
        "approval": approval_payload(approval),
        "task": task_payload(db, task, include_result=True),
        "order": orders[0] if orders else None,
        "orders": orders,
        "replayed": False,
        "idempotent": False,
        "decision": decision,
        "note": note,
    }


def _apply_decision_without_graph(
    db: Session,
    *,
    task: AiTask,
    approval: HumanApproval,
    actor: User,
    decision: str,
    note: str | None,
    modifications: dict[str, Any] | None,
) -> None:
    approval.decided_by = actor.id
    approval.decided_at = utcnow()
    approval.decision_note = note
    if modifications:
        approval.modifications = {"requested": json_safe(modifications)}
    if decision in {"approve", "modify"}:
        result = create_orders_from_approval(db, approval=approval, actor=actor,
                                             request_id=f"approval:{approval.id}")
        approval.status = APPROVAL_APPROVED if decision == "approve" else APPROVAL_MODIFIED
        if decision == "modify":
            approval.modifications = {**(approval.modifications or {}), "applied_diff": result["diff"]}
        task.status = AI_COMPLETED
        task.finished_at = utcnow()
        task.result = json_safe(
            {**(task.result or {}), "status": AI_COMPLETED, "orders": result["orders"]}
        )
    elif decision == "reject":
        approval.status = APPROVAL_REJECTED
        task.status = AI_REJECTED
        task.finished_at = utcnow()
    else:
        approval.status = APPROVAL_PAUSED if decision == "pause" else APPROVAL_ESCALATED
        task.status = AI_AWAITING_APPROVAL if decision == "escalate" else AI_PAUSED
    audit.record(db, action=f"ai.approval.{decision}", entity_type="human_approval",
                 entity_id=approval.id, actor=actor,
                 after={"decision": decision, "note": note, "modifications": modifications or {}})
    db.commit()


# --------------------------------------------------------------------------- #
# Task actions
# --------------------------------------------------------------------------- #
def pause_task(db: Session, task: AiTask, *, actor: User, reason: str | None = None) -> AiTask:
    if task.status not in {AI_RUNNING, AI_AWAITING_APPROVAL, AI_PENDING}:
        raise ConflictError(f"Cannot pause a task in status '{task.status}'", code="task_not_pausable")
    task.status = AI_PAUSED
    audit.record(db, action="ai.task.paused", entity_type="ai_task", entity_id=task.id, actor=actor,
                 after={"reason": reason})
    db.commit()
    db.refresh(task)
    return task


def resume_task(db: Session, task: AiTask, *, actor: User) -> AiTask:
    if task.status != AI_PAUSED:
        raise ConflictError(f"Cannot resume a task in status '{task.status}'", code="task_not_resumable")
    pending = db.execute(
        select(HumanApproval).where(
            HumanApproval.task_pk == task.id,
            HumanApproval.status.in_([APPROVAL_PENDING, APPROVAL_PAUSED]),
        )
    ).scalars().all()
    if pending:
        for approval in pending:
            approval.status = APPROVAL_PENDING
        task.status = AI_AWAITING_APPROVAL
        task.approval_id = pending[0].id
        task.approval_required = True
    else:
        task.status = AI_RUNNING
    audit.record(db, action="ai.task.resumed", entity_type="ai_task", entity_id=task.id, actor=actor,
                 after={"status": task.status})
    db.commit()
    db.refresh(task)
    return task


def cancel_task(db: Session, task: AiTask, *, actor: User, reason: str | None = None) -> AiTask:
    if task.status in {AI_COMPLETED, AI_REJECTED, AI_CANCELLED}:
        raise ConflictError(f"Task is already {task.status}", code="task_not_cancellable")
    task.status = AI_CANCELLED
    task.finished_at = utcnow()
    task.result = json_safe({**(task.result or {}), "status": AI_CANCELLED})
    audit.record(db, action="ai.task.cancelled", entity_type="ai_task", entity_id=task.id, actor=actor,
                 after={"reason": reason})
    db.commit()
    db.refresh(task)
    return task


def add_instruction(db: Session, task: AiTask, *, actor: User, instruction: str) -> AiTask:
    request = dict(task.request or {})
    instructions = list(request.get("instructions") or [])
    instructions.append(instruction)
    request["instructions"] = instructions
    task.request = json_safe(request)
    approvals = db.execute(
        select(HumanApproval).where(
            HumanApproval.task_pk == task.id, HumanApproval.status == APPROVAL_PENDING
        )
    ).scalars().all()
    for approval in approvals:
        approval.modifications = {
            **(approval.modifications or {}),
            "instructions": instructions,
        }
    audit.record(db, action="ai.task.instruction.added", entity_type="ai_task", entity_id=task.id,
                 actor=actor, after={"instruction": instruction, "count": len(instructions)})
    db.commit()
    db.refresh(task)
    return task


def record_feedback(
    db: Session,
    task: AiTask,
    *,
    actor: User,
    correct: bool | None = None,
    rating: int | None = None,
    comment: str | None = None,
    expected: str | None = None,
) -> AiTask:
    request = dict(task.request or {})
    feedback = list(request.get("feedback") or [])
    feedback.append(
        {
            "user_id": actor.id,
            "at": utcnow().isoformat(),
            "correct": correct,
            "rating": rating,
            "comment": comment,
            "expected": expected,
        }
    )
    request["feedback"] = feedback
    task.request = json_safe(request)
    audit.record(db, action="ai.task.feedback", entity_type="ai_task", entity_id=task.id, actor=actor,
                 after={"correct": correct, "rating": rating, "comment": comment})
    db.commit()
    db.refresh(task)
    return task


# --------------------------------------------------------------------------- #
# Command centre, registry, health
# --------------------------------------------------------------------------- #
def _count(db: Session, model, *conditions) -> int:
    stmt = select(func.count()).select_from(model)
    if conditions:
        stmt = stmt.where(*conditions)
    return int(db.execute(stmt).scalar() or 0)


def agent_registry(db: Session) -> list[dict[str, Any]]:
    registry: list[dict[str, Any]] = []
    for name in AGENT_NAMES:
        last = db.execute(
            select(AgentExecution)
            .where(AgentExecution.agent_name == name)
            .order_by(AgentExecution.started_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        registry.append(
            {
                "name": name,
                "responsibility": AGENT_RESPONSIBILITIES.get(name, ""),
                "tools": list(AGENT_TOOLS.get(name, ())),
                "source": AGENT_SOURCES.get(name, "app.ai.orchestration.graph"),
                "node": name,
                "executions": _count(db, AgentExecution, AgentExecution.agent_name == name),
                "failures": _count(
                    db,
                    AgentExecution,
                    AgentExecution.agent_name == name,
                    AgentExecution.status == "failed",
                ),
                "last_run": (
                    {
                        "status": last.status,
                        "task_id": last.task_id,
                        "duration_ms": last.duration_ms,
                        "retries": last.retries,
                        "tokens_in": last.tokens_in,
                        "tokens_out": last.tokens_out,
                        "cost_usd": last.cost_usd,
                        "started_at": _iso(last.started_at),
                        "finished_at": _iso(last.finished_at),
                    }
                    if last is not None
                    else None
                ),
            }
        )
    return registry


def command_centre(db: Session, *, user: User) -> dict[str, Any]:
    observe = can_observe(db, user)
    scope_condition = [] if observe else [AiTask.user_id == user.id]
    task_ids = select(AiTask.id).where(*scope_condition) if scope_condition else select(AiTask.id)

    status_counts = {
        status: _count(db, AiTask, AiTask.status == status, *scope_condition)
        for status in (AI_RUNNING, AI_PENDING, AI_AWAITING_APPROVAL, AI_PAUSED, AI_COMPLETED,
                       AI_REJECTED, AI_FAILED, AI_CANCELLED)
    }
    recent_tasks = db.execute(
        select(AiTask).where(*scope_condition).order_by(AiTask.created_at.desc()).limit(8)
    ).scalars().all()
    running = db.execute(
        select(AiTask)
        .where(AiTask.status.in_([AI_RUNNING, AI_PENDING, AI_AWAITING_APPROVAL, AI_PAUSED]), *scope_condition)
        .order_by(AiTask.created_at.desc())
        .limit(8)
    ).scalars().all()

    recent_executions = db.execute(
        select(AgentExecution)
        .where(AgentExecution.task_pk.in_(task_ids))
        .order_by(AgentExecution.started_at.desc())
        .limit(10)
    ).scalars().all()
    recent_tools = db.execute(
        select(ToolInvocation, AgentExecution)
        .join(AgentExecution, AgentExecution.id == ToolInvocation.agent_execution_id)
        .where(AgentExecution.task_pk.in_(task_ids))
        .order_by(ToolInvocation.created_at.desc())
        .limit(12)
    ).all()
    failures = db.execute(
        select(AgentExecution)
        .where(AgentExecution.status == "failed", AgentExecution.task_pk.in_(task_ids))
        .order_by(AgentExecution.started_at.desc())
        .limit(10)
    ).scalars().all()
    approvals = db.execute(
        select(HumanApproval)
        .join(AiTask, AiTask.id == HumanApproval.task_pk)
        .where(HumanApproval.status == APPROVAL_PENDING, *scope_condition)
        .order_by(HumanApproval.created_at.desc())
        .limit(10)
    ).scalars().all()

    durations = db.execute(
        select(func.avg(AgentExecution.duration_ms)).where(AgentExecution.task_pk.in_(task_ids))
    ).scalar()
    task_durations = db.execute(
        select(func.avg(AiTask.duration_ms)).where(*scope_condition, AiTask.duration_ms.is_not(None))
    ).scalar()
    tokens_in = int(
        db.execute(select(func.coalesce(func.sum(AiTask.tokens_in), 0)).where(*scope_condition)).scalar() or 0
    )
    tokens_out = int(
        db.execute(select(func.coalesce(func.sum(AiTask.tokens_out), 0)).where(*scope_condition)).scalar() or 0
    )
    cost = float(
        db.execute(select(func.coalesce(func.sum(AiTask.cost_usd), 0)).where(*scope_condition)).scalar() or 0.0
    )
    provider_meta = get_provider().meta().as_dict()
    _, cost_basis = estimate_cost(provider_meta["mode"], tokens_in, tokens_out)

    return {
        "generated_at": utcnow().isoformat(),
        "scope": "all" if observe else "own",
        "tasks": {
            "total": _count(db, AiTask, *scope_condition),
            "by_status": status_counts,
            "running": status_counts[AI_RUNNING] + status_counts[AI_PENDING],
            "awaiting_approval": status_counts[AI_AWAITING_APPROVAL],
            "completed": status_counts[AI_COMPLETED],
            "failed": status_counts[AI_FAILED],
            "rejected": status_counts[AI_REJECTED],
            "partial_results": _count(
                db, AiTask, AiTask.error.is_not(None), *scope_condition
            ),
        },
        "running_tasks": [task_payload(db, task, include_result=False) for task in running],
        "recent_tasks": [task_payload(db, task, include_result=False) for task in recent_tasks],
        "agent_statuses": agent_registry(db),
        "recent_executions": [
            {
                "agent": execution.agent_name,
                "task_id": execution.task_id,
                "status": execution.status,
                "duration_ms": execution.duration_ms,
                "retries": execution.retries,
                "error": execution.error,
                "started_at": _iso(execution.started_at),
            }
            for execution in recent_executions
        ],
        "recent_tool_calls": [
            {
                "tool": invocation.tool_name,
                "agent": execution.agent_name,
                "task_id": execution.task_id,
                "status": invocation.status,
                "duration_ms": invocation.duration_ms,
                "created_at": _iso(invocation.created_at),
            }
            for invocation, execution in recent_tools
        ],
        "failures": [
            {
                "task_id": execution.task_id,
                "agent": execution.agent_name,
                "error": execution.error,
                "retries": execution.retries,
                "at": _iso(execution.started_at),
            }
            for execution in failures
        ],
        "approvals": {
            "pending": _count(db, HumanApproval, HumanApproval.status == APPROVAL_PENDING),
            "items": [approval_payload(approval) for approval in approvals],
        },
        "tokens": {
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "cost_usd": round(cost, 6),
            "agent_runs": _count(db, AgentExecution, AgentExecution.task_pk.in_(task_ids)),
            "tool_calls": _count(
                db,
                ToolInvocation,
                ToolInvocation.agent_execution_id.in_(
                    select(AgentExecution.id).where(AgentExecution.task_pk.in_(task_ids))
                ),
            ),
        },
        "observability": {
            "avg_task_duration_ms": round(float(task_durations), 2) if task_durations else None,
            "avg_execution_duration_ms": round(float(durations), 2) if durations else None,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "cost_usd": round(cost, 6),
            "cost_basis": cost_basis,
            "provider": provider_meta,
            "checkpointer": graph_module.graph_topology()["checkpointer"],
        },
    }


def health(db: Session) -> dict[str, Any]:
    provider = provider_health()
    topology = graph_module.graph_topology()
    conditional = any(
        len(edge) == 3 and edge[1] == "conditional" for edge in topology["edges"]
    )
    return {
        "status": "ok" if healthcheck() else "degraded",
        "orchestrator": "langgraph",
        "langgraph": {
            "nodes": topology["nodes"],
            "agent_nodes": list(AGENT_NAMES),
            "orchestration_nodes": list(ORCHESTRATION_NODES),
            "interrupt": topology["interrupt"],
            "checkpointer": topology["checkpointer"],
            "checkpoint_backend_setting": settings.agent_checkpoint_backend,
            "durable_checkpoint_carrier": "ai_tasks.checkpoint",
        },
        # Explicit, machine-readable view of what is actually running: every
        # capability states its mode plus the setting it was resolved from, so a
        # caller never has to guess whether a live provider or the deterministic
        # fallback produced a number.
        "graph": {
            "nodes": topology["nodes"],
            "node_count": len(topology["nodes"]),
            "edges": topology["edges"],
            "conditional_edges": conditional,
            "interrupt": topology["interrupt"],
            "evidence": "app.ai.orchestration.graph.graph_topology",
        },
        "checkpointer": {
            "backend": topology["checkpointer"],
            "setting": settings.agent_checkpoint_backend,
            "durable_carrier": "ai_tasks.checkpoint",
            "source": "settings.agent_checkpoint_backend",
        },
        "provider": provider["provider"],
        # Every capability states its runtime mode AND the setting it was derived
        # from (settings.runtime_mode), so a caller never has to guess whether a
        # live provider or a labelled fallback produced the number.
        "runtime_mode": dict(settings.runtime_mode),
        "provider_modes": {
            key: {
                "mode": (
                    provider["provider"]["mode"] if key == "llm" else settings.runtime_mode[key]
                ),
                "live": (
                    bool(provider["provider"]["live"])
                    if key == "llm"
                    else settings.runtime_mode[key] == "live"
                ),
                "source": f"settings.runtime_mode[{key}]",
            }
            for key in settings.runtime_mode
        },
        "configured_provider": provider["configured_provider"],
        "vision_provider": provider["vision_provider"],
        "deterministic": provider["deterministic"],
        "retry_policy": {
            "agent_max_retries": settings.agent_max_retries,
            "agent_timeout_seconds": settings.agent_timeout_seconds,
            "timeout_behaviour": "remaining agents are skipped and the task returns a partial result",
        },
        "database": "ok" if healthcheck() else "unreachable",
        "counts": {
            "tasks": _count(db, AiTask),
            "executions": _count(db, AgentExecution),
            "tool_invocations": _count(db, ToolInvocation),
            "pending_approvals": _count(db, HumanApproval, HumanApproval.status == APPROVAL_PENDING),
        },
        "agents": len(AGENT_NAMES),
    }
