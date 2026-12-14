"""Quotation router: farmer <-> buyer negotiation with a counter-offer chain.

State machine: draft -> sent -> (accepted | rejected | countered | expired).
``counter`` creates a *child* quote (``parent_quote_id``) and marks the parent
``countered``; the chain is walked defensively so a malformed parent pointer can
never loop forever. ``accept`` never creates an order implicitly - only when the
caller passes ``create_order=true``, in which case the order service is used.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.constants import (
    BUYER_ROLES,
    QUOTE_ACCEPTED,
    QUOTE_COUNTERED,
    QUOTE_DRAFT,
    QUOTE_EXPIRED,
    QUOTE_REJECTED,
    QUOTE_SENT,
    SELLER_ROLES,
    STAFF_ROLES,
)
from app.core.db import get_db
from app.core.deps import client_meta, require_permissions
from app.core.errors import ConflictError, NotFoundError, PermissionDenied, ValidationFailed
from app.core.pagination import PageParams, apply_sort, page_meta, paginate_query
from app.models import DemandRequest, ProduceListing, Quote, User, utcnow
from app.schemas.quotes import QuoteAccept, QuoteCounter, QuoteCreate, QuoteReject, QuoteSend
from app.services import units
from app.services.audit import record as audit_record
from app.services.audit import snapshot
from app.services.ids import business_reference
from app.services.notifications import notify

router = APIRouter()

MAX_COUNTER_DEPTH = 25


def _as_utc(value: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; normalise before comparing with ``utcnow()``."""
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def quote_view(db: Session, quote: Quote) -> dict:
    buyer = db.get(User, quote.buyer_id)
    farmer = db.get(User, quote.farmer_id)
    now = utcnow()
    valid_until = _as_utc(quote.valid_until)
    expired = bool(valid_until and valid_until < now and quote.status in (QUOTE_DRAFT, QUOTE_SENT, QUOTE_COUNTERED))
    return {
        "id": quote.id,
        "reference": quote.reference,
        "demand_id": quote.demand_id,
        "listing_id": quote.listing_id,
        "buyer": {"id": quote.buyer_id, "name": buyer.full_name if buyer else None},
        "farmer": {"id": quote.farmer_id, "name": farmer.full_name if farmer else None},
        "crop_id": quote.crop_id,
        "quantity": float(quote.quantity or 0),
        "unit": quote.unit,
        "quantity_kg": float(quote.quantity_kg or 0),
        "unit_price": float(quote.unit_price or 0),
        "total_amount": float(quote.total_amount or 0),
        "currency": quote.currency,
        "status": quote.status,
        "valid_until": valid_until.isoformat() if valid_until else None,
        "is_expired": expired,
        "terms": quote.terms,
        "notes": quote.notes,
        "parent_quote_id": quote.parent_quote_id,
        "created_by": quote.created_by,
        "answered_at": quote.answered_at.isoformat() if quote.answered_at else None,
        "created_at": quote.created_at.isoformat() if quote.created_at else None,
        "updated_at": quote.updated_at.isoformat() if quote.updated_at else None,
    }


def _is_staff(user: User) -> bool:
    return user.role in STAFF_ROLES


def get_quote(db: Session, quote_id: str) -> Quote:
    quote = db.get(Quote, quote_id)
    if quote is None:
        quote = db.execute(select(Quote).where(Quote.reference == quote_id)).scalar_one_or_none()
    if quote is None:
        raise NotFoundError(f"Quote '{quote_id}' not found")
    return quote


def _can_view(quote: Quote, user: User) -> bool:
    return _is_staff(user) or user.id in {quote.buyer_id, quote.farmer_id}


def _ensure_not_expired(db: Session, quote: Quote, *, actor: User | None = None) -> None:
    if quote.status in (QUOTE_ACCEPTED, QUOTE_REJECTED, QUOTE_EXPIRED):
        return
    valid_until = _as_utc(quote.valid_until)
    if valid_until is not None and valid_until < utcnow():
        before = snapshot(quote)
        quote.status = QUOTE_EXPIRED
        audit_record(db, action="quote.expired", entity_type="quote", entity_id=quote.id, actor=actor,
                     before=before, after=snapshot(quote))
        db.commit()
        raise ConflictError(
            f"Quote {quote.reference} expired on {valid_until.isoformat()}",
            code="quote_expired",
            details={"valid_until": valid_until.isoformat()},
        )


def _responder_id(quote: Quote) -> str:
    """The party that may accept/reject: whoever did not create the quote."""
    if quote.created_by == quote.farmer_id:
        return quote.buyer_id
    if quote.created_by == quote.buyer_id:
        return quote.farmer_id
    return quote.buyer_id  # fallback: buyer is the responder for system-created quotes


def _counterparty(quote: Quote, actor: User) -> str:
    return quote.farmer_id if actor.id == quote.buyer_id else quote.buyer_id


def _notify_quote(db: Session, quote: Quote, recipient_id: str, *, title: str, body: str, template: str,
                  extra: dict | None = None) -> None:
    notify(
        db,
        user=recipient_id,
        title=title,
        body=body,
        category="quotes",
        channels=("in_app", "whatsapp"),
        template=template,
        payload={"quote_id": quote.id, "reference": quote.reference, **(extra or {})},
        dedupe_key=f"quote:{quote.id}:{template}:{recipient_id}",
    )


def _resolve_parties(db: Session, actor: User, payload: QuoteCreate) -> dict:
    listing = db.get(ProduceListing, payload.listing_id) if payload.listing_id else None
    if payload.listing_id and listing is None:
        raise NotFoundError(f"Listing '{payload.listing_id}' not found")
    demand = db.get(DemandRequest, payload.demand_id) if payload.demand_id else None
    if payload.demand_id and demand is None:
        raise NotFoundError(f"Demand '{payload.demand_id}' not found")

    if listing is not None:
        farmer_id = payload.farmer_id or listing.farmer_id
        if farmer_id != listing.farmer_id and not _is_staff(actor):
            raise ValidationFailed("farmer_id must own the listing", code="farmer_listing_mismatch")
        buyer_id = payload.buyer_id
        if buyer_id is None:
            buyer_id = demand.buyer_id if demand is not None else None
        if buyer_id is None and actor.role in BUYER_ROLES:
            buyer_id = actor.id
        if buyer_id is None:
            raise ValidationFailed("buyer_id is required when the caller is not the buyer")
        crop_id = listing.crop_id
        crop_name = listing.crop_name
        default_unit = listing.unit
    else:
        buyer_id = payload.buyer_id or demand.buyer_id
        if buyer_id != demand.buyer_id and not _is_staff(actor):
            raise ValidationFailed("buyer_id must own the demand", code="buyer_demand_mismatch")
        farmer_id = payload.farmer_id
        if farmer_id is None and actor.role in SELLER_ROLES:
            farmer_id = actor.id
        if farmer_id is None:
            raise ValidationFailed("farmer_id is required when the caller is not the farmer")
        crop_id = demand.crop_id
        crop_name = demand.crop_name
        default_unit = demand.unit
    if not _is_staff(actor) and actor.id not in {buyer_id, farmer_id}:
        raise PermissionDenied("Only the buyer or the farmer may create this quote", code="not_quote_party")
    if buyer_id == farmer_id:
        raise ValidationFailed("Buyer and farmer must be different parties", code="same_party")

    return {
        "listing": listing,
        "demand": demand,
        "buyer_id": buyer_id,
        "farmer_id": farmer_id,
        "crop_id": crop_id,
        "crop_name": crop_name,
        "default_unit": default_unit,
    }


# --------------------------------------------------------------------------- #
# Endpoints
# --------------------------------------------------------------------------- #
@router.post("", status_code=201, summary="Create a quotation (either direction)")
def create_quote(payload: QuoteCreate, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_permissions("quote:create"))) -> dict:
    parties = _resolve_parties(db, user, payload)
    unit = (payload.unit or parties["default_unit"] or "kg").strip()
    factor, factor_note = units.kg_per_unit(db, unit, parties["crop_id"], parties["crop_name"])
    quantity_kg = units.to_kg(payload.quantity, unit, factor)
    valid_until = payload.valid_until or (
        utcnow() + timedelta(days=payload.valid_days or 7)
    )
    if valid_until.tzinfo is None:
        valid_until = valid_until.replace(tzinfo=timezone.utc)
    quote = Quote(
        reference=business_reference("quote"),
        demand_id=payload.demand_id,
        listing_id=payload.listing_id,
        buyer_id=parties["buyer_id"],
        farmer_id=parties["farmer_id"],
        crop_id=parties["crop_id"],
        quantity=payload.quantity,
        unit=unit,
        quantity_kg=quantity_kg,
        unit_price=payload.unit_price,
        total_amount=round(payload.quantity * payload.unit_price, 2),
        currency="NGN",
        status=QUOTE_DRAFT,
        valid_until=valid_until,
        terms=payload.terms,
        notes=payload.notes,
        created_by=user.id,
    )
    db.add(quote)
    db.flush()
    meta = client_meta(request)
    audit_record(db, action="quote.created", entity_type="quote", entity_id=quote.id, actor=user,
                 after={**snapshot(quote), "unit_factor": float(factor), "unit_source": factor_note},
                 ip_address=meta.ip, request_id=meta.request_id, user_agent=meta.user_agent)
    db.commit()
    db.refresh(quote)
    return quote_view(db, quote)


@router.get("", summary="List quotations (role scoped, paged)")
def list_quotes(
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("quote:create")),
    params: PageParams = Depends(),
    status: str | None = Query(default=None),
    demand_id: str | None = Query(default=None),
    listing_id: str | None = Query(default=None),
    buyer_id: str | None = Query(default=None),
    farmer_id: str | None = Query(default=None),
) -> dict:
    stmt = select(Quote)
    if not (_is_staff(user) or user.role == "cooperative_manager"):
        stmt = stmt.where(or_(Quote.buyer_id == user.id, Quote.farmer_id == user.id))
    if status:
        stmt = stmt.where(Quote.status == status)
    if demand_id:
        stmt = stmt.where(Quote.demand_id == demand_id)
    if listing_id:
        stmt = stmt.where(Quote.listing_id == listing_id)
    if buyer_id:
        stmt = stmt.where(Quote.buyer_id == buyer_id)
    if farmer_id:
        stmt = stmt.where(Quote.farmer_id == farmer_id)
    stmt = apply_sort(stmt, Quote, params, {"created_at": Quote.created_at, "total_amount": Quote.total_amount,
                                             "valid_until": Quote.valid_until}, default="created_at")
    rows, total = paginate_query(db, stmt, params)
    return {
        "items": [quote_view(db, row) for row in rows],
        "meta": page_meta(total, params).model_dump(),
        "filters": {"status": status, "demand_id": demand_id, "listing_id": listing_id,
                    "buyer_id": buyer_id, "farmer_id": farmer_id},
    }


@router.get("/{quote_id}", summary="Quote detail with expiry check")
def read_quote(quote_id: str, db: Session = Depends(get_db),
               user: User = Depends(require_permissions("quote:create"))) -> dict:
    quote = get_quote(db, quote_id)
    if not _can_view(quote, user):
        raise PermissionDenied("You cannot view this quote", code="not_quote_party")
    if quote.status in (QUOTE_DRAFT, QUOTE_SENT, QUOTE_COUNTERED) and _as_utc(quote.valid_until) \
            and _as_utc(quote.valid_until) < utcnow():
        before = snapshot(quote)
        quote.status = QUOTE_EXPIRED
        audit_record(db, action="quote.expired", entity_type="quote", entity_id=quote.id, actor=user,
                     before=before, after=snapshot(quote))
        db.commit()
        db.refresh(quote)
    data = quote_view(db, quote)
    data["history"] = _history_chain(db, quote)
    return data


@router.post("/{quote_id}/send", summary="Send a draft quote to the counterparty")
def send_quote(quote_id: str, payload: QuoteSend, request: Request, db: Session = Depends(get_db),
               user: User = Depends(require_permissions("quote:respond"))) -> dict:
    quote = get_quote(db, quote_id)
    if not _can_view(quote, user):
        raise PermissionDenied("You cannot send this quote", code="not_quote_party")
    if quote.status not in (QUOTE_DRAFT,):
        raise ConflictError(
            f"Quote {quote.reference} is {quote.status}; only drafts can be sent",
            code="quote_not_sendable",
            details={"allowed_from": [QUOTE_DRAFT]},
        )
    _ensure_not_expired(db, quote, actor=user)
    before = snapshot(quote)
    quote.status = QUOTE_SENT
    quote.valid_until = utcnow() + timedelta(days=payload.valid_days or 7)
    meta = client_meta(request)
    audit_record(db, action="quote.sent", entity_type="quote", entity_id=quote.id, actor=user,
                 before=before, after=snapshot(quote), ip_address=meta.ip, request_id=meta.request_id)
    _notify_quote(db, quote, _counterparty(quote, user), title="New quotation received",
                  body=f"Quote {quote.reference}: {float(quote.quantity):g} {quote.unit} at NGN "
                       f"{float(quote.unit_price):,.2f} ({payload.note or 'awaiting your response'}).",
                  template="sent")
    db.commit()
    db.refresh(quote)
    return quote_view(db, quote)


@router.post("/{quote_id}/accept", summary="Accept a quote (counterparty authorization)")
def accept_quote(quote_id: str, payload: QuoteAccept, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_permissions("quote:respond"))) -> dict:
    quote = get_quote(db, quote_id)
    if not _can_view(quote, user):
        raise PermissionDenied("You cannot accept this quote", code="not_quote_party")
    if quote.status not in (QUOTE_SENT,):
        raise ConflictError(
            f"Quote {quote.reference} is {quote.status}; only sent quotes can be accepted",
            code="quote_not_acceptable",
            details={"allowed_from": [QUOTE_SENT], "quote_status": quote.status},
        )
    responder = _responder_id(quote)
    if user.id != responder and not _is_staff(user):
        raise PermissionDenied(
            "Only the counterparty may accept this quote",
            code="not_quote_responder",
            details={"responder_id": responder},
        )
    _ensure_not_expired(db, quote, actor=user)

    before = snapshot(quote)
    quote.status = QUOTE_ACCEPTED
    quote.answered_at = utcnow()
    meta = client_meta(request)
    audit_record(db, action="quote.accepted", entity_type="quote", entity_id=quote.id, actor=user,
                 before=before, after=snapshot(quote), ip_address=meta.ip, request_id=meta.request_id)

    order_payload = None
    if payload.create_order:
        from app.services import orders as order_service

        listing_id = quote.listing_id or payload.listing_id
        if not listing_id:
            raise ValidationFailed(
                "Quote has no listing; supply listing_id to create an order",
                code="listing_required",
            )
        listing = db.get(ProduceListing, listing_id)
        if listing is not None:  # SQLite returns naive datetimes; see _as_utc
            listing.expires_at = _as_utc(listing.expires_at)
        order_payload = {
            "listing_id": listing_id,
            "quantity": float(quote.quantity),
            "unit": quote.unit,
            "demand_id": quote.demand_id,
            "quote_id": quote.id,
            "delivery_address": payload.delivery_address,
            "logistics_fee": payload.logistics_fee,
            "required_by": payload.required_by,
            "idempotency_key": f"quote:{quote.id}",
        }
    _notify_quote(db, quote, _counterparty(quote, user), title="Quotation accepted",
                  body=f"Quote {quote.reference} was accepted." + (
                      " An order has been created." if order_payload else ""),
                  template="accepted", extra={"note": payload.note})
    db.commit()
    db.refresh(quote)

    result = {"quote": quote_view(db, quote), "order": None}
    if order_payload is not None:
        approved_listing_id = order_payload.get("listing_id")
        order, replayed = order_service.create_order(
            db, actor=user, data={**order_payload, "listing_id": approved_listing_id},
            ip_address=meta.ip, request_id=meta.request_id,
        )
        result["order"] = order_service.order_detail(db, order)
        result["order_replayed"] = replayed
    return result


@router.post("/{quote_id}/reject", summary="Reject a quote")
def reject_quote(quote_id: str, payload: QuoteReject, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_permissions("quote:respond"))) -> dict:
    quote = get_quote(db, quote_id)
    if not _can_view(quote, user):
        raise PermissionDenied("You cannot reject this quote", code="not_quote_party")
    if user.id != _responder_id(quote) and not _is_staff(user):
        raise PermissionDenied("Only the counterparty may reject this quote", code="not_quote_responder")
    if quote.status not in (QUOTE_SENT, QUOTE_COUNTERED):
        raise ConflictError(
            f"Quote {quote.reference} is {quote.status}; it cannot be rejected",
            code="quote_not_rejectable",
        )
    _ensure_not_expired(db, quote, actor=user)
    before = snapshot(quote)
    quote.status = QUOTE_REJECTED
    quote.answered_at = utcnow()
    meta = client_meta(request)
    audit_record(db, action="quote.rejected", entity_type="quote", entity_id=quote.id, actor=user,
                 before=before, after={**snapshot(quote), "reason": payload.reason},
                 ip_address=meta.ip, request_id=meta.request_id)
    _notify_quote(db, quote, _counterparty(quote, user), title="Quotation rejected",
                  body=f"Quote {quote.reference} was rejected. {payload.reason or ''}".strip(),
                  template="rejected")
    db.commit()
    db.refresh(quote)
    return quote_view(db, quote)


@router.post("/{quote_id}/counter", status_code=201, summary="Counter a quote (creates a child quote)")
def counter_quote(quote_id: str, payload: QuoteCounter, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require_permissions("quote:respond"))) -> dict:
    quote = get_quote(db, quote_id)
    if not _can_view(quote, user):
        raise PermissionDenied("You cannot counter this quote", code="not_quote_party")
    if quote.status not in (QUOTE_SENT, QUOTE_COUNTERED):
        raise ConflictError(
            f"Quote {quote.reference} is {quote.status}; only sent or countered quotes can be countered",
            code="quote_not_counterable",
        )
    _ensure_not_expired(db, quote, actor=user)

    # Cycle-safe parent walk (defensive against malformed data).
    seen: set[str] = set()
    cursor = quote
    depth = 0
    while cursor is not None and depth <= MAX_COUNTER_DEPTH:
        if cursor.id in seen:
            raise ConflictError("Quote counter chain contains a cycle", code="quote_cycle")
        seen.add(cursor.id)
        cursor = db.get(Quote, cursor.parent_quote_id) if cursor.parent_quote_id else None
        depth += 1
    if depth > MAX_COUNTER_DEPTH:
        raise ConflictError(
            f"Counter-offer chain exceeds {MAX_COUNTER_DEPTH} rounds",
            code="quote_chain_too_deep",
        )

    unit = (payload.unit or quote.unit or "kg").strip()
    factor, factor_note = units.kg_per_unit(db, unit, quote.crop_id, None)
    quantity = float(payload.quantity if payload.quantity is not None else quote.quantity)
    quantity_kg = units.to_kg(quantity, unit, factor)
    valid_until = payload.valid_until or (utcnow() + timedelta(days=payload.valid_days or 7))
    if valid_until.tzinfo is None:
        valid_until = valid_until.replace(tzinfo=timezone.utc)

    child = Quote(
        reference=business_reference("quote"),
        demand_id=quote.demand_id,
        listing_id=quote.listing_id,
        buyer_id=quote.buyer_id,
        farmer_id=quote.farmer_id,
        crop_id=quote.crop_id,
        quantity=quantity,
        unit=unit,
        quantity_kg=quantity_kg,
        unit_price=payload.unit_price,
        total_amount=round(quantity * payload.unit_price, 2),
        currency=quote.currency,
        status=QUOTE_SENT,
        valid_until=valid_until,
        terms=payload.terms or quote.terms,
        notes=payload.notes,
        parent_quote_id=quote.id,
        created_by=user.id,
    )
    db.add(child)
    before = snapshot(quote)
    quote.status = QUOTE_COUNTERED
    quote.answered_at = utcnow()
    db.flush()
    meta = client_meta(request)
    audit_record(db, action="quote.countered", entity_type="quote", entity_id=quote.id, actor=user,
                 before=before, after={**snapshot(quote), "child_quote_id": child.id},
                 ip_address=meta.ip, request_id=meta.request_id)
    audit_record(db, action="quote.counter_created", entity_type="quote", entity_id=child.id, actor=user,
                 after={**snapshot(child), "unit_factor": float(factor), "unit_source": factor_note},
                 ip_address=meta.ip, request_id=meta.request_id)
    _notify_quote(db, child, _counterparty(child, user), title="Counter-offer received",
                  body=f"Counter-offer {child.reference}: {quantity:g} {unit} at NGN "
                       f"{payload.unit_price:,.2f}.",
                  template="countered")
    db.commit()
    db.refresh(child)
    return quote_view(db, child)


def _history_chain(db: Session, quote: Quote) -> dict:
    ancestors: list[Quote] = []
    seen = {quote.id}
    cursor = db.get(Quote, quote.parent_quote_id) if quote.parent_quote_id else None
    while cursor is not None and cursor.id not in seen and len(ancestors) < MAX_COUNTER_DEPTH:
        seen.add(cursor.id)
        ancestors.append(cursor)
        cursor = db.get(Quote, cursor.parent_quote_id) if cursor.parent_quote_id else None
    root = ancestors[-1] if ancestors else quote

    chain: list[Quote] = []
    queue: list[str] = [root.id]
    visited: set[str] = set()
    while queue and len(chain) < 200:
        current = queue.pop(0)
        if current in visited:
            continue
        visited.add(current)
        node = db.get(Quote, current)
        if node is None:
            continue
        chain.append(node)
        children = db.execute(select(Quote.id).where(Quote.parent_quote_id == node.id)).scalars().all()
        queue.extend(children)
    chain.sort(key=lambda q: q.created_at or utcnow())
    return {
        "root_id": quote.id,
        "chain_root_quote_id": root.id,
        "depth": len(ancestors),
        "length": len(chain),
        "chain": [
            {
                "id": node.id,
                "reference": node.reference,
                "parent_quote_id": node.parent_quote_id,
                "status": node.status,
                "quantity": float(node.quantity or 0),
                "unit": node.unit,
                "unit_price": float(node.unit_price or 0),
                "total_amount": float(node.total_amount or 0),
                "created_by": node.created_by,
                "created_at": node.created_at.isoformat() if node.created_at else None,
                "valid_until": node.valid_until.isoformat() if node.valid_until else None,
            }
            for node in chain
        ],
    }


@router.get("/{quote_id}/history", summary="Full counter-offer chain for a quote")
def quote_history(quote_id: str, db: Session = Depends(get_db),
                  user: User = Depends(require_permissions("quote:create"))) -> dict:
    quote = get_quote(db, quote_id)
    if not _can_view(quote, user):
        raise PermissionDenied("You cannot view this quote history", code="not_quote_party")
    return _history_chain(db, quote)
