"""Demand request endpoints: CRUD, role-scoped listing, matches, quotes, recurrence, aggregation.

Exports ``expire_demands(db)`` for scheduled jobs (the demand analogue of the
listing expiry helper).
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from dateutil.relativedelta import relativedelta
from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.constants import (
    BUYER_ROLES,
    DEMAND_CANCELLED,
    DEMAND_EXPIRED,
    DEMAND_FULFILLED,
    DEMAND_MATCHED,
    DEMAND_OPEN,
    DEMAND_STATUSES,
    SELLER_ROLES,
    STAFF_ROLES,
)
from app.core.db import get_db
from app.core.deps import client_meta, get_current_user, require_permissions
from app.core.errors import ConflictError, NotFoundError, PermissionDenied, ValidationFailed
from app.core.pagination import Page, PageMeta, PageParams, page_meta, paginate_query
from app.models import Crop, DemandRequest, Match, Quote, User, utcnow
from app.schemas.demand import (
    DemandCloseIn,
    DemandCreate,
    DemandMatchOut,
    DemandOut,
    DemandSummaryOut,
    DemandSummaryRow,
    DemandUpdate,
    QuoteRowOut,
    RecurrenceIn,
    RecurrenceOut,
)
from app.services import audit, matching, units as unit_service
from app.services.geo import resolve_coordinates
from app.services.ids import business_reference
from app.services.notifications import notify

router = APIRouter()

DEFAULT_EXPIRY_DAYS = 14


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _meta(meta) -> dict:
    return {"ip_address": meta.ip, "user_agent": meta.user_agent, "request_id": meta.request_id}


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _remaining_kg(demand: DemandRequest) -> float:
    return round(max(float(demand.quantity_kg or 0) - float(demand.quantity_fulfilled_kg or 0), 0.0), 3)


def parse_recurrence(rule: str) -> dict[str, Any]:
    """Parse a human or RFC5545-lite recurrence rule into frequency + interval."""
    raw = (rule or "").strip().lower()
    if not raw:
        raise ValidationFailed("recurrence_rule is required", code="invalid_recurrence")
    aliases = {"daily": ("day", 1), "every day": ("day", 1), "weekly": ("week", 1), "every week": ("week", 1),
               "biweekly": ("week", 2), "fortnightly": ("week", 2), "monthly": ("month", 1),
               "every month": ("month", 1), "quarterly": ("month", 3), "yearly": ("year", 1),
               "annually": ("year", 1)}
    if raw in aliases:
        unit, interval = aliases[raw]
        return {"frequency": unit, "interval": interval, "normalized": f"every {interval} {unit}(s)",
                "source_rule": rule}

    freq_map = {"DAILY": "day", "WEEKLY": "week", "MONTHLY": "month", "YEARLY": "year"}
    freq_match = re.search(r"freq=([a-z]+)", raw)
    interval_match = re.search(r"interval=(\d+)", raw)
    if freq_match and freq_match.group(1).upper() in freq_map:
        unit = freq_map[freq_match.group(1).upper()]
        interval = int(interval_match.group(1)) if interval_match else 1
        return {"frequency": unit, "interval": max(interval, 1),
                "normalized": f"every {max(interval, 1)} {unit}(s)", "source_rule": rule}

    match = re.search(r"(?:every\s*)?(\d+)\s*(day|days|week|weeks|month|months|year|years)", raw)
    if match:
        unit = match.group(2).rstrip("s")
    else:
        unit_match = re.search(r"\b(day|week|month|year)", raw)
        if not unit_match:
            raise ValidationFailed(
                f"Could not parse recurrence rule '{rule}'; try 'weekly', 'every 3 days' or FREQ=MONTHLY",
                code="invalid_recurrence",
            )
        unit = unit_match.group(1)
    interval = int(match.group(1)) if match else 1
    return {"frequency": unit, "interval": max(interval, 1), "normalized": f"every {max(interval, 1)} {unit}(s)",
            "source_rule": rule}


def next_occurrence(rule: str, base: date) -> tuple[date, date]:
    parsed = parse_recurrence(rule)
    delta = {"day": lambda n: timedelta(days=n), "week": lambda n: timedelta(weeks=n),
             "month": lambda n: relativedelta(months=n), "year": lambda n: relativedelta(years=n)}[parsed["frequency"]]
    first = base + delta(parsed["interval"])
    second = first + delta(parsed["interval"])
    return first, second


def _demand_out(demand: DemandRequest, db: Session, *, include_matches: bool = True) -> DemandOut:
    out = DemandOut.model_validate(demand)
    out.quantity_remaining_kg = _remaining_kg(demand)
    buyer = db.get(User, demand.buyer_id)
    out.buyer_name = buyer.full_name if buyer else None
    if demand.is_recurring and demand.recurrence_rule:
        base = demand.required_by or (demand.created_at.date() if demand.created_at else date.today())
        try:
            out.next_occurrence = next_occurrence(demand.recurrence_rule, base)[0]
        except ValidationFailed:
            out.next_occurrence = None
    if include_matches:
        out.matches_count = int(db.execute(
            select(func.count()).select_from(Match).where(Match.demand_id == demand.id)
        ).scalar() or 0)
    return out


def get_demand_or_404(db: Session, demand_id: str) -> DemandRequest:
    demand = db.get(DemandRequest, demand_id)
    if demand is None:
        demand = db.execute(
            select(DemandRequest).where(DemandRequest.reference == demand_id)
        ).scalar_one_or_none()
    if demand is None:
        raise NotFoundError("Demand request not found", code="demand_not_found")
    return demand


def _require_owner(demand: DemandRequest, user: User) -> None:
    if demand.buyer_id != user.id and user.role not in STAFF_ROLES:
        raise PermissionDenied("You do not own this demand request", code="not_demand_owner")


def _resolve_location(user: User, state: str | None, lga: str | None, lat: float | None, lon: float | None):
    state = state or user.state
    lga = lga or user.lga
    if lat is not None and lon is not None:
        return state, lga, lat, lon
    resolved = resolve_coordinates(state, lga)
    if resolved:
        return state, lga, resolved[0], resolved[1]
    return state, lga, None, None


# --------------------------------------------------------------------------- #
# create / list
# --------------------------------------------------------------------------- #
@router.post("", response_model=DemandOut, status_code=201, summary="Create a demand request")
def create_demand(payload: DemandCreate, user: User = Depends(require_permissions("demand:create")),
                  db: Session = Depends(get_db), meta=Depends(client_meta)):
    crop = db.get(Crop, payload.crop_id)
    if crop is None:
        crop = db.execute(select(Crop).where(func.lower(Crop.name) == payload.crop_id.lower())).scalar_one_or_none()
    if crop is None:
        raise NotFoundError("Crop not found", code="crop_not_found")

    factor, _ = unit_service.kg_per_unit(db, payload.unit, crop.id, crop.name)
    quantity_kg = unit_service.to_kg(payload.quantity, payload.unit, factor)
    state, lga, lat, lon = _resolve_location(user, payload.state, payload.lga, payload.latitude, payload.longitude)
    now = utcnow()
    expires_at = now + timedelta(days=payload.expires_in_days or DEFAULT_EXPIRY_DAYS)

    if payload.is_recurring:
        if not payload.recurrence_rule:
            raise ValidationFailed("recurrence_rule is required when is_recurring is true",
                                   code="invalid_recurrence")
        parse_recurrence(payload.recurrence_rule)

    demand = DemandRequest(
        reference=business_reference("demand"),
        buyer_id=user.id,
        crop_id=crop.id,
        crop_name=crop.name,
        crop_variety=payload.crop_variety,
        quantity=payload.quantity,
        unit=payload.unit,
        quantity_kg=quantity_kg,
        quantity_fulfilled_kg=0,
        quality_grade_min=payload.quality_grade_min.upper() if payload.quality_grade_min else None,
        max_unit_price=payload.max_unit_price,
        budget_min=payload.budget_min,
        budget_max=payload.budget_max,
        currency="NGN",
        delivery_address=payload.delivery_address,
        latitude=lat,
        longitude=lon,
        state=state,
        lga=lga,
        required_by=payload.required_by,
        is_recurring=payload.is_recurring,
        recurrence_rule=payload.recurrence_rule,
        status=DEMAND_OPEN,
        notes=payload.notes,
        is_demo=False,
        expires_at=expires_at,
    )
    db.add(demand)
    db.flush()
    audit.record(db, action="demand.created", entity_type="demand_request", entity_id=demand.id, actor=user,
                 after=audit.snapshot(demand), **_meta(meta))
    db.commit()
    db.refresh(demand)
    return _demand_out(demand, db)


@router.get("", response_model=Page[DemandOut], summary="List demand requests (role-scoped)")
def list_demands(
    params: PageParams = Depends(),
    crop_id: str | None = Query(default=None),
    state: str | None = Query(default=None),
    status: str | None = Query(default=None),
    buyer_id: str | None = Query(default=None),
    required_before: date | None = Query(default=None),
    q: str | None = Query(default=None),
    user: User = Depends(require_permissions("demand:read")),
    db: Session = Depends(get_db),
):
    stmt = select(DemandRequest)
    scope = "all"
    if user.role in STAFF_ROLES:
        pass
    elif user.role in BUYER_ROLES:
        if buyer_id and buyer_id != user.id:
            # Other buyers' demands are not visible unless the role holds demand:read_all
            from app.core.deps import user_permissions

            if "demand:read_all" not in user_permissions(db, user):
                raise PermissionDenied("Only wholesalers/cooperative managers may read other buyers' demand",
                                       code="missing_permission")
        stmt = stmt.where(DemandRequest.buyer_id == (buyer_id or user.id))
        scope = "own"
    elif user.role in SELLER_ROLES:
        stmt = stmt.where(DemandRequest.status.in_([DEMAND_OPEN, DEMAND_MATCHED]))
        scope = "open_marketplace"
    else:
        stmt = stmt.where(DemandRequest.buyer_id == user.id)
        scope = "own"

    if crop_id:
        stmt = stmt.where(DemandRequest.crop_id == crop_id)
    if state:
        stmt = stmt.where(func.lower(DemandRequest.state) == state.lower())
    if status:
        wanted = [s.strip() for s in status.split(",") if s.strip()]
        unknown = [s for s in wanted if s not in DEMAND_STATUSES]
        if unknown:
            raise ValidationFailed(f"Unknown demand status: {', '.join(unknown)}", code="invalid_status")
        stmt = stmt.where(DemandRequest.status.in_(wanted))
    if required_before:
        stmt = stmt.where(DemandRequest.required_by.is_not(None), DemandRequest.required_by <= required_before)
    if q:
        term = f"%{q.strip()}%"
        stmt = stmt.where(or_(DemandRequest.crop_name.ilike(term), DemandRequest.reference.ilike(term),
                              DemandRequest.notes.ilike(term)))
    stmt = stmt.order_by(DemandRequest.created_at.desc())
    rows, total = paginate_query(db, stmt, params)
    return Page[DemandOut](items=[_demand_out(row, db, include_matches=False) for row in rows],
                           meta=page_meta(total, params),
                           filters={"crop_id": crop_id, "state": state, "status": status, "buyer_id": buyer_id,
                                    "required_before": required_before, "scope": scope})


@router.get("/mine", response_model=Page[DemandOut], summary="My demand requests")
def my_demands(params: PageParams = Depends(), status: str | None = Query(default=None),
               user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    stmt = select(DemandRequest).where(DemandRequest.buyer_id == user.id)
    if status:
        stmt = stmt.where(DemandRequest.status.in_([s.strip() for s in status.split(",") if s.strip()]))
    stmt = stmt.order_by(DemandRequest.created_at.desc())
    rows, total = paginate_query(db, stmt, params)
    return Page[DemandOut](items=[_demand_out(row, db) for row in rows], meta=page_meta(total, params),
                           filters={"status": status})


@router.get("/recurring", response_model=Page[DemandOut], summary="Recurring demand templates")
def recurring_templates(params: PageParams = Depends(), status: str | None = Query(default=None),
                        user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """List persisted recurring templates (own templates, all for staff)."""
    stmt = select(DemandRequest).where(DemandRequest.is_recurring.is_(True))
    if user.role not in STAFF_ROLES:
        stmt = stmt.where(DemandRequest.buyer_id == user.id)
    if status:
        wanted = [s.strip() for s in status.split(",") if s.strip()]
        unknown = [s for s in wanted if s not in DEMAND_STATUSES]
        if unknown:
            raise ValidationFailed(f"Unknown demand status: {', '.join(unknown)}", code="invalid_status")
        stmt = stmt.where(DemandRequest.status.in_(wanted))
    stmt = stmt.order_by(DemandRequest.created_at.desc())
    rows, total = paginate_query(db, stmt, params)
    return Page[DemandOut](items=[_demand_out(row, db, include_matches=False) for row in rows],
                           meta=page_meta(total, params),
                           filters={"status": status, "scope": "all" if user.role in STAFF_ROLES else "own"})


@router.get("/meta/summary", response_model=DemandSummaryOut, summary="Aggregate open demand by crop/state")
def demand_summary(crop_id: str | None = Query(default=None), state: str | None = Query(default=None),
                   user: User = Depends(require_permissions("demand:read")), db: Session = Depends(get_db)):
    stmt = (
        select(
            DemandRequest.crop_id,
            DemandRequest.crop_name,
            DemandRequest.state,
            func.count().label("demand_count"),
            func.coalesce(func.sum(DemandRequest.quantity_kg), 0).label("quantity_kg"),
            func.coalesce(
                func.sum(DemandRequest.quantity_kg - DemandRequest.quantity_fulfilled_kg), 0
            ).label("remaining_kg"),
            func.count(func.distinct(DemandRequest.buyer_id)).label("buyers"),
            func.min(DemandRequest.required_by).label("earliest_required_by"),
        )
        .where(DemandRequest.status.in_([DEMAND_OPEN, DEMAND_MATCHED]))
        .group_by(DemandRequest.crop_id, DemandRequest.crop_name, DemandRequest.state)
    )
    if crop_id:
        stmt = stmt.where(DemandRequest.crop_id == crop_id)
    if state:
        stmt = stmt.where(func.lower(DemandRequest.state) == state.lower())
    rows = db.execute(stmt.order_by(func.sum(DemandRequest.quantity_kg).desc())).all()
    items = [
        DemandSummaryRow(
            crop_id=row.crop_id, crop_name=row.crop_name, state=row.state, demand_count=int(row.demand_count),
            quantity_kg=round(float(row.quantity_kg or 0), 3), remaining_kg=round(float(row.remaining_kg or 0), 3),
            buyers=int(row.buyers), earliest_required_by=row.earliest_required_by,
        )
        for row in rows
    ]
    totals = {
        "demand_count": sum(i.demand_count for i in items),
        "quantity_kg": round(sum(i.quantity_kg for i in items), 3),
        "remaining_kg": round(sum(i.remaining_kg for i in items), 3),
        "crops": len({i.crop_id for i in items}),
        "states": len({i.state for i in items}),
    }
    return DemandSummaryOut(rows=items, totals=totals, filters={"crop_id": crop_id, "state": state})


# --------------------------------------------------------------------------- #
# detail, update, close, recurrence, matches, quotes
# --------------------------------------------------------------------------- #
@router.get("/{demand_id}", response_model=DemandOut, summary="Demand detail")
def get_demand(demand_id: str, user: User = Depends(require_permissions("demand:read")),
               db: Session = Depends(get_db)):
    demand = get_demand_or_404(db, demand_id)
    if user.role not in STAFF_ROLES and user.role not in SELLER_ROLES and demand.buyer_id != user.id:
        raise PermissionDenied("Demand is not visible to this account", code="not_demand_owner")
    return _demand_out(demand, db)


@router.patch("/{demand_id}", response_model=DemandOut, summary="Update a demand request")
def update_demand(demand_id: str, payload: DemandUpdate, user: User = Depends(get_current_user),
                  db: Session = Depends(get_db), meta=Depends(client_meta)):
    demand = get_demand_or_404(db, demand_id)
    _require_owner(demand, user)
    if demand.status in (DEMAND_FULFILLED, DEMAND_CANCELLED, DEMAND_EXPIRED):
        raise ConflictError(f"Demand in status '{demand.status}' can no longer be edited",
                            code="invalid_status_transition")
    before = audit.snapshot(demand)
    data = payload.model_dump(exclude_unset=True)
    if "status" in data:
        if data["status"] not in DEMAND_STATUSES:
            raise ValidationFailed(f"Unknown demand status '{data['status']}'", code="invalid_status")
        demand.status = data.pop("status")
    if "quantity" in data or "unit" in data:
        quantity = float(data.get("quantity", demand.quantity))
        unit = data.get("unit", demand.unit)
        crop = db.get(Crop, demand.crop_id)
        factor, _ = unit_service.kg_per_unit(db, unit, demand.crop_id, crop.name if crop else demand.crop_name)
        if unit_service.to_kg(quantity, unit, factor) < float(demand.quantity_fulfilled_kg or 0):
            raise ValidationFailed("Quantity cannot be below the already fulfilled quantity",
                                   code="quantity_below_fulfilled")
        demand.quantity = quantity
        demand.unit = unit
        demand.quantity_kg = unit_service.to_kg(quantity, unit, factor)
    if {"state", "lga", "latitude", "longitude"} & set(data):
        state, lga, lat, lon = _resolve_location(user, data.get("state", demand.state),
                                                 data.get("lga", demand.lga),
                                                 data.get("latitude", demand.latitude),
                                                 data.get("longitude", demand.longitude))
        demand.state, demand.lga, demand.latitude, demand.longitude = state, lga, lat, lon
    for field in ("quality_grade_min", "max_unit_price", "budget_min", "budget_max", "delivery_address",
                  "required_by", "notes"):
        if field in data:
            setattr(demand, field, data[field])
    audit.record(db, action="demand.updated", entity_type="demand_request", entity_id=demand.id, actor=user,
                 before=before, after=audit.snapshot(demand), **_meta(meta))
    db.commit()
    db.refresh(demand)
    return _demand_out(demand, db)


@router.post("/{demand_id}/close", response_model=DemandOut, summary="Close, fulfil or expire a demand")
def close_demand(demand_id: str, payload: DemandCloseIn | None = None, user: User = Depends(get_current_user),
                 db: Session = Depends(get_db), meta=Depends(client_meta)):
    demand = get_demand_or_404(db, demand_id)
    _require_owner(demand, user)
    payload = payload or DemandCloseIn()
    if demand.status in (DEMAND_CANCELLED, DEMAND_EXPIRED) and payload.status == demand.status:
        raise ConflictError(f"Demand is already '{demand.status}'", code="already_closed")
    before = {"status": demand.status}
    demand.status = payload.status
    if payload.status == DEMAND_FULFILLED:
        demand.quantity_fulfilled_kg = demand.quantity_kg
    audit.record(db, action=f"demand.{payload.status}", entity_type="demand_request", entity_id=demand.id,
                 actor=user, before=before, after={"status": demand.status, "reason": payload.reason}, **_meta(meta))
    db.commit()
    db.refresh(demand)
    return _demand_out(demand, db)


@router.post("/{demand_id}/recurring", response_model=RecurrenceOut, summary="Set a recurring demand template")
def set_recurring(demand_id: str, payload: RecurrenceIn, user: User = Depends(get_current_user),
                  db: Session = Depends(get_db), meta=Depends(client_meta)):
    demand = get_demand_or_404(db, demand_id)
    _require_owner(demand, user)
    parsed = parse_recurrence(payload.recurrence_rule)
    base = payload.required_by or demand.required_by or date.today()
    first, second = next_occurrence(payload.recurrence_rule, base)
    demand.is_recurring = True
    demand.recurrence_rule = payload.recurrence_rule
    if payload.required_by:
        demand.required_by = payload.required_by
    audit.record(db, action="demand.recurrence_set", entity_type="demand_request", entity_id=demand.id,
                 actor=user, after={"recurrence_rule": payload.recurrence_rule, "next_occurrence": first.isoformat(),
                                    "parsed": parsed}, **_meta(meta))
    db.commit()
    return RecurrenceOut(demand_id=demand.id, is_recurring=True, recurrence_rule=payload.recurrence_rule,
                         next_occurrence=first, following_occurrence=second, parsed=parsed)


@router.get("/{demand_id}/matches", response_model=Page[DemandMatchOut],
            summary="Ranked listing matches for a demand (explainable)")
def demand_matches(demand_id: str, limit: int = Query(default=10, ge=1, le=50),
                   min_score: float = Query(default=0.0, ge=0, le=100),
                   user: User = Depends(require_permissions("match:read")), db: Session = Depends(get_db)):
    demand = get_demand_or_404(db, demand_id)
    if user.role not in STAFF_ROLES and user.role not in SELLER_ROLES and demand.buyer_id != user.id:
        raise PermissionDenied("Demand is not visible to this account", code="not_demand_owner")
    ranked = matching.rank_matches(db, demand=demand, limit=limit, min_score=min_score)
    items = [
        DemandMatchOut(
            match_id=None,
            demand_id=demand.id,
            demand_reference=demand.reference,
            listing_id=item["listing"].id,
            listing_reference=item["listing"].reference,
            listing_crop=item["listing"].crop_name,
            farmer_id=item["listing"].farmer_id,
            score=item["score"],
            feasible=item["feasible"],
            distance_km=item["distance_km"],
            components=item["components"],
            weights=item["weights"],
            detail=item["detail"],
            blockers=item["blockers"],
            explanation=item["explanation"],
        )
        for item in ranked
    ]
    total = len(items)
    return Page[DemandMatchOut](
        items=items,
        meta=PageMeta(page=1, per_page=limit, total=total, pages=(total + limit - 1) // limit if limit else 0,
                      has_next=False, has_prev=False),
        filters={"demand_id": demand.id, "limit": limit, "min_score": min_score, "persisted": False},
    )


@router.get("/{demand_id}/quotes", response_model=Page[QuoteRowOut], summary="Quotes attached to a demand")
def demand_quotes(demand_id: str, params: PageParams = Depends(), status: str | None = Query(default=None),
                  user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    demand = get_demand_or_404(db, demand_id)
    stmt = select(Quote).where(Quote.demand_id == demand.id)
    if user.role in STAFF_ROLES or demand.buyer_id == user.id:
        pass
    elif user.role in SELLER_ROLES:
        stmt = stmt.where(or_(Quote.farmer_id == user.id, Quote.buyer_id == user.id))
    else:
        raise PermissionDenied("Quotes are not visible to this account", code="not_demand_owner")
    if status:
        stmt = stmt.where(Quote.status == status)
    stmt = stmt.order_by(Quote.created_at.desc())
    rows, total = paginate_query(db, stmt, params)
    return Page[QuoteRowOut](items=[QuoteRowOut.model_validate(row) for row in rows],
                             meta=page_meta(total, params), filters={"status": status, "demand_id": demand.id})


# --------------------------------------------------------------------------- #
# expiry helper
# --------------------------------------------------------------------------- #
def expire_demands(db: Session, *, now: datetime | None = None) -> dict[str, Any]:
    """Mark demands past ``expires_at``/``required_by`` as expired. Call from a job."""
    now = _aware(now) or utcnow()
    today = now.date()
    rows = db.execute(
        select(DemandRequest).where(
            DemandRequest.status.in_([DEMAND_OPEN, DEMAND_MATCHED]),
            or_(
                DemandRequest.expires_at.is_not(None) & (DemandRequest.expires_at < now),
                DemandRequest.required_by.is_not(None) & (DemandRequest.required_by < today),
            ),
        )
    ).scalars().all()
    for demand in rows:
        demand.status = DEMAND_EXPIRED
    db.flush()
    if rows:
        notify(
            db, user=rows[0].buyer_id, title="Demand requests expired",
            body=f"{len(rows)} demand request(s) passed their required-by date and were marked expired.",
            category="alerts", channels=("in_app",), template="demand.expired",
            payload={"demand_ids": [d.id for d in rows]}, dedupe_key=f"demand-expiry:{today.isoformat()}",
        )
    return {"expired": len(rows), "checked_at": now.isoformat()}
