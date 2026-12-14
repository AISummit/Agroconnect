"""Order router: creation, lifecycle, timeline, invoice/receipt, statistics."""
from __future__ import annotations

from datetime import date, datetime, time, timezone

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.constants import ORDER_AWAITING_APPROVAL, ORDER_CANCELLED, ORDER_DRAFT, ORDER_TRANSITIONS
from app.core.db import get_db
from app.core.deps import client_meta, require_permissions
from app.core.errors import ConflictError, PermissionDenied, ValidationFailed
from app.core.pagination import PageParams, apply_sort, page_meta, paginate_query
from app.models import Order, ProduceListing, User
from app.schemas.orders import OrderAction, OrderAdvance, OrderCancel, OrderCreate, OrderUpdate
from app.services import orders as order_service
from app.services import payments as payment_service
from app.services.audit import record as audit_record
from app.services.audit import snapshot
from app.services.notifications import notify

router = APIRouter()


def _aware(value: datetime | None) -> datetime | None:
    """SQLite hands datetimes back naive; normalise before aware comparisons."""
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _prepare_listing(db: Session, data: dict, user: User) -> ProduceListing | None:
    """Pre-flight the listing before delegating to the shared order service.

    Two things happen here:

    * ``ProduceListing.expires_at`` is normalised to an aware datetime. SQLite
      returns naive datetimes, so the service's ``expires_at <= utcnow()``
      comparison would otherwise raise ``TypeError`` (shared-service constraint).
    * A seller cannot order their own produce: ``buyer_id`` (or a demand/quote
      that identifies the buyer) is required when the farmer is the caller.
    """
    listing_id = data.get("listing_id")
    if not listing_id:
        return None
    listing = db.get(ProduceListing, listing_id)
    if listing is not None:
        listing.expires_at = _aware(listing.expires_at)
        if (
            user.id == listing.farmer_id
            and not data.get("buyer_id")
            and not data.get("quote_id")
            and not data.get("demand_id")
        ):
            raise ValidationFailed(
                "buyer_id (or a demand/quote) is required when the seller creates an order",
                code="buyer_required",
            )
    return listing


def _timeline_events(db: Session, order: Order) -> dict:
    """Chronological timeline: audit rows + status timestamps, UTC normalised.

    Every timestamp is emitted as an aware UTC ISO-8601 string so lexical order
    equals chronological order, a status timestamp can never precede creation,
    and a status change already covered by a richer audit row is not duplicated.
    """
    data = order_service.timeline(db, order)
    created_at = _aware(order.created_at)
    audited = {event.get("action") for event in data["events"] if event.get("type") == "audit"}
    events: list[dict] = []
    for event in data["events"]:
        if event.get("type") == "status_timestamp" and event.get("action") in audited:
            continue
        try:
            at = datetime.fromisoformat(str(event.get("at"))) if event.get("at") else None
        except ValueError:  # pragma: no cover - defensive
            at = None
        at = _aware(at)
        if at is not None and created_at is not None and at < created_at:
            at = created_at
        events.append({**event, "at": at.isoformat() if at is not None else None})

    def _key(event: dict) -> tuple[str, int]:
        action = event.get("action") or ""
        # creation sorts before other events that share its timestamp
        return (event.get("at") or "", 0 if action == "order.created" and event.get("type") == "audit" else 1)

    events.sort(key=_key)
    data["events"] = events
    return data


def _detail(db: Session, order: Order) -> dict:
    """Order detail plus fields the shared read model does not project."""
    data = order_service.order_detail(db, order)
    data["cancel_reason"] = order.cancel_reason
    return data


def _load_visible(db: Session, order_id: str, user: User) -> Order:
    order = order_service.get_order(db, order_id)
    if not order_service.can_view_order(order, user, db):
        raise PermissionDenied("You cannot access this order", code="order_not_visible")
    return order


@router.post("", summary="Create a draft order (atomic reservation + idempotency key)")
def create_order(
    payload: OrderCreate,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("order:create")),
    idempotency_header: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict:
    data = payload.model_dump()
    if idempotency_header and not data.get("idempotency_key"):
        data["idempotency_key"] = idempotency_header.strip()[:80]
    meta = client_meta(request)
    _prepare_listing(db, data, user)
    try:
        order, replayed = order_service.create_order(
            db,
            actor=user,
            data=data,
            ip_address=meta.ip,
            request_id=meta.request_id,
            user_agent=meta.user_agent,
        )
    except IntegrityError:
        # Two concurrent requests with the same idempotency key: the loser of the
        # unique-index race returns the winner's order instead of a 500/duplicate.
        key = data.get("idempotency_key")
        if not key:
            raise
        db.rollback()
        order = db.execute(select(Order).where(Order.idempotency_key == key)).scalar_one_or_none()
        if order is None:  # pragma: no cover - defensive
            raise ConflictError(
                "Concurrent order creation could not be reconciled",
                code="order_creation_conflict",
                details={"idempotency_key": key},
            )
        if not order_service.can_view_order(order, user):
            raise ConflictError(
                "idempotency_key already used by another party",
                code="idempotency_key_reused",
                details={"order_id": order.id},
            )
        replayed = True
    if not replayed and order.farmer_id == user.id:
        # The shared service notifies the farmer; a farmer-initiated order must
        # notify the counterparty (the buyer) instead.
        notify(
            db,
            user=order.buyer_id,
            title="New order from your supplier",
            body=f"Order {order.order_number}: {float(order.quantity):g} {order.unit} of {order.crop_name}.",
            category="orders",
            channels=("in_app",),
            template="order.created",
            payload={"order_id": order.id, "order_number": order.order_number, "status": order.status},
            dedupe_key=f"order:{order.id}:created:buyer",
        )
        db.commit()
        db.refresh(order)
    response.status_code = 200 if replayed else 201
    return {
        "order": order_service.order_detail(db, order),
        "idempotent_replay": replayed,
        "message": "Existing order returned for this idempotency key" if replayed else "Order created",
    }


@router.get("", summary="List orders (role scoped, paged)")
def list_orders(
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("order:read")),
    params: PageParams = Depends(),
    status: str | None = Query(default=None),
    payment_status: str | None = Query(default=None),
    buyer_id: str | None = Query(default=None),
    farmer_id: str | None = Query(default=None),
    crop_id: str | None = Query(default=None),
    listing_id: str | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    q: str | None = Query(default=None, max_length=80, description="Order number search"),
) -> dict:
    stmt = order_service.scope_orders(db, user)
    if status:
        stmt = stmt.where(Order.status == status)
    if payment_status:
        stmt = stmt.where(Order.payment_status == payment_status)
    if buyer_id:
        stmt = stmt.where(Order.buyer_id == buyer_id)
    if farmer_id:
        stmt = stmt.where(Order.farmer_id == farmer_id)
    if crop_id:
        stmt = stmt.where(Order.crop_id == crop_id)
    if listing_id:
        stmt = stmt.where(Order.listing_id == listing_id)
    if date_from:
        stmt = stmt.where(Order.created_at >= datetime.combine(date_from, time.min, tzinfo=timezone.utc))
    if date_to:
        stmt = stmt.where(Order.created_at <= datetime.combine(date_to, time.max, tzinfo=timezone.utc))
    if q:
        stmt = stmt.where(Order.order_number.ilike(f"%{q}%"))
    stmt = apply_sort(stmt, Order, params,
                      {"created_at": Order.created_at, "total_amount": Order.total_amount,
                       "status": Order.status}, default="created_at")
    rows, total = paginate_query(db, stmt, params)
    return {
        "items": [order_service.order_summary(db, row) for row in rows],
        "meta": page_meta(total, params).model_dump(),
        "filters": {"status": status, "payment_status": payment_status, "buyer_id": buyer_id,
                    "farmer_id": farmer_id, "crop_id": crop_id, "listing_id": listing_id, "q": q},
    }


@router.get("/stats/summary", summary="Order statistics for the caller's scope")
def order_stats(db: Session = Depends(get_db), user: User = Depends(require_permissions("order:read"))) -> dict:
    return order_service.stats_summary(db, user)


@router.get("/{order_id}", summary="Order detail")
def read_order(order_id: str, db: Session = Depends(get_db),
               user: User = Depends(require_permissions("order:read"))) -> dict:
    order = _load_visible(db, order_id, user)
    return _detail(db, order)


@router.patch("/{order_id}", summary="Update mutable order fields (draft/awaiting_approval only)")
def update_order(order_id: str, payload: OrderUpdate, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_permissions("order:update"))) -> dict:
    order = _load_visible(db, order_id, user)
    if order.status not in (ORDER_DRAFT, ORDER_AWAITING_APPROVAL):
        raise ConflictError(
            f"Order {order.order_number} is {order.status}; only draft or awaiting_approval orders are editable",
            code="order_not_editable",
            details={"order_status": order.status},
        )
    if user.id not in {order.buyer_id, order.farmer_id} and not order_service.sees_all_orders(user):
        raise PermissionDenied("Only an order party may edit this order", code="not_order_party")
    before = snapshot(order)
    changes = payload.model_dump(exclude_unset=True)
    for field_name in ("delivery_address", "delivery_latitude", "delivery_longitude", "required_by"):
        if field_name in changes:
            setattr(order, field_name, changes[field_name])
    if changes.get("notes") is not None:
        order.meta = {**(order.meta or {}), "notes": changes["notes"]}
    meta = client_meta(request)
    audit_record(db, action="order.updated", entity_type="order", entity_id=order.id, actor=user,
                 before=before, after=snapshot(order), ip_address=meta.ip, request_id=meta.request_id)
    db.commit()
    db.refresh(order)
    return order_service.order_detail(db, order)


@router.post("/{order_id}/submit", summary="Submit a draft order for approval")
def submit_order(order_id: str, payload: OrderAction, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_permissions("order:update"))) -> dict:
    order = _load_visible(db, order_id, user)
    if order.status != ORDER_DRAFT:
        raise ConflictError(
            f"Order {order.order_number} is {order.status}; only drafts can be submitted",
            code="order_not_submittable",
        )
    meta = client_meta(request)
    order_service.submit_order(db, order, user, note=payload.note, ip_address=meta.ip,
                              request_id=meta.request_id)
    return order_service.order_detail(db, order)


@router.post("/{order_id}/approve", summary="Approve an order awaiting approval")
def approve_order(order_id: str, payload: OrderAction, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require_permissions("order:update"))) -> dict:
    order = _load_visible(db, order_id, user)
    meta = client_meta(request)
    order_service.approve_order(db, order, user, note=payload.note, ip_address=meta.ip,
                               request_id=meta.request_id)
    return order_service.order_detail(db, order)


@router.post("/{order_id}/cancel", summary="Cancel an order and release its reservation")
def cancel_order(order_id: str, payload: OrderCancel, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_permissions("order:cancel"))) -> dict:
    order = _load_visible(db, order_id, user)
    if order.status == ORDER_CANCELLED:
        return _detail(db, order)
    meta = client_meta(request)
    order_service.cancel_order(db, order, user, reason=payload.reason, ip_address=meta.ip,
                              request_id=meta.request_id)
    return _detail(db, order)


@router.post("/{order_id}/advance", summary="Advance the order state machine (ORDER_TRANSITIONS)")
def advance_order(order_id: str, payload: OrderAdvance, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require_permissions("order:update"))) -> dict:
    order = _load_visible(db, order_id, user)
    if user.id not in {order.buyer_id, order.farmer_id} and not order_service.sees_all_orders(user):
        raise PermissionDenied("Only an order party may advance this order", code="not_order_party")
    if payload.status == ORDER_CANCELLED:
        raise ValidationFailed(
            "Use POST /orders/{id}/cancel with a reason to cancel",
            code="use_cancel_endpoint",
            details={"from": order.status, "allowed": list(ORDER_TRANSITIONS.get(order.status, []))},
        )
    if payload.status not in ORDER_TRANSITIONS.get(order.status, []):
        raise ConflictError(
            f"Illegal order transition {order.status} -> {payload.status}",
            code="illegal_transition",
            details={"from": order.status, "to": payload.status,
                     "allowed": list(ORDER_TRANSITIONS.get(order.status, []))},
        )
    meta = client_meta(request)
    order_service.transition(db, order, payload.status, actor=user, note=payload.note,
                             ip_address=meta.ip, request_id=meta.request_id)
    db.commit()
    db.refresh(order)
    return order_service.order_detail(db, order)


@router.get("/{order_id}/timeline", summary="Order timeline from audit logs and status timestamps")
def order_timeline(order_id: str, db: Session = Depends(get_db),
                   user: User = Depends(require_permissions("order:read"))) -> dict:
    order = _load_visible(db, order_id, user)
    return _timeline_events(db, order)


@router.get("/{order_id}/invoice", summary="JSON invoice with line items and provenance")
def order_invoice(order_id: str, db: Session = Depends(get_db),
                  user: User = Depends(require_permissions("order:read"))) -> dict:
    order = _load_visible(db, order_id, user)
    return order_service.invoice(db, order)


@router.get("/{order_id}/receipt", summary="JSON receipt with verified payments")
def order_receipt(order_id: str, db: Session = Depends(get_db),
                  user: User = Depends(require_permissions("order:read"))) -> dict:
    order = _load_visible(db, order_id, user)
    return order_service.receipt(db, order)


@router.get("/{order_id}/payments", summary="Payments attached to an order")
def order_payments(order_id: str, db: Session = Depends(get_db),
                   user: User = Depends(require_permissions("order:read"))) -> dict:
    order = _load_visible(db, order_id, user)
    return {"order_id": order.id, "items": payment_service.payments_for_order(db, order, user)}
