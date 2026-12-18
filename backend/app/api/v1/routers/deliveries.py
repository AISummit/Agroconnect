"""Deliveries router: role-scoped tracking, status progression, proof and buyer confirmation.

Every transition is validated against the legal delivery state machine in
``app.services.logistics.DELIVERY_TRANSITIONS`` (derived from ``app.constants``),
persisted as an ordered tracking event on the delivery and mirrored onto the
order only through legal ``ORDER_TRANSITIONS``.
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from sqlalchemy.orm import Session

from app.constants import ROLE_TRANSPORTER, STAFF_ROLES
from app.core.db import get_db
from app.core.deps import client_meta, get_current_user, require_permissions
from app.core.errors import NotFoundError, PermissionDenied, ValidationFailed
from app.core.pagination import PageParams, page_meta, paginate_query
from app.models import Delivery, Order, User, utcnow
from app.schemas.deliveries import DeliveryConfirm, DeliveryStatusUpdate
from app.services import logistics as logistics_service
from app.services import storage
from app.services.audit import record as audit_record

router = APIRouter()


# --------------------------------------------------------------------------- #
# Presentation helpers
# --------------------------------------------------------------------------- #
def tracking_code(delivery: Delivery) -> str:
    """Stable, human-shareable tracking code derived from the persisted delivery id.

    ``deliveries`` has no dedicated tracking-number column (shared schema), so the
    code is a deterministic projection of the persisted primary key: it is always
    reproducible and survives reloads, and it is also copied into
    ``cost_breakdown["tracking_code"]`` when a delivery is created.
    """
    return f"TRK-{delivery.id.replace('-', '')[:10].upper()}"


def _payload(delivery: Delivery, *, order: Order | None = None) -> dict:
    data = logistics_service.delivery_view(delivery)
    data["tracking_code"] = tracking_code(delivery)
    if order is not None:
        data["order"] = {
            "id": order.id,
            "order_number": order.order_number,
            "status": order.status,
            "buyer_id": order.buyer_id,
            "farmer_id": order.farmer_id,
            "quantity_kg": float(order.quantity_kg or 0),
        }
    return data


def _order(db: Session, delivery: Delivery) -> Order:
    order = db.get(Order, delivery.order_id)
    if order is None:  # pragma: no cover - FK guarantees the row
        raise NotFoundError(f"Order '{delivery.order_id}' not found")
    return order


def _transporter_id(db: Session, user: User) -> str | None:
    profile = logistics_service._transporter_for(db, user)
    return profile.id if profile is not None else None


def _can_view(db: Session, delivery: Delivery, user: User) -> bool:
    if user.role in STAFF_ROLES:
        return True
    if user.role == ROLE_TRANSPORTER:
        return _transporter_id(db, user) == delivery.transporter_id
    order = _order(db, delivery)
    return user.id in (order.buyer_id, order.farmer_id)


def _load_visible(db: Session, delivery_id: str, user: User) -> Delivery:
    delivery = logistics_service.get_delivery(db, delivery_id)
    if not _can_view(db, delivery, user):
        raise PermissionDenied("You cannot access this delivery", code="delivery_not_visible")
    return delivery


def _sorted_events(delivery: Delivery) -> list[dict]:
    """Tracking events in chronological order (stable for equal timestamps)."""
    indexed = list(enumerate(delivery.tracking or []))
    return [
        event
        for _, event in sorted(
            indexed,
            key=lambda pair: (str(pair[1].get("at") or ""), pair[0]),
        )
    ]


# --------------------------------------------------------------------------- #
# Endpoints
# --------------------------------------------------------------------------- #
@router.get("", summary="List deliveries visible to the caller (role-scoped)")
def list_deliveries(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    params: PageParams = Depends(),
    status: str | None = Query(default=None),
    order_id: str | None = Query(default=None),
) -> dict:
    stmt = logistics_service.deliveries_query(db, user, status=status)
    if order_id:
        stmt = stmt.where(Delivery.order_id == order_id)
    rows, total = paginate_query(db, stmt, params)
    return {
        "items": [_payload(row) for row in rows],
        "meta": page_meta(total, params).model_dump(),
        "filters": {"status": status, "order_id": order_id},
        "scope": "all" if user.role in STAFF_ROLES else (
            "transporter" if user.role == ROLE_TRANSPORTER else "order_party"
        ),
    }


@router.get("/{delivery_id}", summary="Delivery detail with persisted tracking state")
def get_delivery_detail(
    delivery_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    delivery = _load_visible(db, delivery_id, user)
    order = _order(db, delivery)
    data = _payload(delivery, order=order)
    data["tracking"] = _sorted_events(delivery)
    return data


@router.post("/{delivery_id}/status", summary="Advance the delivery status (legal transitions only)")
def update_status(
    delivery_id: str,
    payload: DeliveryStatusUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("delivery:update")),
    meta=Depends(client_meta),
) -> dict:
    delivery = logistics_service.get_delivery(db, delivery_id)
    result = logistics_service.update_delivery_status(
        db,
        delivery,
        new_status=payload.status,
        actor=user,
        note=payload.note,
        latitude=payload.latitude,
        longitude=payload.longitude,
        request_id=meta.request_id,
    )
    result["delivery"] = {**result["delivery"], "tracking_code": tracking_code(delivery)}
    return result


@router.post("/{delivery_id}/proof", summary="Upload proof of delivery (photo + signature + received quantity)")
def upload_proof(
    delivery_id: str,
    photo: UploadFile = File(..., description="Delivery photo (jpeg/png/webp)"),
    signature_name: str = Form(..., min_length=2, max_length=160),
    received_quantity_kg: float | None = Form(default=None, gt=0),
    notes: str | None = Form(default=None, max_length=1000),
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("delivery:update")),
) -> dict:
    delivery = logistics_service.get_delivery(db, delivery_id)
    saved = storage.save_image(photo, subdir="deliveries")
    view = logistics_service.attach_proof(
        db,
        delivery,
        actor=user,
        signature_name=signature_name,
        notes=notes,
        proof_url=saved["url"],
    )
    order = _order(db, delivery)

    received = float(received_quantity_kg) if received_quantity_kg is not None else None
    if received is not None:
        ordered = float(order.quantity_kg or order.quantity or 0)
        shortfall = round(ordered - received, 3)
        proof_meta = {
            "received_quantity_kg": received,
            "ordered_quantity_kg": ordered,
            "shortfall_kg": shortfall if shortfall > 0 else 0.0,
            "recorded_at": utcnow().isoformat(),
            "recorded_by": user.id,
        }
        delivery.cost_breakdown = {**(delivery.cost_breakdown or {}), "proof": proof_meta}
        db.commit()
        db.refresh(delivery)
        view["received_quantity_kg"] = received
        view["quantity_shortfall_kg"] = proof_meta["shortfall_kg"]
        view["quantity_mismatch"] = proof_meta["shortfall_kg"] > 0
    else:
        view["received_quantity_kg"] = None
        view["quantity_shortfall_kg"] = None
        view["quantity_mismatch"] = False

    view["tracking_code"] = tracking_code(delivery)
    view["proof_image"] = {
        "url": saved["url"],
        "content_type": saved["content_type"],
        "size_bytes": saved["size_bytes"],
        "storage": saved["storage"],
    }
    return view


@router.post("/{delivery_id}/confirm", summary="Buyer confirms receipt (buyer only)")
def confirm_receipt(
    delivery_id: str,
    payload: DeliveryConfirm,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    meta=Depends(client_meta),
) -> dict:
    delivery = logistics_service.get_delivery(db, delivery_id)
    order = _order(db, delivery)
    if user.id != order.buyer_id:
        raise PermissionDenied(
            "Only the buyer on the order may confirm receipt", code="not_buyer",
            details={"order_id": order.id},
        )
    if not payload.received:
        raise ValidationFailed(
            "Use POST /disputes when receipt is disputed", code="not_received",
            details={"delivery_id": delivery.id},
        )
    result = logistics_service.confirm_delivery(
        db, delivery, actor=user, notes=payload.notes, request_id=meta.request_id
    )
    result["delivery"] = {**result["delivery"], "tracking_code": tracking_code(delivery)}
    result["tracking_code"] = tracking_code(delivery)
    from app.services import escrow as escrow_service

    escrow_service.release_for_order(db, order, actor=user, basis="buyer_confirmed_receipt")
    audit_record(
        db,
        action="delivery.buyer_confirmed",
        entity_type="delivery",
        entity_id=delivery.id,
        actor=user,
        after={
            "order_id": order.id,
            "confirmed_at": utcnow().isoformat(),
            "notes": payload.notes,
            "tracking_code": tracking_code(delivery),
        },
        ip_address=meta.ip,
        user_agent=meta.user_agent,
        request_id=meta.request_id,
    )
    db.commit()
    return result


@router.get("/{delivery_id}/tracking", summary="Ordered tracking timeline for a delivery")
def get_tracking(
    delivery_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    delivery = _load_visible(db, delivery_id, user)
    data = logistics_service.tracking(db, delivery)
    events = _sorted_events(delivery)
    parsed = []
    for index, event in enumerate(events):
        at = event.get("at")
        hours_after_previous = None
        if index and parsed and at and parsed[-1]["at"]:
            try:
                hours_after_previous = round(
                    (datetime.fromisoformat(str(at)) - datetime.fromisoformat(str(parsed[-1]["at"]))).total_seconds()
                    / 3600.0,
                    3,
                )
            except ValueError:  # pragma: no cover - defensive on malformed legacy rows
                hours_after_previous = None
        parsed.append({**event, "sequence": index, "hours_after_previous": hours_after_previous})
    data["events"] = parsed
    data["event_count"] = len(parsed)
    data["tracking_code"] = tracking_code(delivery)
    data["ordered"] = True
    return data
