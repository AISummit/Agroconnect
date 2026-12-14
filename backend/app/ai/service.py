"""AI orchestration service: task lifecycle, graph execution and approvals.

``run_orchestrated_task`` is the single entry point every channel uses (the
WhatsApp owner imports it too). It creates the ``AiTask`` row, runs the compiled
LangGraph graph over real database rows, persists ``AgentExecution`` /
``ToolInvocation`` / ``HumanApproval`` rows, publishes realtime events and
returns the finished task.

``decide_approval`` turns a human decision into an order. The order creation is
delegated to ``app.services.orders.create_order_from_approval`` (owner B) via a
defensive lazy import; when that module is unavailable the orchestrator applies
the same documented rules itself (atomic reservation, platform fee) so the
approval → order path never silently drops a decision. Both paths are
idempotent: one approval creates at most one order.
"""
from __future__ import annotations

import importlib
import inspect
import logging
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.ai import checkpointing as checkpoints, telemetry as observability
from app.ai._state import AgentState, json_safe, new_state, normalize_intent
from app.ai.pipeline import Runtime, build_graph, graph_topology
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
    CURRENCY,
    LISTING_PARTIALLY_RESERVED,
    LISTING_RESERVED,
    LISTING_SELLABLE,
    ORDER_RESERVED,
    PLATFORM_FEE_RATE,
)
from app.core.config import settings
from app.core.errors import ConflictError, NotFoundError, ValidationFailed
from app.models import (
    AgentExecution,
    AiTask,
    HumanApproval,
    Order,
    OrderItem,
    ProduceListing,
    Reservation,
    User,
    utcnow,
)
from app.services import audit
from app.services import units as unit_service
from app.services.ids import business_reference
from app.services.notifications import notify

log = logging.getLogger("agroconnect.ai.orchestrator")

GRAPH_RECURSION_LIMIT = 64
DECISIONS = {
    "approve": APPROVAL_APPROVED,
    "reject": APPROVAL_REJECTED,
    "modify": APPROVAL_MODIFIED,
    "escalate": APPROVAL_ESCALATED,
    "pause": APPROVAL_PAUSED,
}
ORDER_OVERRIDE_FIELDS = {
    "quantity", "unit_price", "quantity_kg", "unit", "delivery_address",
    "required_by", "logistics_cost", "notes",
}


# --------------------------------------------------------------------------- #
# task lookup and serialisation
# --------------------------------------------------------------------------- #
def get_task(db: Session, identifier: str) -> AiTask:
    task = db.get(AiTask, identifier)
    if task is None:
        task = db.execute(select(AiTask).where(AiTask.task_id == identifier)).scalar_one_or_none()
    if task is None:
        raise NotFoundError("AI task not found", code="ai_task_not_found",
                            details={"task_id": identifier})
    return task


def get_approval(db: Session, identifier: str) -> HumanApproval:
    approval = db.get(HumanApproval, identifier)
    if approval is None:
        approval = db.execute(
            select(HumanApproval).where(HumanApproval.task_id == identifier)
        ).scalars().first()
    if approval is None:
        raise NotFoundError("Approval not found", code="approval_not_found",
                            details={"approval_id": identifier})
    return approval


def task_payload(db: Session, task: AiTask, *, include_children: bool = False) -> dict[str, Any]:
    executions = db.execute(
        select(AgentExecution).where(AgentExecution.task_pk == task.id)
        .order_by(AgentExecution.step_index.asc(), AgentExecution.started_at.asc())
    ).scalars().all()
    approvals = db.execute(
        select(HumanApproval).where(HumanApproval.task_pk == task.id)
        .order_by(HumanApproval.created_at.desc())
    ).scalars().all()
    payload: dict[str, Any] = {
        "id": task.id,
        "task_id": task.task_id,
        "user_id": task.user_id,
        "conversation_id": task.conversation_id,
        "intent": task.intent,
        "channel": task.channel,
        "status": task.status,
        "request": task.request or {},
        "plan": task.plan or {},
        "result": task.result or {},
        "error": task.error,
        "approval_required": bool(task.approval_required),
        "approval_id": task.approval_id,
        "tokens_in": task.tokens_in,
        "tokens_out": task.tokens_out,
        "cost_usd": task.cost_usd,
        "duration_ms": task.duration_ms,
        "checkpoint": {
            "last_node": (task.checkpoint or {}).get("last_node"),
            "cursor": (task.checkpoint or {}).get("cursor"),
            "status": (task.checkpoint or {}).get("status"),
            "updated_at": (task.checkpoint or {}).get("updated_at"),
            "history": (task.checkpoint or {}).get("history") or [],
        },
        "parent_task_id": task.parent_task_id,
        "is_demo": bool(task.is_demo),
        "started_at": task.started_at.isoformat() if task.started_at else None,
        "finished_at": task.finished_at.isoformat() if task.finished_at else None,
        "created_at": task.created_at.isoformat() if task.created_at else None,
        "execution_count": len(executions),
        "pending_approvals": sum(1 for approval in approvals if approval.status == APPROVAL_PENDING),
    }
    if include_children:
        payload["executions"] = [execution_payload(db, row) for row in executions]
        payload["approvals"] = [approval_payload(row) for row in approvals]
    return payload


def execution_payload(db: Session, execution: AgentExecution) -> dict[str, Any]:
    from app.models import ToolInvocation

    invocations = db.execute(
        select(ToolInvocation).where(ToolInvocation.agent_execution_id == execution.id)
        .order_by(ToolInvocation.created_at.asc())
    ).scalars().all()
    return {
        "id": execution.id,
        "task_id": execution.task_id,
        "agent_name": execution.agent_name,
        "step_index": execution.step_index,
        "status": execution.status,
        "input": execution.input or {},
        "output": execution.output or {},
        "tool_calls": [
            {
                "id": invocation.id,
                "tool_name": invocation.tool_name,
                "arguments": invocation.arguments or {},
                "result": invocation.result or {},
                "status": invocation.status,
                "duration_ms": invocation.duration_ms,
                "error": invocation.error,
            }
            for invocation in invocations
        ],
        "tool_call_count": len(invocations),
        "duration_ms": execution.duration_ms,
        "retries": execution.retries,
        "error": execution.error,
        "tokens_in": execution.tokens_in,
        "tokens_out": execution.tokens_out,
        "cost_usd": execution.cost_usd,
        "started_at": execution.started_at.isoformat() if execution.started_at else None,
        "finished_at": execution.finished_at.isoformat() if execution.finished_at else None,
    }


def approval_payload(approval: HumanApproval) -> dict[str, Any]:
    return {
        "id": approval.id,
        "task_pk": approval.task_pk,
        "task_id": approval.task_id,
        "kind": approval.kind,
        "title": approval.title,
        "summary": approval.summary,
        "proposed_action": approval.proposed_action or {},
        "alternatives": approval.alternatives or [],
        "status": approval.status,
        "required_roles": approval.required_roles or [],
        "requested_by": approval.requested_by,
        "decided_by": approval.decided_by,
        "decided_at": approval.decided_at.isoformat() if approval.decided_at else None,
        "decision_note": approval.decision_note,
        "modifications": approval.modifications or {},
        "expires_at": approval.expires_at.isoformat() if approval.expires_at else None,
        "created_at": approval.created_at.isoformat() if approval.created_at else None,
    }


def can_decide(approval: HumanApproval, user: User) -> bool:
    if user.role == "admin":
        return True
    required = approval.required_roles or []
    return (not required) or (user.role in required)


# --------------------------------------------------------------------------- #
# execution
# --------------------------------------------------------------------------- #
def _invoke_graph(db: Session, task: AiTask, state: AgentState, *, user: User | None,
                  step_offset: int = 0) -> AiTask:
    runtime = Runtime(db=db, task=task, user=user, step_counter=step_offset)
    graph = build_graph(runtime)
    try:
        graph.invoke(state, {"recursion_limit": GRAPH_RECURSION_LIMIT})
    except Exception as exc:  # the graph failed outside a node: persist it honestly
        log.exception("graph execution failed for task %s", task.task_id)
        try:
            db.rollback()
        except Exception:  # pragma: no cover
            pass
        task = db.get(AiTask, task.id) or task
        task.status = AI_FAILED
        task.error = f"graph_error: {type(exc).__name__}: {exc}"[:2000]
        task.finished_at = utcnow()
        result = dict(task.result or {})
        result.update({
            "task_id": task.task_id,
            "status": AI_FAILED,
            "errors": [*(result.get("errors") or []),
                       {"agent": "graph", "error": str(exc), "at": utcnow().isoformat()}],
        })
        task.result = json_safe(result)
        checkpoints.mark(db, task, AI_FAILED)
        db.commit()
        observability.publish("task.failed", task=task, payload={"error": str(exc)})
        return task
    db.refresh(task)
    return task


def run_orchestrated_task(
    db: Session,
    *,
    user: User | None,
    message: str,
    channel: str = "web",
    intent: str | None = None,
    context: dict[str, Any] | None = None,
    is_demo: bool = False,
) -> AiTask:
    """Run one orchestrated task end-to-end and return the persisted ``AiTask``."""
    if not message or not str(message).strip():
        raise ValidationFailed("A task message is required", code="message_required")
    context = dict(context or {})

    task = AiTask(
        task_id=business_reference("ai_task"),
        user_id=user.id if user else None,
        conversation_id=context.get("conversation_id"),
        intent=normalize_intent(intent) if intent else "general",
        channel=channel,
        status=AI_PENDING,
        request={
            "message": message,
            "channel": channel,
            "intent": intent,
            "context": json_safe(context),
            "instructions": [],
            "is_demo": is_demo,
        },
        plan={},
        result={},
        approval_required=False,
        is_demo=is_demo,
        started_at=utcnow(),
        checkpoint={"version": 1, "status": AI_PENDING, "history": [], "state": {}},
    )
    db.add(task)
    db.flush()
    audit.record(db, action="ai.task.created", entity_type="ai_task", entity_id=task.id,
                 actor=user, after={"task_id": task.task_id, "intent": task.intent,
                                    "channel": channel, "message": message[:500]})
    db.commit()  # durable before the graph starts
    observability.publish("task.queued", task=task, payload={"channel": channel, "intent": task.intent})

    state = new_state(
        task_id=task.task_id,
        task_pk=task.id,
        user_id=user.id if user else None,
        user_role=user.role if user else "",
        user_name=user.full_name if user else "",
        channel=channel,
        message=message,
        intent=intent,
        context=context,
        is_demo=is_demo,
    )
    return _invoke_graph(db, task, state, user=user)


def resume_task(db: Session, identifier: str, *, user: User | None = None,
                actor: User | None = None) -> AiTask:
    task = get_task(db, identifier)
    if task.status in {AI_AWAITING_APPROVAL}:
        raise ConflictError(
            "This task is waiting for an approval decision; decide it or reject it before resuming",
            code="approval_pending",
            details={"approval_id": task.approval_id},
        )
    if task.status in {AI_COMPLETED, AI_CANCELLED}:
        raise ConflictError(f"Task is already {task.status}", code="task_not_resumable",
                            details={"status": task.status})
    if not checkpoints.has_resumable_checkpoint(task):
        raise ConflictError("Task has no resumable checkpoint", code="no_checkpoint")
    state = checkpoints.restore(task)
    task.status = AI_RUNNING
    task.error = None
    task.finished_at = None
    checkpoints.mark(db, task, AI_RUNNING, node=(task.checkpoint or {}).get("last_node"))
    audit.record(db, action="ai.task.resumed", entity_type="ai_task", entity_id=task.id,
                 actor=actor or user,
                 after={"cursor": state.get("cursor"), "last_node": (task.checkpoint or {}).get("last_node")})
    db.commit()
    observability.publish("task.resumed", task=task,
                          payload={"cursor": state.get("cursor")})
    return _invoke_graph(db, task, state, user=user, step_offset=int(state.get("step_index") or 0))


def pause_task(db: Session, identifier: str, *, reason: str | None = None,
               actor: User | None = None) -> AiTask:
    task = get_task(db, identifier)
    if task.status in {AI_COMPLETED, AI_CANCELLED, AI_REJECTED}:
        raise ConflictError(f"Task is already {task.status}", code="task_not_pausable",
                            details={"status": task.status})
    task.status = AI_PAUSED
    result = dict(task.result or {})
    result["pause_reason"] = reason
    result["status"] = AI_PAUSED
    task.result = json_safe(result)
    checkpoints.mark(db, task, AI_PAUSED)
    audit.record(db, action="ai.task.paused", entity_type="ai_task", entity_id=task.id,
                 actor=actor, after={"reason": reason})
    db.commit()
    observability.publish("task.paused", task=task, payload={"reason": reason})
    return task


def cancel_task(db: Session, identifier: str, *, reason: str | None = None,
                actor: User | None = None) -> AiTask:
    task = get_task(db, identifier)
    if task.status in {AI_COMPLETED, AI_CANCELLED}:
        raise ConflictError(f"Task is already {task.status}", code="task_not_cancellable",
                            details={"status": task.status})
    task.status = AI_CANCELLED
    result = dict(task.result or {})
    result["cancel_reason"] = reason
    result["status"] = AI_CANCELLED
    task.result = json_safe(result)
    task.finished_at = task.finished_at or utcnow()
    checkpoints.mark(db, task, AI_CANCELLED)
    # supersede pending approvals so nothing can be approved after cancellation
    db.execute(
        update(HumanApproval)
        .where(HumanApproval.task_pk == task.id, HumanApproval.status == APPROVAL_PENDING)
        .values(status=APPROVAL_ESCALATED, decision_note=f"task cancelled: {reason or 'no reason given'}")
    )
    audit.record(db, action="ai.task.cancelled", entity_type="ai_task", entity_id=task.id,
                 actor=actor, after={"reason": reason})
    db.commit()
    observability.publish("task.cancelled", task=task, payload={"reason": reason})
    return task


def retry_task(db: Session, identifier: str, *, user: User | None = None,
               actor: User | None = None, reason: str | None = None) -> AiTask:
    task = get_task(db, identifier)
    if task.status in {AI_RUNNING}:
        raise ConflictError("Task is still running", code="task_running")
    max_step = int(db.execute(
        select(func.coalesce(func.max(AgentExecution.step_index), -1))
        .where(AgentExecution.task_pk == task.id)
    ).scalar() or -1) + 1
    # supersede any pending approval from the previous attempt
    db.execute(
        update(HumanApproval)
        .where(HumanApproval.task_pk == task.id, HumanApproval.status == APPROVAL_PENDING)
        .values(status=APPROVAL_PAUSED, decision_note=f"superseded by retry: {reason or 'no reason given'}")
    )
    task.status = AI_RUNNING
    task.error = None
    task.result = {}
    task.approval_required = False
    task.approval_id = None
    task.finished_at = None
    task.checkpoint = {"version": 1, "status": AI_RUNNING, "history": [], "state": {}}
    audit.record(db, action="ai.task.retried", entity_type="ai_task", entity_id=task.id,
                 actor=actor or user, after={"reason": reason, "step_offset": max_step})
    db.commit()
    observability.publish("task.retried", task=task, payload={"step_offset": max_step})
    request = task.request or {}
    state = new_state(
        task_id=task.task_id,
        task_pk=task.id,
        user_id=task.user_id,
        user_role=(user.role if user else ""),
        user_name=(user.full_name if user else ""),
        channel=task.channel,
        message=request.get("message", ""),
        intent=task.intent if task.intent != "general" else request.get("intent"),
        context=request.get("context") or {},
        instructions=[item.get("instruction") for item in (request.get("instructions") or [])
                      if isinstance(item, dict)],
        is_demo=bool(task.is_demo),
    )
    state["step_index"] = max_step
    return _invoke_graph(db, task, state, user=user, step_offset=max_step)


def add_instruction(db: Session, identifier: str, instruction: str, *,
                    actor: User | None = None) -> AiTask:
    if not instruction or not instruction.strip():
        raise ValidationFailed("instruction is required", code="instruction_required")
    task = get_task(db, identifier)
    request = dict(task.request or {})
    entries = list(request.get("instructions") or [])
    entries.append({"instruction": instruction.strip(), "by": actor.id if actor else None,
                    "at": utcnow().isoformat()})
    request["instructions"] = entries
    task.request = request
    checkpoint = dict(task.checkpoint or {})
    checkpoint["instructions"] = entries
    task.checkpoint = checkpoint
    audit.record(db, action="ai.task.instruction.added", entity_type="ai_task", entity_id=task.id,
                 actor=actor, after={"instruction": instruction.strip()})
    db.commit()
    observability.publish("task.instruction", task=task,
                          payload={"instruction": instruction.strip(),
                                   "applies_on": "next resume/retry" if task.status in {AI_PAUSED, AI_FAILED}
                                   else "next agent step"})
    return task


def record_feedback(
    db: Session,
    identifier: str,
    *,
    rating: int | None = None,
    comment: str | None = None,
    reported_incorrect: bool = False,
    execution_id: str | None = None,
    actor: User | None = None,
) -> AiTask:
    task = get_task(db, identifier)
    result = dict(task.result or {})
    feedback = list(result.get("feedback") or [])
    feedback.append({
        "rating": rating,
        "comment": comment,
        "reported_incorrect": bool(reported_incorrect),
        "execution_id": execution_id,
        "by": actor.id if actor else None,
        "at": utcnow().isoformat(),
    })
    result["feedback"] = feedback
    task.result = json_safe(result)
    audit.record(db, action="ai.task.feedback", entity_type="ai_task", entity_id=task.id,
                 actor=actor, after=feedback[-1])
    db.commit()
    observability.publish("task.feedback", task=task, payload=feedback[-1])
    return task


# --------------------------------------------------------------------------- #
# approvals → orders
# --------------------------------------------------------------------------- #
def _resolve_order_fields(approval: HumanApproval, overrides: dict[str, Any]) -> dict[str, Any]:
    proposed = dict(approval.proposed_action or {})
    unknown = set(overrides) - ORDER_OVERRIDE_FIELDS
    if unknown:
        raise ValidationFailed(
            f"Unsupported modification(s): {', '.join(sorted(unknown))}",
            code="invalid_modification",
            details={"allowed": sorted(ORDER_OVERRIDE_FIELDS)},
        )
    proposed.update(overrides)
    required = ("listing_id", "buyer_id", "quantity", "unit_price")
    missing = [field for field in required if proposed.get(field) in (None, "")]
    if missing:
        raise ValidationFailed(
            f"Approval is missing order field(s): {', '.join(missing)}",
            code="approval_incomplete", details={"missing": missing},
        )
    if float(proposed["quantity"]) <= 0:
        raise ValidationFailed("quantity must be greater than zero", code="invalid_quantity")
    if float(proposed["unit_price"]) <= 0:
        raise ValidationFailed("unit_price must be greater than zero", code="invalid_price")
    return proposed


def _existing_order(db: Session, approval: HumanApproval) -> Order | None:
    return db.execute(
        select(Order).where(Order.approval_id == approval.id)
    ).scalars().first()


def _call_orders_service(db: Session, approval: HumanApproval, actor: User,
                         overrides: dict[str, Any]) -> Order | None:
    """Delegate to owner B's ``app.services.orders.create_order_from_approval``."""
    try:
        module = importlib.import_module("app.services.orders")
    except Exception:
        return None
    function = getattr(module, "create_order_from_approval", None)
    if function is None:
        return None
    try:
        signature = inspect.signature(function)
    except (TypeError, ValueError):  # pragma: no cover - builtins
        signature = None
    candidate_kwargs = [
        {"db": db, "approval": approval, "actor": actor, "overrides": overrides},
        {"db": db, "approval": approval, "actor": actor, "modifications": overrides},
        {"db": db, "approval": approval, "user": actor, "overrides": overrides},
        {"db": db, "approval": approval, "actor": actor},
        {"db": db, "approval": approval},
    ]
    for kwargs in candidate_kwargs:
        if signature is not None:
            accepts_kwargs = any(p.kind == p.VAR_KEYWORD for p in signature.parameters.values())
            if not accepts_kwargs:
                kwargs = {k: v for k, v in kwargs.items() if k in signature.parameters}
                if "db" not in kwargs and "approval" not in kwargs:
                    continue
        try:
            result = function(**kwargs)
        except TypeError as exc:
            if "unexpected keyword" in str(exc) or "required positional" in str(exc):
                continue
            raise
        if isinstance(result, tuple) and result and isinstance(result[0], Order):
            return result[0]
        if isinstance(result, Order):
            return result
        if isinstance(result, dict):
            order_id = result.get("id") or result.get("order_id")
            if order_id:
                order = db.get(Order, order_id)
                if order is not None:
                    return order
        return _existing_order(db, approval)
    return None


def _fallback_order(db: Session, approval: HumanApproval, actor: User,
                    fields: dict[str, Any]) -> Order:
    """Documented fallback order creation with atomic inventory reservation."""
    listing = db.get(ProduceListing, fields["listing_id"])
    if listing is None:
        raise NotFoundError("Listing for this approval no longer exists", code="listing_not_found")
    unit = fields.get("unit") or listing.unit or "kg"
    quantity = float(fields["quantity"])
    factor, factor_source = unit_service.kg_per_unit(db, unit, listing.crop_id, listing.crop_name)
    quantity_kg = fields.get("quantity_kg")
    quantity_kg = float(quantity_kg) if quantity_kg not in (None, "") else round(quantity * factor, 3)
    if quantity_kg <= 0:
        raise ValidationFailed("quantity_kg must be greater than zero", code="invalid_quantity")

    # atomic conditional reservation: never read-modify-write
    statement = (
        update(ProduceListing)
        .where(
            ProduceListing.id == listing.id,
            ProduceListing.quantity_reserved + quantity <= ProduceListing.quantity,
            ProduceListing.status.in_(LISTING_SELLABLE),
        )
        .values(quantity_reserved=ProduceListing.quantity_reserved + quantity)
    )
    result = db.execute(statement)
    if result.rowcount != 1:
        db.refresh(listing)
        raise ConflictError(
            "The requested quantity is no longer available on this listing",
            code="insufficient_stock",
            details={
                "listing_id": listing.id,
                "requested": quantity,
                "quantity": float(listing.quantity or 0),
                "quantity_reserved": float(listing.quantity_reserved or 0),
            },
        )
    db.refresh(listing)
    listing.status = (
        LISTING_RESERVED if float(listing.quantity_reserved or 0) >= float(listing.quantity or 0)
        else LISTING_PARTIALLY_RESERVED
    )

    unit_price = float(fields["unit_price"])
    subtotal = round(quantity * unit_price, 2)
    logistics_cost = float(fields.get("logistics_cost") or 0.0)
    platform_fee = round(subtotal * PLATFORM_FEE_RATE, 2)
    total = round(subtotal + logistics_cost + platform_fee, 2)
    required_by = fields.get("required_by")
    if isinstance(required_by, str):
        try:
            required_by = date.fromisoformat(required_by)
        except ValueError:
            required_by = None

    order = Order(
        order_number=business_reference("order"),
        listing_id=listing.id,
        demand_id=fields.get("demand_id"),
        buyer_id=fields["buyer_id"],
        farmer_id=listing.farmer_id,
        crop_id=listing.crop_id,
        crop_name=listing.crop_name,
        quantity=quantity,
        unit=unit,
        quantity_kg=quantity_kg,
        unit_price=unit_price,
        subtotal=subtotal,
        logistics_fee=logistics_cost,
        platform_fee=platform_fee,
        total_amount=total,
        currency=listing.currency or CURRENCY,
        status=ORDER_RESERVED,
        payment_status="unpaid",
        delivery_address=fields.get("delivery_address") or (approval.proposed_action or {}).get("delivery_address"),
        required_by=required_by,
        idempotency_key=f"approval:{approval.id}",
        is_demo=bool(listing.is_demo),
        approval_id=approval.id,
        reserved_at=utcnow(),
        meta={
            "source": "ai_approval",
            "orders_service": "fallback (app.services.orders unavailable)",
            "approval_id": approval.id,
            "ai_task_id": approval.task_id,
            "unit_factor_source": factor_source,
            "price_basis": fields.get("price_basis"),
            "platform_fee_rate": PLATFORM_FEE_RATE,
        },
    )
    db.add(order)
    db.flush()
    db.add(OrderItem(
        order_id=order.id, listing_id=listing.id, crop_id=listing.crop_id,
        crop_name=listing.crop_name, quantity=quantity, unit=unit,
        unit_price=unit_price, line_total=subtotal, quality_grade=listing.quality_grade,
    ))
    db.add(Reservation(
        listing_id=listing.id, demand_id=fields.get("demand_id"), order_id=order.id,
        quantity=quantity, quantity_kg=quantity_kg, status="active",
    ))
    db.flush()
    audit.record(db, action="order.created_from_approval", entity_type="order", entity_id=order.id,
                 actor=actor, after=audit.snapshot(order),
                 request_id=None)
    return order


def decide_approval(
    db: Session,
    approval: HumanApproval,
    actor: User,
    decision: str,
    note: str | None = None,
    modifications: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Apply a human decision; approving/modifying creates exactly one order."""
    if decision not in DECISIONS:
        raise ValidationFailed(f"Unknown decision '{decision}'", code="invalid_decision",
                               details={"allowed": sorted(DECISIONS)})
    task = db.get(AiTask, approval.task_pk)
    if task is None:  # pragma: no cover - FK guarantees the task
        raise NotFoundError("Task for this approval no longer exists", code="ai_task_not_found")
    overrides = dict(modifications or {})

    if approval.status != APPROVAL_PENDING:
        order = _existing_order(db, approval)
        return {
            "approval": approval_payload(approval),
            "task": task_payload(db, task),
            "order": _order_payload(order) if order else None,
            "order_service": (order.meta or {}).get("orders_service", "existing") if order else "none",
            "applied_modifications": (approval.modifications or {}).get("applied", {}),
            "decision": approval.status,
            "idempotent": True,
            "note": "Approval was already decided; no second order was created.",
        }

    order: Order | None = None
    order_service = "none"
    if decision in {"approve", "modify"}:
        fields = _resolve_order_fields(approval, overrides)
        listing = db.get(ProduceListing, fields["listing_id"])
        if listing is None:
            raise NotFoundError("Listing for this approval no longer exists", code="listing_not_found")
        if decision == "modify":
            required = float(fields["quantity"])
            available = float(listing.quantity or 0) - float(listing.quantity_reserved or 0)
            if required > available:
                raise ConflictError(
                    "The modified quantity exceeds the unreserved stock",
                    code="insufficient_stock",
                    details={"requested": required, "available": round(available, 3)},
                )
        existing = _existing_order(db, approval)
        if existing is not None:
            order = existing
            order_service = (existing.meta or {}).get("orders_service", "existing")
        else:
            if overrides:
                # ---- the orders owner reads modifications off the approval row
                approval.modifications = json_safe({"applied": overrides, "decided": decision})
                db.flush()
            try:
                order = _call_orders_service(db, approval, actor, overrides)
            except (TypeError, ValueError) as exc:
                # A defensively imported owner module may not be ready for every
                # row shape; fall back to the documented local order builder.
                log.warning("orders bridge failed (%s); using orchestrator fallback", exc)
                order = None
            if order is not None:
                order_service = "app.services.orders"
                if not order.approval_id:
                    order.approval_id = approval.id
            else:
                order = _fallback_order(db, approval, actor, fields)
                order_service = "orchestrator_fallback"

    approval.status = DECISIONS[decision]
    approval.decided_by = actor.id
    approval.decided_at = utcnow()
    approval.decision_note = note
    approval.modifications = json_safe({"applied": overrides, "decided": decision})
    if decision == "approve":
        task.status = AI_COMPLETED
        task.finished_at = utcnow()
    elif decision == "modify":
        task.status = AI_COMPLETED
        task.finished_at = utcnow()
    elif decision == "reject":
        task.status = AI_REJECTED
        task.finished_at = utcnow()
    elif decision == "pause":
        task.status = AI_PAUSED
    elif decision == "escalate":
        task.status = AI_AWAITING_APPROVAL
    task.approval_required = decision in {"escalate"}
    result = dict(task.result or {})
    result["approval_decision"] = {
        "approval_id": approval.id,
        "decision": decision,
        "status": approval.status,
        "note": note,
        "modifications": json_safe(overrides),
        "order_service": order_service,
        "order": _order_payload(order) if order else None,
        "decided_by": actor.id,
        "decided_at": approval.decided_at.isoformat() if approval.decided_at else None,
    }
    result["status"] = task.status
    task.result = json_safe(result)
    checkpoints.mark(db, task, task.status, node="approval_decided")

    audit.record(db, action=f"ai.approval.{decision}", entity_type="human_approval",
                 entity_id=approval.id, actor=actor,
                 after={"decision": decision, "note": note, "modifications": overrides,
                        "order_id": order.id if order else None})
    if order is not None:
        title = f"Order {order.order_number} created from an approved AI proposal"
        body = (
            f"{order.quantity} {order.unit} of {order.crop_name} at {order.unit_price} "
            f"{order.currency}/{order.unit}; total {order.total_amount} {order.currency}."
        )
        try:
            notify(db, user=order.farmer_id, title=title, body=body, category="orders",
                   channels=("in_app", "whatsapp"), template="order.created.from_ai",
                   payload={"order_id": order.id, "approval_id": approval.id},
                   dedupe_key=f"order:{order.id}:created:farmer")
            notify(db, user=order.buyer_id, title=title, body=body, category="orders",
                   channels=("in_app",), template="order.created.from_ai",
                   payload={"order_id": order.id, "approval_id": approval.id},
                   dedupe_key=f"order:{order.id}:created:buyer")
        except Exception:  # pragma: no cover - notifications must not break the decision
            log.warning("approval notification failed", exc_info=True)
    db.commit()
    observability.publish(
        f"approval.{decision}", task=task,
        payload={"approval_id": approval.id, "order_id": order.id if order else None,
                 "order_service": order_service},
    )
    return {
        "approval": approval_payload(approval),
        "task": task_payload(db, task),
        "order": _order_payload(order) if order else None,
        "order_service": order_service,
        "applied_modifications": overrides,
        "decision": decision,
        "idempotent": False,
    }


def _order_payload(order: Order) -> dict[str, Any]:
    return {
        "id": order.id,
        "order_number": order.order_number,
        "status": order.status,
        "listing_id": order.listing_id,
        "demand_id": order.demand_id,
        "buyer_id": order.buyer_id,
        "farmer_id": order.farmer_id,
        "crop_name": order.crop_name,
        "quantity": float(order.quantity or 0),
        "unit": order.unit,
        "quantity_kg": float(order.quantity_kg or 0),
        "unit_price": float(order.unit_price or 0),
        "subtotal": float(order.subtotal or 0),
        "logistics_fee": float(order.logistics_fee or 0),
        "platform_fee": float(order.platform_fee or 0),
        "total_amount": float(order.total_amount or 0),
        "currency": order.currency,
        "approval_id": order.approval_id,
        "idempotency_key": order.idempotency_key,
    }


# --------------------------------------------------------------------------- #
# health
# --------------------------------------------------------------------------- #
def health(db: Session) -> dict[str, Any]:
    from app.ai.llm import provider_status

    open_approvals = int(db.execute(
        select(func.count()).select_from(HumanApproval).where(HumanApproval.status == APPROVAL_PENDING)
    ).scalar() or 0)
    agent_runs = int(db.execute(select(func.count()).select_from(AgentExecution)).scalar() or 0)
    return {
        "status": "ok",
        "orchestrator": "langgraph.StateGraph",
        "graph": graph_topology(),
        "provider": provider_status(),
        "retry_policy": {
            "agent_max_retries": settings.agent_max_retries,
            "agent_timeout_seconds": settings.agent_timeout_seconds,
            "timeout_enforcement": "post-hoc deadline check per attempt (in-process execution)",
        },
        "checkpoint_backend": settings.agent_checkpoint_backend,
        "counts": {"agent_executions": agent_runs, "pending_approvals": open_approvals},
        "orders_bridge": _orders_bridge_status(),
    }


def _orders_bridge_status() -> dict[str, Any]:
    try:
        module = importlib.import_module("app.services.orders")
    except Exception as exc:
        return {"available": False, "fallback": "orchestrator_fallback", "detail": str(exc)}
    return {
        "available": hasattr(module, "create_order_from_approval"),
        "function": "app.services.orders.create_order_from_approval",
        "fallback": "orchestrator_fallback",
    }
