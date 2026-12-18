"""Escrow endpoints: hold buyer funds on verified payment, release on delivery
confirmation, refund on refund/dispute resolution."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.constants import ORDER_COMPLETED, ORDER_DELIVERED, ROLE_SUPPORT, STAFF_ROLES
from app.core.db import get_db
from app.core.deps import get_current_user, require_permissions
from app.core.errors import ConflictError, NotFoundError, PermissionDenied
from app.core.pagination import PageParams, page_meta, paginate_query
from app.models import Escrow, Order, User, utcnow
from app.schemas.escrow import EscrowDecisionIn
from app.services import audit, escrow as escrow_service

router = APIRouter()


def _staff_only(user: User = Depends(get_current_user)) -> User:
    if user.role not in STAFF_ROLES:
        raise PermissionDenied("Staff only: escrow refunds are reviewed by support or an admin", code="staff_only")
    return user


def _order(db: Session, escrow: Escrow) -> Order | None:
    return db.get(Order, escrow.order_id)


def _load_visible(db: Session, escrow_id: str, user: User) -> Escrow:
    escrow = db.get(Escrow, escrow_id)
    if escrow is None:
        raise NotFoundError("Escrow not found", code="escrow_not_found")
    if user.role not in STAFF_ROLES and user.id not in (escrow.buyer_id, escrow.farmer_id):
        raise PermissionDenied("You are not a party to this escrow", code="not_escrow_party")
    return escrow


@router.get("", summary="List escrows visible to the caller (role-scoped)")
def list_escrows(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    params: PageParams = Depends(),
    status: str | None = Query(default=None),
    order_id: str | None = Query(default=None),
) -> dict:
    stmt = escrow_service.visible_query(db, user, status=status, order_id=order_id)
    rows, total = paginate_query(db, stmt, params)
    return {
        "items": [escrow_service.escrow_view(row, _order(db, row)) for row in rows],
        "meta": page_meta(total, params).model_dump(),
        "filters": {"status": status, "order_id": order_id},
        "scope": "all" if user.role in STAFF_ROLES else "participant",
    }


@router.get("/summary", summary="Escrow totals by status (held, released, refunded)")
def escrow_summary(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    return escrow_service.summary(db, None if user.role in STAFF_ROLES else user)


@router.get("/order/{order_id}", summary="Escrow for one order")
def escrow_for_order(order_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    order = db.get(Order, order_id)
    if order is None:
        raise NotFoundError("Order not found", code="order_not_found")
    if user.role not in STAFF_ROLES and user.id not in (order.buyer_id, order.farmer_id):
        raise PermissionDenied("You are not a party to this order", code="not_order_party")
    escrow = escrow_service.get_for_order(db, order_id)
    if escrow is None:
        raise NotFoundError("No escrow exists for this order yet", code="escrow_not_found")
    return escrow_service.escrow_view(escrow, order)


@router.get("/{escrow_id}", summary="Escrow detail")
def escrow_detail(escrow_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    escrow = _load_visible(db, escrow_id, user)
    return escrow_service.escrow_view(escrow, _order(db, escrow))


@router.post("/{escrow_id}/release", summary="Buyer releases held funds after confirming receipt")
def release_escrow(
    escrow_id: str,
    payload: EscrowDecisionIn | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    escrow = _load_visible(db, escrow_id, user)
    order = _order(db, escrow)
    if order is None:
        raise NotFoundError("Order not found", code="order_not_found")
    if user.id != order.buyer_id:
        raise PermissionDenied("Only the buyer can release escrow funds", code="not_buyer")
    if escrow.status != escrow_service.ESCROW_HELD:
        raise ConflictError(
            f"Escrow is {escrow.status} and cannot be released", code="escrow_not_releasable",
            details={"status": escrow.status},
        )
    if order.status not in (ORDER_DELIVERED, ORDER_COMPLETED):
        raise ConflictError(
            "Delivery must be confirmed before escrow can be released", code="delivery_not_confirmed",
            details={"order_status": order.status, "expected": [ORDER_DELIVERED, ORDER_COMPLETED]},
        )
    released = escrow_service.release_for_order(
        db, order, actor=user, basis=(payload.note if payload and payload.note else "buyer_release"),
    )
    audit.record(db, action="escrow.released_by_buyer", entity_type="escrow", entity_id=escrow.id, actor=user,
                 after={"order_id": order.id, "amount": float(escrow.amount or 0)})
    db.commit()
    db.refresh(escrow)
    return escrow_service.escrow_view(released or escrow, order)


@router.post("/{escrow_id}/refund", summary="Staff refunds held/disputed escrow to the buyer")
def refund_escrow(
    escrow_id: str,
    payload: EscrowDecisionIn | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(_staff_only),
) -> dict:
    escrow = db.get(Escrow, escrow_id)
    if escrow is None:
        raise NotFoundError("Escrow not found", code="escrow_not_found")
    order = _order(db, escrow)
    if order is None:
        raise NotFoundError("Order not found", code="order_not_found")
    if escrow.status not in (escrow_service.ESCROW_HELD, escrow_service.ESCROW_DISPUTED):
        raise ConflictError(
            f"Escrow is {escrow.status} and cannot be refunded", code="escrow_not_refundable",
            details={"status": escrow.status},
        )
    reason = payload.note if payload and payload.note else "staff refund"
    refunded = escrow_service.refund_for_order(db, order, actor=user, reason=reason)
    audit.record(db, action="escrow.refunded_by_staff", entity_type="escrow", entity_id=escrow.id, actor=user,
                 after={"order_id": order.id, "reason": reason})
    db.commit()
    db.refresh(escrow)
    return escrow_service.escrow_view(refunded or escrow, order)
