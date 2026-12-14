"""Per-node checkpoints persisted inside ``AiTask.checkpoint``.

A checkpoint is a JSON snapshot of the typed agent state plus the plan cursor,
so a paused or crashed task can be resumed from the database alone — no live
graph, no LLM session, no in-memory objects.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.ai._state import AgentState, json_safe, new_state
from app.models import AiTask, utcnow

CHECKPOINT_VERSION = 1
MAX_HISTORY = 40


def save(db: Session, task: AiTask, state: AgentState, node_name: str, *, status: str | None = None) -> dict[str, Any]:
    """Persist the current state as the task checkpoint after a node ran."""
    checkpoint = dict(task.checkpoint or {})
    history = list(checkpoint.get("history") or [])
    history.append({"node": node_name, "at": utcnow().isoformat()})
    checkpoint.update({
        "version": CHECKPOINT_VERSION,
        "last_node": node_name,
        "cursor": int(state.get("cursor") or 0),
        "plan": json_safe(state.get("plan") or {}),
        "status": status or state.get("status") or "running",
        "state": json_safe(dict(state)),
        "history": history[-MAX_HISTORY:],
        "updated_at": utcnow().isoformat(),
    })
    task.checkpoint = checkpoint  # reassign so SQLAlchemy sees the JSON change
    db.flush()
    return checkpoint


def load(task: AiTask) -> dict[str, Any]:
    return dict(task.checkpoint or {})


def restore(task: AiTask) -> AgentState:
    """Rebuild the typed state from a checkpoint (empty when there is none)."""
    checkpoint = load(task)
    stored = checkpoint.get("state") or {}
    state: AgentState = new_state(
        task_id=task.task_id,
        task_pk=task.id,
        user_id=task.user_id,
        user_role=stored.get("user_role", ""),
        user_name=stored.get("user_name", ""),
        channel=task.channel,
        message=(task.request or {}).get("message", ""),
        intent=task.intent,
        context=(task.request or {}).get("context") or {},
        instructions=(task.request or {}).get("instructions") or [],
        is_demo=bool(task.is_demo),
    )
    for key, value in stored.items():
        state[key] = value  # type: ignore[literal-required]
    state["task_pk"] = task.id
    state["task_id"] = task.task_id
    state["resume"] = True
    state["status"] = "running"
    state["failed_agent"] = None
    state["cursor"] = int(checkpoint.get("cursor") or state.get("cursor") or 0)
    if checkpoint.get("plan"):
        state["plan"] = checkpoint["plan"]
    return state


def has_resumable_checkpoint(task: AiTask) -> bool:
    checkpoint = load(task)
    return bool(checkpoint.get("state")) and checkpoint.get("last_node") not in {None, "finalize"}


def mark(db: Session, task: AiTask, status: str, *, node: str | None = None) -> dict[str, Any]:
    checkpoint = dict(task.checkpoint or {})
    checkpoint["status"] = status
    checkpoint["updated_at"] = utcnow().isoformat()
    if node:
        checkpoint["last_node"] = node
    task.checkpoint = checkpoint
    db.flush()
    return checkpoint
