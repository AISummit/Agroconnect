"""AI orchestration API: tasks, traces, approvals, command centre and health.

Every endpoint is a thin shell over :mod:`app.ai.orchestration.service`; the
LangGraph run itself lives in :mod:`app.ai.orchestration.graph`. Authorisation:

* ``ai:run``     start a task
* ``ai:read``    read tasks / traces / registry / health (own tasks unless ``ai:observe``)
* ``ai:approve`` decide an approval (role/ownership is re-checked in the service)
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.ai.orchestration import service as ai_service
from app.core.db import get_db
from app.core.deps import client_meta, require_permissions
from app.core.pagination import PageParams, page_meta
from app.models import AiTask, HumanApproval, User
from app.schemas.ai_orchestration import (
    AiTaskCreate,
    ApprovalDecisionRequest,
    FeedbackRequest,
    InstructionRequest,
    TaskActionRequest,
)
from app.services import audit

router = APIRouter()


# --------------------------------------------------------------------------- #
# Tasks
# --------------------------------------------------------------------------- #
@router.post("/tasks", status_code=201, summary="Run the LangGraph orchestration for a message")
def create_task(
    payload: AiTaskCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("ai:run")),
    meta=Depends(client_meta),
):
    task = ai_service.create_task(
        db,
        user=user,
        message=payload.message,
        channel=payload.channel,
        intent_hint=payload.intent,
        context=payload.context,
        instructions=payload.instructions,
    )
    audit.record(db, action="ai.task.created", entity_type="ai_task", entity_id=task.id, actor=user,
                 after={"intent": task.intent, "status": task.status, "channel": task.channel},
                 ip_address=meta.ip, request_id=meta.request_id, user_agent=meta.user_agent)
    db.commit()
    db.refresh(task)
    return ai_service.task_payload(db, task)


@router.get("/tasks", summary="List AI tasks (own tasks, or all with ai:observe)")
def list_tasks(
    status: str | None = Query(default=None),
    intent: str | None = Query(default=None),
    mine: bool | None = Query(default=None),
    params: PageParams = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("ai:read")),
):
    return ai_service.list_tasks(db, user=user, params=params, status=status, intent=intent, mine=mine)


@router.get("/tasks/{task_id}", summary="AI task detail (plan, result, approvals, checkpoint)")
def get_task(
    task_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("ai:read")),
):
    task = ai_service.get_task(db, task_id, user=user)
    return ai_service.task_payload(db, task)


@router.get("/tasks/{task_id}/executions", summary="Agent executions with their tool invocations")
def task_executions(
    task_id: str,
    params: PageParams = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("ai:read")),
):
    task = ai_service.get_task(db, task_id, user=user)
    executions = ai_service.executions_for_task(db, task)
    total = len(executions)
    window = executions[params.offset: params.offset + params.per_page]
    return {
        "items": window,
        "meta": page_meta(total, params).model_dump(),
        "task_id": task.task_id,
    }


@router.get("/tasks/{task_id}/trace", summary="Ordered orchestration trace (nodes, tools, decisions)")
def task_trace(
    task_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("ai:read")),
):
    task = ai_service.get_task(db, task_id, user=user)
    return ai_service.trace_for_task(db, task)


@router.get("/tasks/{task_id}/approvals", summary="Approvals raised by this task")
def task_approvals(
    task_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("ai:read")),
):
    task = ai_service.get_task(db, task_id, user=user)
    return {"items": ai_service.approvals_for_task(db, task), "task_id": task.task_id}


@router.post("/tasks/{task_id}/pause", summary="Pause a running or awaiting-approval task")
def pause_task(
    task_id: str,
    payload: TaskActionRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("ai:run")),
):
    task = ai_service.get_task(db, task_id, user=user)
    task = ai_service.pause_task(db, task, actor=user, reason=(payload.reason if payload else None))
    return ai_service.task_payload(db, task, include_result=False)


@router.post("/tasks/{task_id}/resume", summary="Resume a paused task")
def resume_task(
    task_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("ai:run")),
):
    task = ai_service.get_task(db, task_id, user=user)
    task = ai_service.resume_task(db, task, actor=user)
    return ai_service.task_payload(db, task, include_result=False)


@router.post("/tasks/{task_id}/cancel", summary="Cancel a task")
def cancel_task(
    task_id: str,
    payload: TaskActionRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("ai:run")),
):
    task = ai_service.get_task(db, task_id, user=user)
    task = ai_service.cancel_task(db, task, actor=user, reason=(payload.reason if payload else None))
    return ai_service.task_payload(db, task, include_result=False)


@router.post("/tasks/{task_id}/retry", summary="Re-run the orchestrator for a failed/cancelled task")
def retry_task(
    task_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("ai:run")),
):
    task = ai_service.get_task(db, task_id, user=user)
    task = ai_service.retry_task(db, task, user=user)
    return ai_service.task_payload(db, task)


@router.post("/tasks/{task_id}/instructions", summary="Add an instruction to a task")
def add_instruction(
    task_id: str,
    payload: InstructionRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("ai:run")),
):
    task = ai_service.get_task(db, task_id, user=user)
    task = ai_service.add_instruction(db, task, actor=user, instruction=payload.instruction)
    return ai_service.task_payload(db, task, include_result=False)


@router.post("/tasks/{task_id}/feedback", summary="Report an incorrect AI result")
def task_feedback(
    task_id: str,
    payload: FeedbackRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("ai:read")),
):
    task = ai_service.get_task(db, task_id, user=user)
    task = ai_service.record_feedback(
        db, task, actor=user, correct=payload.correct, rating=payload.rating,
        comment=payload.comment, expected=payload.expected,
    )
    return ai_service.task_payload(db, task, include_result=False)


# --------------------------------------------------------------------------- #
# Approvals
# --------------------------------------------------------------------------- #
@router.get("/approvals", summary="Pending approvals for the current user (staff see all)")
def list_approvals(
    params: PageParams = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("ai:approve")),
):
    return ai_service.pending_approvals(db, user, params)


@router.post("/approvals/{approval_id}/decision",
             summary="Approve / reject / modify / escalate / pause a proposal")
def decide_approval(
    approval_id: str,
    payload: ApprovalDecisionRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("ai:approve")),
    meta=Depends(client_meta),
):
    approval = db.get(HumanApproval, approval_id)
    if approval is None:
        from app.core.errors import NotFoundError

        raise NotFoundError(f"Approval '{approval_id}' not found", code="approval_not_found")
    result = ai_service.decide(
        db,
        approval=approval,
        actor=user,
        decision=payload.decision,
        note=payload.note,
        modifications=payload.modifications,
    )
    audit.record(db, action="ai.approval.decided", entity_type="human_approval",
                 entity_id=approval.id, actor=user,
                 after={"decision": payload.decision, "replayed": result.get("replayed"),
                        "orders": [order["id"] for order in result.get("orders") or []]},
                 ip_address=meta.ip, request_id=meta.request_id, user_agent=meta.user_agent)
    db.commit()
    return result


# --------------------------------------------------------------------------- #
# Observability
# --------------------------------------------------------------------------- #
@router.get("/command-centre", summary="Live agent command centre payload")
def command_centre(
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("ai:read")),
):
    return ai_service.command_centre(db, user=user)


@router.get("/agents", summary="Agent registry with responsibilities and last run status")
def agents_registry(
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("ai:read")),
):
    return {
        "items": ai_service.agent_registry(db),
        "count": len(ai_service.agent_registry(db)),
        "provider": ai_service.get_provider().meta().as_dict(),
    }


@router.get("/health", summary="Orchestrator, provider and checkpoint modes")
def ai_health(
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("ai:read")),
):
    return ai_service.health(db)
