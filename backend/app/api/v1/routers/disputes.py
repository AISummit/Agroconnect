"""Disputes router: open, review and resolve order disputes with audit + notifications."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.constants import (
    DISPUTE_OPEN,
    DISPUTE_REJECTED,
    DISPUTE_RESOLVED,
    DISPUTE_UNDER_REVIEW,
    ORDER_DISPUTED,
    ORDER_TRANSITIONS,
    STAFF_ROLES,
)
from app.core.db import get_db
from app.core.deps import client_meta, get_current_user, require_permissions
from app.core.errors import ConflictError, NotFoundError, PermissionDenied
from app.core.pagination import PageParams, page_meta, paginate_query
from app.models import Dispute, Order, User, utcnow
from app.schemas.disputes import DisputeCreate, DisputeResolve, DisputeReview
from app.services import orders as order_service
from app.services.audit import record as audit_record
from app.services.notifications import notify

router = APIRouter()

_REVIEWABLE = (DISPUTE_OPEN,)
_RESOLVABLE = (DISPUTE_OPEN, DISPUTE_UNDER_REVIEW)
_OUTCOME_STATUS = {
    "resolved": DISPUTE_RESOLVED,
    "rejected": DISPUTE_REJECTED,
    "refunded": DISPUTE_RESOLVED,
    "cancelled": DISPUTE_RESOLVED,
}


def dispute_view(dispute: Dispute, order: Order | None = None) -> dict:
    return {
        "id": dispute.id,
        "order_id": dispute.order_id,
        "order_number": order.order_number if order is not None else None,
        "raised_by": dispute.raised_by,
        "against_id": dispute.against_id,
        "reason": dispute.reason,
        "description": dispute.description,
        "status": dispute.status,
        "resolution": dispute.resolution,
        "resolved_by": dispute.resolved_by,
        "resolved_at": dispute.resolved_at.isoformat() if dispute.resolved_at else None,
        "evidence": dispute.evidence or [],
        "created_at": dispute.created_at.isoformat() if dispute.created_at else None,
        "updated_at": dispute.updated_at.isoformat() if dispute.updated_at else None,
        "next_actions": (
            ["review", "resolve"] if dispute.status == DISPUTE_OPEN
            else ["resolve"] if dispute.status == DISPUTE_UNDER_REVIEW
            else []
        ),
    }


def get_dispute(db: Session, dispute_id: str) -> Dispute:
    dispute = db.get(Dispute, dispute_id)
    if dispute is None:
        raise NotFoundError(f"Dispute '{dispute_id}' not found")
    return dispute


def _can_view(db: Session, dispute: Dispute, user: User) -> bool:
    if user.role in STAFF_ROLES:
        return True
    if user.id in (dispute.raised_by, dispute.against_id):
        return True
    order = db.get(Order, dispute.order_id)
    return order is not None and user.id in (order.buyer_id, order.farmer_id)


def _notify_parties(db: Session, dispute: Dispute, *, title: str, body: str, template: str,
                    event: str, recipient_ids: set[str]) -> None:
    for user_id in recipient_ids:
        notify(
            db,
            user=user_id,
            title=title,
            body=body,
            category="disputes",
            channels=("in_app",),
            template=template,
            payload={"dispute_id": dispute.id, "order_id": dispute.order_id,
                     "status": dispute.status, "event": event},
            dedupe_key=f"dispute:{dispute.id}:{event}:{user_id}",
        )


@router.post("", status_code=201, summary="Open a dispute against an order (order party only)")
def open_dispute(
    payload: DisputeCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    meta=Depends(client_meta),
) -> dict:
    order = order_service.get_order(db, payload.order_id)
    if user.id not in (order.buyer_id, order.farmer_id):
        raise PermissionDenied(
            "Only a party to the order may raise a dispute", code="not_order_party",
            details={"order_id": order.id},
        )
    counterparty = order.farmer_id if user.id == order.buyer_id else order.buyer_id
    against_id = payload.against_id or counterparty
    if against_id not in (order.buyer_id, order.farmer_id):
        raise PermissionDenied(
            "against_id must be the buyer or farmer on this order", code="invalid_counterparty",
            details={"against_id": against_id},
        )
    if against_id == user.id:
        raise PermissionDenied("You cannot raise a dispute against yourself", code="invalid_counterparty")

    duplicate = db.execute(
        select(Dispute).where(
            Dispute.order_id == order.id,
            Dispute.raised_by == user.id,
            Dispute.status.in_((DISPUTE_OPEN, DISPUTE_UNDER_REVIEW)),
        )
    ).scalars().first()
    if duplicate is not None:
        raise ConflictError(
            "An open dispute already exists for this order and raiser",
            code="dispute_exists",
            details={"dispute_id": duplicate.id, "status": duplicate.status},
        )

    dispute = Dispute(
        order_id=order.id,
        raised_by=user.id,
        against_id=against_id,
        reason=payload.reason,
        description=payload.description,
        status=DISPUTE_OPEN,
        evidence=list(payload.evidence),
    )
    db.add(dispute)
    db.flush()
    from app.services import escrow as escrow_service

    escrow_service.mark_disputed(db, order, actor=user)

    order_flagged = False
    if ORDER_DISPUTED in ORDER_TRANSITIONS.get(order.status, []):
        order_service.transition(db, order, ORDER_DISPUTED, actor=user,
                                 note=f"dispute {dispute.id} opened", request_id=meta.request_id)
        order_flagged = True

    audit_record(db, action="dispute.opened", entity_type="dispute", entity_id=dispute.id, actor=user,
                 after={"order_id": order.id, "reason": dispute.reason, "against_id": against_id,
                        "evidence_count": len(dispute.evidence), "order_flagged_disputed": order_flagged},
                 ip_address=meta.ip, user_agent=meta.user_agent, request_id=meta.request_id)
    _notify_parties(
        db, dispute,
        title="Dispute opened",
        body=f"A dispute was opened on order {order.order_number}: {dispute.reason}.",
        template="dispute.opened", event="opened", recipient_ids={against_id},
    )
    db.commit()
    db.refresh(dispute)
    db.refresh(order)
    view = dispute_view(dispute, order)
    view["order_status"] = order.status
    return view


@router.get("", summary="List disputes visible to the caller (role-scoped)")
def list_disputes(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    params: PageParams = Depends(),
    status: str | None = Query(default=None),
    order_id: str | None = Query(default=None),
) -> dict:
    stmt = select(Dispute)
    if user.role not in STAFF_ROLES:
        stmt = stmt.where(or_(Dispute.raised_by == user.id, Dispute.against_id == user.id))
    if status:
        stmt = stmt.where(Dispute.status == status)
    if order_id:
        stmt = stmt.where(Dispute.order_id == order_id)
    stmt = stmt.order_by(Dispute.created_at.desc())
    rows, total = paginate_query(db, stmt, params)
    return {
        "items": [dispute_view(row) for row in rows],
        "meta": page_meta(total, params).model_dump(),
        "filters": {"status": status, "order_id": order_id},
        "scope": "all" if user.role in STAFF_ROLES else "participant",
    }


@router.get("/{dispute_id}", summary="Dispute detail")
def dispute_detail(
    dispute_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    dispute = get_dispute(db, dispute_id)
    if not _can_view(db, dispute, user):
        raise PermissionDenied("You cannot access this dispute", code="dispute_not_visible")
    order = db.get(Order, dispute.order_id)
    view = dispute_view(dispute, order)
    view["allowed_transitions"] = {
        "review": list(_REVIEWABLE),
        "resolve": list(_RESOLVABLE),
    }
    return view


@router.post("/{dispute_id}/review", summary="Staff: move a dispute under review")
def review_dispute(
    dispute_id: str,
    payload: DisputeReview,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("admin:disputes")),
    meta=Depends(client_meta),
) -> dict:
    dispute = get_dispute(db, dispute_id)
    if dispute.status not in _REVIEWABLE:
        raise ConflictError(
            f"Dispute is {dispute.status}; only {', '.join(_REVIEWABLE)} disputes can be reviewed",
            code="dispute_not_reviewable", details={"status": dispute.status},
        )
    before_status = dispute.status
    dispute.status = DISPUTE_UNDER_REVIEW
    if payload.note:
        dispute.evidence = [
            *(dispute.evidence or []),
            {"type": "review_note", "note": payload.note, "by": user.id, "at": utcnow().isoformat()},
        ]
    order = db.get(Order, dispute.order_id)
    audit_record(db, action="dispute.reviewed", entity_type="dispute", entity_id=dispute.id, actor=user,
                 before={"status": before_status}, after={"status": dispute.status, "note": payload.note},
                 ip_address=meta.ip, user_agent=meta.user_agent, request_id=meta.request_id)
    _notify_parties(
        db, dispute,
        title="Dispute under review",
        body=f"Dispute on order {order.order_number if order else dispute.order_id} is under review.",
        template="dispute.under_review", event="under_review",
        recipient_ids={uid for uid in (dispute.raised_by, dispute.against_id) if uid},
    )
    db.commit()
    db.refresh(dispute)
    return dispute_view(dispute, order)


@router.post("/{dispute_id}/resolve", summary="Staff: resolve or reject a dispute with a resolution note")
def resolve_dispute(
    dispute_id: str,
    payload: DisputeResolve,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("admin:disputes")),
    meta=Depends(client_meta),
) -> dict:
    dispute = get_dispute(db, dispute_id)
    if dispute.status not in _RESOLVABLE:
        raise ConflictError(
            f"Dispute is {dispute.status} and can no longer be resolved",
            code="dispute_not_resolvable", details={"status": dispute.status},
        )
    target = _OUTCOME_STATUS[payload.outcome]
    before = {"status": dispute.status, "resolution": dispute.resolution}
    now = utcnow()
    dispute.status = target
    dispute.resolution = payload.resolution
    dispute.resolved_by = user.id
    dispute.resolved_at = now
    dispute.evidence = [
        *(dispute.evidence or []),
        {"type": "resolution", "outcome": payload.outcome, "resolution": payload.resolution,
         "by": user.id, "at": now.isoformat()},
    ]
    order = db.get(Order, dispute.order_id)
    audit_record(db, action="dispute.resolved", entity_type="dispute", entity_id=dispute.id, actor=user,
                 before=before,
                 after={"status": dispute.status, "outcome": payload.outcome,
                        "resolution": dispute.resolution, "resolved_at": now.isoformat()},
                 ip_address=meta.ip, user_agent=meta.user_agent, request_id=meta.request_id)
    _notify_parties(
        db, dispute,
        title="Dispute resolved" if target == DISPUTE_RESOLVED else "Dispute rejected",
        body=f"Dispute on order {order.order_number if order else dispute.order_id} is {target}: "
             f"{payload.resolution}",
        template=f"dispute.{target}", event=target,
        recipient_ids={uid for uid in (dispute.raised_by, dispute.against_id) if uid},
    )
    db.commit()
    db.refresh(dispute)
    view = dispute_view(dispute, order)
    view["outcome"] = payload.outcome
    return view
