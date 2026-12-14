"""Administration router: users, verification, moderation, transactions, health, config.

Every mutation is audited and every list endpoint is paged. Permission checks use
``require_permissions`` with the ``admin:*`` family so a support officer (who
holds ``admin:disputes``/``admin:moderate``/``admin:audit``) has exactly the
subset their role declares in ``app.constants``.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.constants import (
    ALL_ROLES,
    LISTING_ACTIVE,
    LISTING_PENDING,
    LISTING_REJECTED,
    ORDER_STATUSES,
    VERIFICATION_VERIFIED,
    VERIFICATION_REJECTED,
)
from app.core.config import settings
from app.core.db import get_db, healthcheck
from app.core.deps import client_meta, get_current_user, require_permissions
from app.core.errors import ConflictError, NotFoundError, ValidationFailed
from app.core.pagination import PageParams, apply_sort, page_meta, paginate_query
from app.integrations import payments as gateway
from app.models import (
    AgentExecution,
    AiTask,
    AuditLog,
    BuyerProfile,
    Delivery,
    Dispute,
    FarmerProfile,
    JobRun,
    Order,
    Payment,
    PlatformConfig,
    ProduceListing,
    RefreshToken,
    SupportTicket,
    Transporter,
    User,
    utcnow,
)
from app.schemas.admin import (
    AdminUserUpdate,
    ConfigUpdate,
    ListingModeration,
    SupportTicketCreate,
    SupportTicketUpdate,
    SuspendRequest,
    VerificationDecision,
)
from app.services import orders as order_service
from app.services.audit import record as audit_record
from app.services.audit import serialize, snapshot
from app.services.ids import business_reference
from app.services.notifications import notify

router = APIRouter()

VERIFICATION_ENTITIES = {"farmer": (FarmerProfile, "farmer_id"), "buyer": (BuyerProfile, "buyer_id"),
                         "transporter": (Transporter, "transporter_id")}

#: Support ticket lifecycle: only these moves are accepted.
TICKET_TRANSITIONS: dict[str, set[str]] = {
    "open": {"open", "in_progress", "resolved", "closed"},
    "in_progress": {"in_progress", "resolved", "closed", "open"},
    "resolved": {"resolved", "closed", "open"},
    "closed": {"closed", "open"},
}
TICKET_STATUSES = sorted(TICKET_TRANSITIONS)


def _config_value(raw: Any) -> Any:
    """Unwrap the ``{"value": ...}`` envelope used by the seed and job writers."""
    if isinstance(raw, dict) and set(raw.keys()) == {"value"}:
        return raw["value"]
    return raw


def _config_type(value: Any) -> str:
    """JSON type label stored beside every config value."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _revoke_sessions(db: Session, user_id: str) -> int:
    """Revoke every live refresh token so a suspended account cannot rotate back in."""
    now = utcnow()
    rows = db.execute(
        select(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
    ).scalars().all()
    for row in rows:
        row.revoked_at = now
    return len(rows)


# --------------------------------------------------------------------------- #
# Users
# --------------------------------------------------------------------------- #
def user_view(db: Session, user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "phone": user.phone,
        "full_name": user.full_name,
        "role": user.role,
        "is_active": user.is_active,
        "is_verified": user.is_verified,
        "verification_status": user.verification_status,
        "state": user.state,
        "lga": user.lga,
        "locale": user.locale,
        "mfa_enabled": user.mfa_enabled,
        "suspended_at": user.suspended_at.isoformat() if user.suspended_at else None,
        "suspension_reason": user.suspension_reason,
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
        "created_at": user.created_at.isoformat() if user.created_at else None,
    }


@router.get("/users", summary="List users with filters")
def list_users(
    db: Session = Depends(get_db),
    admin: User = Depends(require_permissions("admin:users")),
    params: PageParams = Depends(),
    role: str | None = Query(default=None),
    status: str | None = Query(default=None, pattern="^(active|suspended|inactive)$",
                               description="active | suspended | inactive"),
    is_active: bool | None = Query(default=None),
    verification_status: str | None = Query(default=None),
    state: str | None = Query(default=None, max_length=60),
    q: str | None = Query(default=None, max_length=120, description="email / phone / name search"),
) -> dict:
    stmt = select(User)
    if role:
        if role not in ALL_ROLES:
            raise ValidationFailed(f"Unknown role '{role}'", details={"roles": ALL_ROLES})
        stmt = stmt.where(User.role == role)
    if status == "active":
        stmt = stmt.where(User.is_active.is_(True), User.suspended_at.is_(None))
    elif status == "suspended":
        stmt = stmt.where(User.suspended_at.is_not(None))
    elif status == "inactive":
        stmt = stmt.where(User.is_active.is_(False))
    if is_active is not None:
        stmt = stmt.where(User.is_active.is_(is_active))
    if state:
        stmt = stmt.where(User.state == state)
    if verification_status:
        stmt = stmt.where(User.verification_status == verification_status)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(User.email.ilike(like), User.phone.ilike(like), User.full_name.ilike(like)))
    stmt = apply_sort(stmt, User, params, {"created_at": User.created_at, "full_name": User.full_name},
                      default="created_at")
    rows, total = paginate_query(db, stmt, params)
    return {"items": [user_view(db, row) for row in rows], "meta": page_meta(total, params).model_dump(),
            "filters": {"role": role, "status": status, "is_active": is_active,
                        "verification_status": verification_status, "state": state, "q": q}}


def _get_user(db: Session, user_id: str) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise NotFoundError(f"User '{user_id}' not found")
    return user


@router.patch("/users/{user_id}", summary="Update a user's role / status / profile fields")
def update_user(user_id: str, payload: AdminUserUpdate, request: Request, db: Session = Depends(get_db),
                admin: User = Depends(require_permissions("admin:users"))) -> dict:
    user = _get_user(db, user_id)
    before = snapshot(user)
    changes = payload.model_dump(exclude_unset=True)
    for field_name in ("full_name", "role", "state", "lga", "is_active", "verification_status"):
        if field_name in changes and changes[field_name] is not None:
            setattr(user, field_name, changes[field_name])
    if "verification_status" in changes and changes["verification_status"] is not None:
        user.is_verified = changes["verification_status"] == VERIFICATION_VERIFIED
    revoked = 0
    if changes.get("is_active") is False and before.get("is_active") is not False:
        revoked = _revoke_sessions(db, user.id)
    meta = client_meta(request)
    audit_record(db, action="admin.user_updated", entity_type="user", entity_id=user.id, actor=admin,
                 before=before, after={**snapshot(user), "changed": sorted(changes),
                                      "sessions_revoked": revoked},
                 ip_address=meta.ip, request_id=meta.request_id)
    notify(db, user=user.id, title="Account updated",
           body="Your AGROCONNECT account details were updated by an administrator.",
           category="general", channels=("in_app",), template="admin.user_updated",
           payload={"changed": sorted(changes)}, dedupe_key=f"admin:{user.id}:updated:{utcnow().timestamp()}")
    db.commit()
    db.refresh(user)
    return user_view(db, user)


@router.post("/users/{user_id}/suspend", summary="Suspend a user (reason required)")
def suspend_user(user_id: str, payload: SuspendRequest, request: Request, db: Session = Depends(get_db),
                 admin: User = Depends(require_permissions("admin:users"))) -> dict:
    user = _get_user(db, user_id)
    if user.id == admin.id:
        raise ConflictError("Administrators cannot suspend their own account", code="self_suspension")
    if user.suspended_at is not None:
        raise ConflictError("User is already suspended", code="already_suspended",
                            details={"suspended_at": user.suspended_at.isoformat()})
    before = snapshot(user)
    user.suspended_at = utcnow()
    user.suspension_reason = payload.reason
    user.is_active = False
    revoked = _revoke_sessions(db, user.id)
    meta = client_meta(request)
    audit_record(db, action="admin.user_suspended", entity_type="user", entity_id=user.id, actor=admin,
                 before=before, after={**snapshot(user), "reason": payload.reason,
                                       "sessions_revoked": revoked},
                 ip_address=meta.ip, request_id=meta.request_id)
    notify(db, user=user.id, title="Account suspended",
           body=f"Your account was suspended: {payload.reason}", category="general",
           channels=("in_app",), template="admin.user_suspended", payload={"reason": payload.reason},
           dedupe_key=f"admin:{user.id}:suspended:{user.suspended_at.isoformat()}")
    db.commit()
    db.refresh(user)
    return user_view(db, user)


@router.post("/users/{user_id}/reactivate", summary="Reactivate a suspended user")
def reactivate_user(user_id: str, request: Request, db: Session = Depends(get_db),
                    admin: User = Depends(require_permissions("admin:users"))) -> dict:
    user = _get_user(db, user_id)
    before = snapshot(user)
    user.suspended_at = None
    user.suspension_reason = None
    user.is_active = True
    meta = client_meta(request)
    audit_record(db, action="admin.user_reactivated", entity_type="user", entity_id=user.id, actor=admin,
                 before=before, after=snapshot(user), ip_address=meta.ip, request_id=meta.request_id)
    notify(db, user=user.id, title="Account reactivated", body="Your AGROCONNECT account is active again.",
           category="general", channels=("in_app",), template="admin.user_reactivated",
           payload={}, dedupe_key=f"admin:{user.id}:reactivated:{utcnow().timestamp()}")
    db.commit()
    db.refresh(user)
    return user_view(db, user)


@router.post("/users/{user_id}/verify", summary="Set a user's verification status")
def verify_user(user_id: str, payload: VerificationDecision, request: Request, db: Session = Depends(get_db),
                admin: User = Depends(require_permissions("admin:verify"))) -> dict:
    user = _get_user(db, user_id)
    before = snapshot(user)
    user.verification_status = payload.status
    user.is_verified = payload.status == VERIFICATION_VERIFIED
    # Keep the role profile row in step with the account so verification queues stay truthful.
    profiles_updated: list[str] = []
    for model, _ in VERIFICATION_ENTITIES.values():
        profile = db.execute(
            select(model).where(model.user_id == user.id)
        ).scalars().first()
        if profile is None:
            continue
        profile.verification_status = payload.status
        if hasattr(profile, "verified_by"):
            profile.verified_by = admin.id
            profile.verified_at = utcnow()
        profiles_updated.append(model.__tablename__)
    meta = client_meta(request)
    audit_record(db, action="admin.user_verified", entity_type="user", entity_id=user.id, actor=admin,
                 before=before, after={**snapshot(user), "note": payload.note,
                                       "profiles_updated": profiles_updated},
                 ip_address=meta.ip, request_id=meta.request_id)
    notify(db, user=user.id, title=f"Verification {payload.status}",
           body=f"Your verification status is now {payload.status}.",
           category="general", channels=("in_app",), template="admin.user_verification",
           payload={"status": payload.status, "note": payload.note},
           dedupe_key=f"admin:{user.id}:verification:{payload.status}:{utcnow().timestamp()}")
    db.commit()
    db.refresh(user)
    return user_view(db, user)


# --------------------------------------------------------------------------- #
# Verification queues
# --------------------------------------------------------------------------- #
@router.get("/verifications", summary="Pending verification queue (farmers, buyers, transporters)")
def verification_queue(
    db: Session = Depends(get_db),
    admin: User = Depends(require_permissions("admin:verify")),
    params: PageParams = Depends(),
    entity: str | None = Query(default=None, pattern="^(farmer|buyer|transporter)$"),
    status: str = Query(default="pending"),
) -> dict:
    items: list[dict] = []
    if entity in (None, "farmer"):
        rows = db.execute(
            select(FarmerProfile).where(FarmerProfile.verification_status == status)
            .order_by(FarmerProfile.created_at.asc()).limit(params.limit * 4)
        ).scalars().all()
        for profile in rows:
            owner = db.get(User, profile.user_id)
            items.append({"entity": "farmer", "id": profile.id, "user_id": profile.user_id,
                          "name": owner.full_name if owner else None, "email": owner.email if owner else None,
                          "status": profile.verification_status,
                          "created_at": profile.created_at.isoformat() if profile.created_at else None,
                          "details": {"farm_size_ha": profile.farm_size_ha,
                                      "primary_crops": profile.primary_crops}})
    if entity in (None, "buyer"):
        rows = db.execute(
            select(BuyerProfile).where(BuyerProfile.verification_status == status)
            .order_by(BuyerProfile.created_at.asc()).limit(params.limit * 4)
        ).scalars().all()
        for profile in rows:
            owner = db.get(User, profile.user_id)
            items.append({"entity": "buyer", "id": profile.id, "user_id": profile.user_id,
                          "name": owner.full_name if owner else None, "email": owner.email if owner else None,
                          "status": profile.verification_status,
                          "created_at": profile.created_at.isoformat() if profile.created_at else None,
                          "details": {"business_name": profile.business_name,
                                      "business_type": profile.business_type, "state": profile.state}})
    if entity in (None, "transporter"):
        rows = db.execute(
            select(Transporter).where(Transporter.verification_status == status)
            .order_by(Transporter.created_at.asc()).limit(params.limit * 4)
        ).scalars().all()
        for profile in rows:
            owner = db.get(User, profile.user_id)
            items.append({"entity": "transporter", "id": profile.id, "user_id": profile.user_id,
                          "name": owner.full_name if owner else None, "email": owner.email if owner else None,
                          "status": profile.verification_status,
                          "created_at": profile.created_at.isoformat() if profile.created_at else None,
                          "details": {"company_name": profile.company_name, "state": profile.state}})
    items.sort(key=lambda item: item["created_at"] or "")
    start = params.offset
    window = items[start:start + params.limit]
    return {
        "items": window,
        "meta": {"page": params.page, "per_page": params.per_page, "total": len(items),
                 "pages": (len(items) + params.per_page - 1) // params.per_page if params.per_page else 0,
                 "has_next": start + params.per_page < len(items), "has_prev": params.page > 1},
        "filters": {"entity": entity, "status": status},
        "sources": ["farmer_profiles", "buyer_profiles", "transporters"],
    }


@router.post("/verifications/{entity}/{entity_id}", summary="Decide a verification request")
def decide_verification(entity: str, entity_id: str, payload: VerificationDecision, request: Request,
                        db: Session = Depends(get_db),
                        admin: User = Depends(require_permissions("admin:verify"))) -> dict:
    if entity not in VERIFICATION_ENTITIES:
        raise ValidationFailed(f"Unknown verification entity '{entity}'",
                               details={"allowed": list(VERIFICATION_ENTITIES)})
    model, _ = VERIFICATION_ENTITIES[entity]
    profile = db.get(model, entity_id)
    if profile is None:
        raise NotFoundError(f"{entity.title()} profile '{entity_id}' not found")
    before = snapshot(profile)
    profile.verification_status = payload.status
    if hasattr(profile, "verified_by"):
        profile.verified_by = admin.id if payload.status == VERIFICATION_VERIFIED else None
        profile.verified_at = utcnow() if payload.status == VERIFICATION_VERIFIED else None
    owner = db.get(User, profile.user_id)
    if owner is not None:
        owner.verification_status = payload.status
        owner.is_verified = payload.status == VERIFICATION_VERIFIED
    meta = client_meta(request)
    audit_record(db, action=f"admin.verification_{payload.status}", entity_type=entity, entity_id=profile.id,
                 actor=admin, before=before, after={**snapshot(profile), "note": payload.note},
                 ip_address=meta.ip, request_id=meta.request_id)
    if owner is not None:
        notify(db, user=owner.id, title=f"{entity.title()} verification {payload.status}",
               body=f"Your {entity} profile was {payload.status}." + (f" Note: {payload.note}" if payload.note else ""),
               category="general", channels=("in_app",), template=f"admin.{entity}_verification",
               payload={"status": payload.status, "entity": entity},
               dedupe_key=f"admin:{entity}:{profile.id}:{payload.status}:{utcnow().timestamp()}")
    db.commit()
    return {"entity": entity, "id": profile.id, "status": payload.status,
            "user_id": profile.user_id, "note": payload.note,
            "decided_by": admin.id, "decided_at": utcnow().isoformat()}


# --------------------------------------------------------------------------- #
# Listing moderation
# --------------------------------------------------------------------------- #
@router.get("/listings", summary="Listing moderation queue")
def moderation_queue(
    db: Session = Depends(get_db),
    admin: User = Depends(require_permissions("admin:moderate")),
    params: PageParams = Depends(),
    status: str = Query(default=LISTING_PENDING),
    farmer_id: str | None = Query(default=None),
) -> dict:
    stmt = select(ProduceListing)
    if status != "all":
        stmt = stmt.where(ProduceListing.status == status)
    if farmer_id:
        stmt = stmt.where(ProduceListing.farmer_id == farmer_id)
    stmt = apply_sort(stmt, ProduceListing, params,
                      {"created_at": ProduceListing.created_at, "expires_at": ProduceListing.expires_at},
                      default="created_at")
    rows, total = paginate_query(db, stmt, params)
    return {
        "items": [
            {
                "id": row.id,
                "reference": row.reference,
                "farmer_id": row.farmer_id,
                "crop_name": row.crop_name,
                "quantity": float(row.quantity or 0),
                "unit": row.unit,
                "unit_price": float(row.unit_price) if row.unit_price is not None else None,
                "quality_grade": row.quality_grade,
                "status": row.status,
                "state": row.state,
                "lga": row.lga,
                "risk_flags": row.risk_flags or [],
                "moderation_note": row.moderation_note,
                "is_demo": row.is_demo,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ],
        "meta": page_meta(total, params).model_dump(),
        "filters": {"status": status, "farmer_id": farmer_id},
    }


@router.post("/listings/{listing_id}/moderate", summary="Approve or reject a listing")
def moderate_listing(listing_id: str, payload: ListingModeration, request: Request,
                     db: Session = Depends(get_db),
                     admin: User = Depends(require_permissions("admin:moderate"))) -> dict:
    listing = db.get(ProduceListing, listing_id)
    if listing is None:
        raise NotFoundError(f"Listing '{listing_id}' not found")
    if listing.status not in (LISTING_PENDING, LISTING_ACTIVE, LISTING_REJECTED):
        raise ConflictError(
            f"Listing {listing.reference} is {listing.status} and is not in the moderation queue",
            code="listing_not_moderatable",
            details={"status": listing.status},
        )
    before = snapshot(listing)
    listing.status = LISTING_ACTIVE if payload.decision == "approve" else LISTING_REJECTED
    listing.moderation_note = payload.note
    meta = client_meta(request)
    audit_record(db, action=f"admin.listing_{payload.decision}", entity_type="listing", entity_id=listing.id,
                 actor=admin, before=before, after={**snapshot(listing), "note": payload.note},
                 ip_address=meta.ip, request_id=meta.request_id)
    notify(db, user=listing.farmer_id, title=f"Listing {payload.decision}d",
           body=f"Listing {listing.reference} was {payload.decision}d." + (f" Note: {payload.note}" if payload.note else ""),
           category="market", channels=("in_app",), template=f"listing.{payload.decision}d",
           payload={"listing_id": listing.id, "status": listing.status},
           dedupe_key=f"listing:{listing.id}:{payload.decision}:{utcnow().timestamp()}")
    db.commit()
    db.refresh(listing)
    return {"id": listing.id, "reference": listing.reference, "status": listing.status,
            "moderation_note": listing.moderation_note, "decision": payload.decision}


# --------------------------------------------------------------------------- #
# Transactions, health, config, audit, tickets, usage
# --------------------------------------------------------------------------- #
@router.get("/transactions", summary="Transaction view across orders and payments")
def transactions(
    db: Session = Depends(get_db),
    admin: User = Depends(require_permissions("order:read_all")),
    params: PageParams = Depends(),
    status: str | None = Query(default=None, description="Order status filter"),
    provider: str | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
) -> dict:
    stmt = select(Order, func.coalesce(func.sum(Payment.amount), 0.0)).outerjoin(
        Payment, Payment.order_id == Order.id
    ).group_by(Order.id)
    if status:
        if status not in ORDER_STATUSES:
            raise ValidationFailed(f"Unknown order status '{status}'", details={"allowed": ORDER_STATUSES})
        stmt = stmt.where(Order.status == status)
    if provider:
        stmt = stmt.where(Payment.provider == provider)
    if date_from:
        stmt = stmt.where(Order.created_at >= datetime.combine(date_from, time.min, tzinfo=timezone.utc))
    if date_to:
        stmt = stmt.where(Order.created_at <= datetime.combine(date_to, time.max, tzinfo=timezone.utc))
    stmt = stmt.order_by(Order.created_at.desc())
    total = int(db.execute(select(func.count()).select_from(stmt.order_by(None).subquery())).scalar() or 0)
    rows = db.execute(stmt.offset(params.offset).limit(params.limit)).all()
    order_ids = [order.id for order, _paid in rows]
    latest_payments: dict[str, Payment] = {}
    latest_deliveries: dict[str, Delivery] = {}
    if order_ids:
        for payment in db.execute(
            select(Payment).where(Payment.order_id.in_(order_ids)).order_by(Payment.created_at.desc())
        ).scalars().all():
            latest_payments.setdefault(payment.order_id, payment)
        for delivery in db.execute(
            select(Delivery).where(Delivery.order_id.in_(order_ids)).order_by(Delivery.created_at.desc())
        ).scalars().all():
            latest_deliveries.setdefault(delivery.order_id, delivery)
    items = []
    for order, paid in rows:
        payment = latest_payments.get(order.id)
        delivery = latest_deliveries.get(order.id)
        items.append({
            "order_id": order.id,
            "order_number": order.order_number,
            "status": order.status,
            "payment_status": order.payment_status,
            "buyer_id": order.buyer_id,
            "farmer_id": order.farmer_id,
            "crop_name": order.crop_name,
            "quantity_kg": float(order.quantity_kg or 0),
            "subtotal": float(order.subtotal or 0),
            "logistics_fee": float(order.logistics_fee or 0),
            "platform_fee": float(order.platform_fee or 0),
            "total_amount": float(order.total_amount or 0),
            "amount_paid": round(float(paid or 0), 2),
            "currency": order.currency,
            "payment": None if payment is None else {
                "id": payment.id, "reference": payment.reference, "provider": payment.provider,
                "status": payment.status, "amount": float(payment.amount or 0),
                "channel": payment.channel, "paid_at": payment.paid_at.isoformat() if payment.paid_at else None,
            },
            "delivery": None if delivery is None else {
                "id": delivery.id, "status": delivery.status, "transporter_id": delivery.transporter_id,
                "vehicle_id": delivery.vehicle_id, "cost": float(delivery.cost or 0),
                "distance_km": float(delivery.distance_km or 0),
                "delivered_at": delivery.delivered_at.isoformat() if delivery.delivered_at else None,
                "eta": delivery.eta.isoformat() if delivery.eta else None,
            },
            "created_at": order.created_at.isoformat() if order.created_at else None,
        })
    return {"items": items, "meta": page_meta(total, params).model_dump(),
            "filters": {"status": status, "provider": provider,
                        "date_from": date_from.isoformat() if date_from else None,
                        "date_to": date_to.isoformat() if date_to else None},
            "totals": {"gross_value": round(sum(item["total_amount"] for item in items), 2),
                       "paid_value": round(sum(item["amount_paid"] for item in items), 2)}}


@router.get("/health", summary="Platform health: database, counts, agent failures")
def platform_health(db: Session = Depends(get_db),
                    admin: User = Depends(require_permissions("admin:audit"))) -> dict:
    db_ok = healthcheck()
    counts = {
        "users": int(db.execute(select(func.count()).select_from(User)).scalar() or 0),
        "listings": int(db.execute(select(func.count()).select_from(ProduceListing)).scalar() or 0),
        "orders": int(db.execute(select(func.count()).select_from(Order)).scalar() or 0),
        "payments": int(db.execute(select(func.count()).select_from(Payment)).scalar() or 0),
        "deliveries": int(db.execute(select(func.count()).select_from(Delivery)).scalar() or 0),
        "disputes": int(db.execute(select(func.count()).select_from(Dispute)).scalar() or 0),
        "audit_logs": int(db.execute(select(func.count()).select_from(AuditLog)).scalar() or 0),
    }
    agent_failures = int(db.execute(
        select(func.count()).select_from(AgentExecution).where(AgentExecution.status == "failed")
    ).scalar() or 0)
    job_failures = int(db.execute(
        select(func.count()).select_from(JobRun).where(JobRun.status == "failed")
    ).scalar() or 0)
    recent_errors = db.execute(
        select(AgentExecution.agent_name, AgentExecution.error, AgentExecution.created_at)
        .where(AgentExecution.status == "failed")
        .order_by(AgentExecution.created_at.desc()).limit(5)
    ).all()
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "ok" if db_ok else "unreachable",
        "counts": counts,
        "agent_failures": agent_failures,
        "job_failures": job_failures,
        "recent_agent_errors": [
            {"agent_name": name, "error": error, "at": created.isoformat() if created else None}
            for name, error, created in recent_errors
        ],
        "provider_modes": {**settings.runtime_mode, "payments_detail": gateway.provider_status()},
        "runtime_modes": settings.runtime_mode,
        "environment": settings.environment,
        "demo_mode": settings.demo_mode,
        "database_engine": db.bind.dialect.name if db.bind is not None else None,
        "checked_at": utcnow().isoformat(),
    }


@router.get("/config", summary="Platform configuration values")
def get_config(db: Session = Depends(get_db),
               admin: User = Depends(require_permissions("admin:config"))) -> dict:
    rows = db.execute(select(PlatformConfig).order_by(PlatformConfig.key.asc())).scalars().all()
    return {
        "items": [
            {
                "id": row.id,
                "key": row.key,
                "value": _config_value(row.value),
                "type": _config_type(_config_value(row.value)),
                "description": row.description,
                "updated_by": row.updated_by,
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            }
            for row in rows
        ],
        "total": len(rows),
    }


@router.put("/config/{key}", summary="Create or update a configuration value (audited)")
def put_config(key: str, payload: ConfigUpdate, request: Request, db: Session = Depends(get_db),
               admin: User = Depends(require_permissions("admin:config"))) -> dict:
    row = db.execute(select(PlatformConfig).where(PlatformConfig.key == key)).scalar_one_or_none()
    before = snapshot(row) if row is not None else None
    stored = payload.value if isinstance(payload.value, dict) and "value" in payload.value else {"value": payload.value}
    if row is None:
        row = PlatformConfig(key=key, value=stored, description=payload.description, updated_by=admin.id)
        db.add(row)
        db.flush()
        action = "admin.config_created"
    else:
        row.value = stored
        if payload.description is not None:
            row.description = payload.description
        row.updated_by = admin.id
        action = "admin.config_updated"
    meta = client_meta(request)
    audit_record(db, action=action, entity_type="platform_config", entity_id=row.id, actor=admin,
                 before=before, after=snapshot(row), ip_address=meta.ip, request_id=meta.request_id)
    db.commit()
    db.refresh(row)
    return {"id": row.id, "key": row.key, "value": _config_value(row.value),
            "type": _config_type(payload.value),
            "description": row.description,
            "updated_by": row.updated_by, "updated_at": row.updated_at.isoformat() if row.updated_at else None}


@router.get("/audit-logs", summary="Audit log search")
def audit_logs(
    db: Session = Depends(get_db),
    admin: User = Depends(require_permissions("admin:audit")),
    params: PageParams = Depends(),
    actor_id: str | None = Query(default=None),
    action: str | None = Query(default=None),
    entity_type: str | None = Query(default=None),
    entity_id: str | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
) -> dict:
    stmt = select(AuditLog)
    if actor_id:
        stmt = stmt.where(AuditLog.actor_id == actor_id)
    if action:
        stmt = stmt.where(AuditLog.action.ilike(f"%{action}%"))
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    if date_from:
        stmt = stmt.where(AuditLog.created_at >= datetime.combine(date_from, time.min, tzinfo=timezone.utc))
    if date_to:
        stmt = stmt.where(AuditLog.created_at <= datetime.combine(date_to, time.max, tzinfo=timezone.utc))
    stmt = apply_sort(stmt, AuditLog, params, {"created_at": AuditLog.created_at, "action": AuditLog.action},
                      default="created_at")
    rows, total = paginate_query(db, stmt, params)
    return {
        "items": [
            {
                "id": row.id,
                "action": row.action,
                "entity_type": row.entity_type,
                "entity_id": row.entity_id,
                "actor_id": row.actor_id,
                "actor_role": row.actor_role,
                "before": row.before,
                "after": row.after,
                "ip_address": row.ip_address,
                "request_id": row.request_id,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ],
        "meta": page_meta(total, params).model_dump(),
        "filters": {"actor_id": actor_id, "action": action, "entity_type": entity_type,
                    "entity_id": entity_id},
    }


@router.get("/support-tickets", summary="Support ticket queue")
def list_tickets(
    db: Session = Depends(get_db),
    admin: User = Depends(require_permissions("admin:disputes")),
    params: PageParams = Depends(),
    status: str | None = Query(default=None),
    priority: str | None = Query(default=None),
    assigned_to: str | None = Query(default=None),
) -> dict:
    stmt = select(SupportTicket)
    if status:
        stmt = stmt.where(SupportTicket.status == status)
    if priority:
        stmt = stmt.where(SupportTicket.priority == priority)
    if assigned_to:
        stmt = stmt.where(SupportTicket.assigned_to == assigned_to)
    stmt = apply_sort(stmt, SupportTicket, params, {"created_at": SupportTicket.created_at}, default="created_at")
    rows, total = paginate_query(db, stmt, params)
    return {
        "items": [
            {
                "id": row.id,
                "reference": f"TKT-{row.id[:8].upper()}",
                "user_id": row.user_id,
                "subject": row.subject,
                "body": row.body,
                "category": row.category,
                "priority": row.priority,
                "status": row.status,
                "assigned_to": row.assigned_to,
                "resolution": row.resolution,
                "created_at": row.created_at.isoformat() if row.created_at else None,
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            }
            for row in rows
        ],
        "meta": page_meta(total, params).model_dump(),
        "filters": {"status": status, "priority": priority, "assigned_to": assigned_to},
    }


@router.post("/support-tickets", status_code=201, summary="Open a support ticket")
def create_ticket(payload: SupportTicketCreate, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)) -> dict:
    is_staff_user = user.role in ("admin", "support_officer")
    target_user = payload.user_id if (payload.user_id and is_staff_user) else user.id
    if payload.user_id and not is_staff_user and payload.user_id != user.id:
        raise ConflictError("Only staff may open a ticket for another user", code="staff_only")
    ticket = SupportTicket(
        user_id=target_user,
        subject=payload.subject,
        body=payload.body,
        category=payload.category,
        priority=payload.priority,
        status="open",
    )
    db.add(ticket)
    db.flush()
    meta = client_meta(request)
    audit_record(db, action="support_ticket.opened", entity_type="support_ticket", entity_id=ticket.id,
                 actor=user, after=snapshot(ticket), ip_address=meta.ip, request_id=meta.request_id)
    db.commit()
    db.refresh(ticket)
    return {"id": ticket.id, "reference": f"TKT-{ticket.id[:8].upper()}", "subject": ticket.subject,
            "status": ticket.status, "priority": ticket.priority, "created_at":
            ticket.created_at.isoformat() if ticket.created_at else None}


@router.patch("/support-tickets/{ticket_id}", summary="Update a support ticket lifecycle")
def update_ticket(ticket_id: str, payload: SupportTicketUpdate, request: Request,
                  db: Session = Depends(get_db),
                  admin: User = Depends(require_permissions("admin:disputes"))) -> dict:
    ticket = db.get(SupportTicket, ticket_id)
    if ticket is None:
        raise NotFoundError(f"Support ticket '{ticket_id}' not found")
    before = snapshot(ticket)
    changes = payload.model_dump(exclude_unset=True)
    new_status = changes.get("status")
    if new_status and new_status != ticket.status:
        allowed = TICKET_TRANSITIONS.get(ticket.status, set())
        if new_status not in allowed:
            raise ConflictError(
                f"Ticket cannot move from '{ticket.status}' to '{new_status}'",
                code="invalid_ticket_transition",
                details={"from": ticket.status, "allowed": sorted(allowed)},
            )
    for field_name in ("status", "priority", "assigned_to", "resolution"):
        if field_name in changes and changes[field_name] is not None:
            setattr(ticket, field_name, changes[field_name])
    if ticket.status in ("resolved", "closed") and not ticket.resolution:
        raise ValidationFailed("A resolution note is required to resolve or close a ticket",
                               code="resolution_required")
    meta = client_meta(request)
    audit_record(db, action="support_ticket.updated", entity_type="support_ticket", entity_id=ticket.id,
                 actor=admin, before=before, after=snapshot(ticket), ip_address=meta.ip,
                 request_id=meta.request_id)
    if ticket.user_id:
        notify(db, user=ticket.user_id, title=f"Support ticket {ticket.status}",
               body=f"Ticket {ticket.subject}: {ticket.status}.",
               category="support", channels=("in_app",), template="support_ticket.updated",
               payload={"ticket_id": ticket.id, "status": ticket.status},
               dedupe_key=f"ticket:{ticket.id}:{ticket.status}:{utcnow().timestamp()}")
    db.commit()
    db.refresh(ticket)
    return {"id": ticket.id, "status": ticket.status, "priority": ticket.priority,
            "assigned_to": ticket.assigned_to, "resolution": ticket.resolution,
            "updated_at": ticket.updated_at.isoformat() if ticket.updated_at else None}


@router.get("/usage", summary="Usage analytics for the admin console (aggregated from rows)")
def usage(db: Session = Depends(get_db),
          admin: User = Depends(require_permissions("analytics:read")),
          days: int = Query(default=30, ge=1, le=180)) -> dict:
    end = date.today()
    start = end - timedelta(days=days - 1)
    start_dt = datetime.combine(start, time.min, tzinfo=timezone.utc)

    def daily_series(model) -> list[dict[str, Any]]:
        timestamps = db.execute(
            select(model.created_at).where(model.created_at >= start_dt)
        ).scalars().all()
        counts: dict[str, int] = {}
        for value in timestamps:
            if value is None:
                continue
            key = value.date().isoformat()
            counts[key] = counts.get(key, 0) + 1
        series: list[dict[str, Any]] = []
        cursor = start
        while cursor <= end:
            key = cursor.isoformat()
            series.append({"date": key, "count": counts.get(key, 0)})
            cursor += timedelta(days=1)
        return series

    def status_breakdown(model) -> dict[str, int]:
        return {
            str(status): int(count)
            for status, count in db.execute(
                select(model.status, func.count()).group_by(model.status)
            ).all()
        }

    registrations = daily_series(User)
    listings = daily_series(ProduceListing)
    orders = daily_series(Order)
    executions = daily_series(AgentExecution)
    ai_tasks = daily_series(AiTask)

    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "generated_at": utcnow().isoformat(),
        "daily": {
            "registrations": registrations,
            "users_registered": registrations,
            "listings_created": listings,
            "orders_created": orders,
            "agent_executions": executions,
            "ai_tasks": ai_tasks,
        },
        "totals": {
            "users_total": int(db.execute(select(func.count()).select_from(User)).scalar() or 0),
            "active_users": int(db.execute(
                select(func.count()).select_from(User).where(User.is_active.is_(True))).scalar() or 0),
            "suspended_users": int(db.execute(
                select(func.count()).select_from(User).where(User.suspended_at.is_not(None))).scalar() or 0),
            "active_users_logged_in_period": int(db.execute(
                select(func.count(func.distinct(User.id))).where(
                    User.last_login_at.is_not(None), User.last_login_at >= start_dt)).scalar() or 0),
            "registrations_last_period": sum(row["count"] for row in registrations),
            "listings_last_period": sum(row["count"] for row in listings),
            "orders_last_period": sum(row["count"] for row in orders),
            "agent_executions_last_period": sum(row["count"] for row in executions),
            # Series-keyed aliases so a client can read daily[key] and totals[key] with the same key.
            "registrations": sum(row["count"] for row in registrations),
            "users_registered": sum(row["count"] for row in registrations),
            "listings_created": sum(row["count"] for row in listings),
            "orders_created": sum(row["count"] for row in orders),
            "agent_executions": sum(row["count"] for row in executions),
            "ai_tasks": sum(row["count"] for row in ai_tasks),
            "agent_executions_total": int(
                db.execute(select(func.count()).select_from(AgentExecution)).scalar() or 0),
            "farmers_total": int(db.execute(
                select(func.count()).select_from(User).where(User.role == "farmer")).scalar() or 0),
            "listings_total": int(db.execute(select(func.count()).select_from(ProduceListing)).scalar() or 0),
            "orders_total": int(db.execute(select(func.count()).select_from(Order)).scalar() or 0),
            "support_tickets_total": int(db.execute(select(func.count()).select_from(SupportTicket)).scalar() or 0),
        },
        "breakdowns": {
            "users_by_role": {
                str(role): int(count)
                for role, count in db.execute(
                    select(User.role, func.count()).group_by(User.role)
                ).all()
            },
            "listings_by_status": status_breakdown(ProduceListing),
            "orders_by_status": status_breakdown(Order),
            "agent_executions_by_status": status_breakdown(AgentExecution),
            "support_tickets_by_status": status_breakdown(SupportTicket),
        },
        "calculation": ("COUNT(*) grouped by DATE(created_at) for each source table inside the period; "
                        "totals are table counts at request time"),
        "sources": ["users", "produce_listings", "orders", "agent_executions", "ai_tasks",
                    "support_tickets", "users.last_login_at"],
    }
