"""Buyer endpoints: profile, staff verification and analytics."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.constants import (
    BUYER_ROLES,
    DEMAND_OPEN,
    STAFF_ROLES,
    VERIFICATION_PENDING,
    VERIFICATION_VERIFIED,
)
from app.core.db import get_db
from app.core.deps import client_meta, get_current_user, require_permissions
from app.core.errors import ConflictError, NotFoundError, PermissionDenied
from app.core.pagination import Page, PageParams, page_meta, paginate_query
from app.models import BuyerProfile, DemandRequest, Order, Quote, User, utcnow
from app.schemas.auth import UserPublic
from app.schemas.buyers import BuyerAnalyticsOut, BuyerProfileIn, BuyerProfileOut, BuyerProfileUpdate
from app.schemas.farmers import VerificationIn, VerificationOut
from app.services import audit
from app.services.privacy import public_user_view
from app.services.notifications import notify

router = APIRouter()

BUYER_CAPABLE_ROLES = tuple(BUYER_ROLES) + ()


def _meta(meta) -> dict:
    return {"ip_address": meta.ip, "user_agent": meta.user_agent, "request_id": meta.request_id}


def _get_profile(db: Session, buyer_id: str) -> BuyerProfile:
    profile = db.get(BuyerProfile, buyer_id)
    if profile is None:
        profile = db.execute(select(BuyerProfile).where(BuyerProfile.user_id == buyer_id)).scalar_one_or_none()
    if profile is None:
        raise NotFoundError("Buyer profile not found", code="buyer_not_found")
    return profile


def _require_my_profile(db: Session, user: User) -> BuyerProfile:
    profile = db.execute(select(BuyerProfile).where(BuyerProfile.user_id == user.id)).scalar_one_or_none()
    if profile is None:
        raise NotFoundError("No buyer profile for this account; POST /buyers first", code="buyer_profile_missing")
    return profile


def _out(db: Session, profile: BuyerProfile, viewer: User | None = None) -> BuyerProfileOut:
    out = BuyerProfileOut.model_validate(profile)
    user = db.get(User, profile.user_id)
    if user is not None:
        out.user = public_user_view(user, viewer)
    return out


@router.post("", response_model=BuyerProfileOut, status_code=201, summary="Create a buyer profile")
def create_buyer(payload: BuyerProfileIn, user: User = Depends(get_current_user),
                 db: Session = Depends(get_db), meta=Depends(client_meta)):
    target = user
    if payload.user_id and payload.user_id != user.id:
        if user.role not in STAFF_ROLES:
            raise PermissionDenied("Only staff may create a profile for another user", code="staff_only")
        target = db.get(User, payload.user_id)
        if target is None:
            raise NotFoundError("User not found", code="user_not_found")
    elif user.role not in BUYER_CAPABLE_ROLES + tuple(STAFF_ROLES):
        raise PermissionDenied("Only buyer accounts hold buyer profiles", code="role_not_allowed")

    existing = db.execute(select(BuyerProfile).where(BuyerProfile.user_id == target.id)).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("A buyer profile already exists for this account", code="buyer_profile_exists")

    profile = BuyerProfile(
        user_id=target.id,
        business_name=(payload.business_name or target.full_name)[:160],
        business_type=payload.business_type or target.role,
        registration_number=payload.registration_number,
        state=payload.state or target.state or "Kwara",
        lga=payload.lga or target.lga,
        delivery_address=payload.delivery_address,
        latitude=payload.latitude,
        longitude=payload.longitude,
        credit_terms=payload.credit_terms,
        monthly_volume_kg=payload.monthly_volume_kg,
        verification_status=target.verification_status or VERIFICATION_PENDING,
    )
    db.add(profile)
    db.flush()
    audit.record(db, action="buyer.profile_created", entity_type="buyer_profile", entity_id=profile.id,
                 actor=user, after=audit.snapshot(profile), **_meta(meta))
    db.commit()
    db.refresh(profile)
    return _out(db, profile, viewer=user)


@router.get("", response_model=Page[BuyerProfileOut], summary="List buyer profiles (staff: all, buyer: own)")
def list_buyers(params: PageParams = Depends(), state: str | None = Query(default=None),
                verification_status: str | None = Query(default=None), q: str | None = Query(default=None),
                user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    stmt = select(BuyerProfile)
    if user.role not in STAFF_ROLES:
        stmt = stmt.where(BuyerProfile.user_id == user.id)
    if state:
        stmt = stmt.where(BuyerProfile.state == state)
    if verification_status:
        stmt = stmt.where(BuyerProfile.verification_status == verification_status)
    if q:
        stmt = stmt.where(BuyerProfile.business_name.ilike(f"%{q.strip()}%"))
    stmt = stmt.order_by(BuyerProfile.created_at.desc())
    rows, total = paginate_query(db, stmt, params)
    return Page[BuyerProfileOut](items=[_out(db, row, viewer=user) for row in rows], meta=page_meta(total, params),
                                 filters={"state": state, "verification_status": verification_status, "q": q})


@router.get("/me", response_model=BuyerProfileOut, summary="My buyer profile")
def read_my_profile(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _out(db, _require_my_profile(db, user), viewer=user)


@router.patch("/me", response_model=BuyerProfileOut, summary="Update my buyer profile")
def update_my_profile(payload: BuyerProfileUpdate, user: User = Depends(get_current_user),
                      db: Session = Depends(get_db), meta=Depends(client_meta)):
    profile = _require_my_profile(db, user)
    before = audit.snapshot(profile)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(profile, field, value)
    audit.record(db, action="buyer.profile_updated", entity_type="buyer_profile", entity_id=profile.id,
                 actor=user, before=before, after=audit.snapshot(profile), **_meta(meta))
    db.commit()
    db.refresh(profile)
    return _out(db, profile, viewer=user)


@router.get("/me/analytics", response_model=BuyerAnalyticsOut, summary="Buyer analytics from demand and orders")
def my_analytics(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    profile = _require_my_profile(db, user)

    demands_total = int(db.execute(
        select(func.count()).select_from(DemandRequest).where(DemandRequest.buyer_id == user.id)
    ).scalar() or 0)
    open_demands = int(db.execute(
        select(func.count()).select_from(DemandRequest).where(
            DemandRequest.buyer_id == user.id, DemandRequest.status == DEMAND_OPEN
        )
    ).scalar() or 0)
    demand_quantity = float(db.execute(
        select(func.coalesce(func.sum(DemandRequest.quantity_kg), 0)).where(DemandRequest.buyer_id == user.id)
    ).scalar() or 0)
    fulfilled_kg = float(db.execute(
        select(func.coalesce(func.sum(DemandRequest.quantity_fulfilled_kg), 0)).where(
            DemandRequest.buyer_id == user.id
        )
    ).scalar() or 0)
    orders_total = int(db.execute(
        select(func.count()).select_from(Order).where(Order.buyer_id == user.id)
    ).scalar() or 0)
    orders_completed = int(db.execute(
        select(func.count()).select_from(Order).where(Order.buyer_id == user.id, Order.status == "completed")
    ).scalar() or 0)
    spend = float(db.execute(
        select(func.coalesce(func.sum(Order.total_amount), 0)).where(
            Order.buyer_id == user.id, Order.status != "cancelled"
        )
    ).scalar() or 0)
    spend_completed = float(db.execute(
        select(func.coalesce(func.sum(Order.total_amount), 0)).where(
            Order.buyer_id == user.id, Order.status == "completed"
        )
    ).scalar() or 0)
    quotes_total = int(db.execute(
        select(func.count()).select_from(Quote).where(Quote.buyer_id == user.id)
    ).scalar() or 0)

    return BuyerAnalyticsOut(
        buyer_id=user.id,
        open_demands=open_demands,
        demands_total=demands_total,
        demand_quantity_kg=round(demand_quantity, 3),
        fulfilled_quantity_kg=round(fulfilled_kg, 3),
        orders_total=orders_total,
        orders_completed=orders_completed,
        spend_ngn=round(spend, 2),
        spend_completed_ngn=round(spend_completed, 2),
        quotes_total=quotes_total,
        verified=profile.verification_status == VERIFICATION_VERIFIED,
        sources={
            "open_demands": "demand_requests with status='open' for this buyer",
            "fulfilled_kg": "sum(demand_requests.quantity_fulfilled_kg)",
            "orders": "orders rows for this buyer (cancelled excluded from spend)",
            "spend_ngn": "sum(orders.total_amount) in NGN",
        },
    )


@router.post("/{buyer_id}/verify", response_model=VerificationOut, summary="Verify a buyer (staff)")
def verify_buyer(buyer_id: str, payload: VerificationIn,
                 user: User = Depends(require_permissions("admin:verify")),
                 db: Session = Depends(get_db), meta=Depends(client_meta)):
    profile = _get_profile(db, buyer_id)
    before = audit.snapshot(profile, ["verification_status", "verified_by", "verified_at"])
    profile.verification_status = payload.status
    profile.verified_by = user.id
    profile.verified_at = utcnow()
    target_user = db.get(User, profile.user_id)
    if target_user is not None:
        target_user.verification_status = payload.status
        if payload.status == VERIFICATION_VERIFIED:
            target_user.is_verified = True
    audit.record(db, action=f"buyer.verification_{payload.status}", entity_type="buyer_profile",
                 entity_id=profile.id, actor=user, before=before,
                 after=audit.snapshot(profile, ["verification_status", "verified_by", "verified_at"]), **_meta(meta))
    notify(
        db, user=profile.user_id, title=f"Buyer verification {payload.status}",
        body=payload.note or f"Your buyer profile verification is now '{payload.status}'.",
        category="alerts", channels=("in_app",), template="buyer.verification",
        payload={"buyer_profile_id": profile.id, "status": payload.status},
        dedupe_key=f"buyer-verify:{profile.id}:{payload.status}",
    )
    db.commit()
    db.refresh(profile)
    return VerificationOut(entity="buyer", id=profile.id, verification_status=profile.verification_status,
                           verified_by=profile.verified_by, verified_at=profile.verified_at, note=payload.note)


@router.get("/{buyer_id}", response_model=BuyerProfileOut, summary="Buyer profile detail")
def get_buyer(buyer_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    profile = _get_profile(db, buyer_id)
    return _out(db, profile, viewer=user)
