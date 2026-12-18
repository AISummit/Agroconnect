"""Farmer endpoints: profiles, verification, farms (GPS), planting records, analytics, cooperatives."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.constants import (
    ROLE_COOPERATIVE_MANAGER,
    ROLE_FARMER,
    STAFF_ROLES,
    VERIFICATION_PENDING,
    VERIFICATION_VERIFIED,
)
from app.core.db import get_db
from app.core.deps import client_meta, get_current_user, require_permissions
from app.core.errors import ConflictError, NotFoundError, PermissionDenied, ValidationFailed
from app.core.pagination import Page, PageParams, page_meta, paginate_query
from app.models import (
    Cooperative,
    Crop,
    Farm,
    FarmerProfile,
    Match,
    Order,
    PlantingRecord,
    ProduceListing,
    User,
    utcnow,
)
from app.schemas.auth import UserPublic
from app.schemas.farmers import (
    CooperativeIn,
    CooperativeOut,
    FarmIn,
    FarmOut,
    FarmUpdate,
    FarmerAnalyticsOut,
    FarmerDetailOut,
    FarmerProfileIn,
    FarmerProfileOut,
    FarmerProfileUpdate,
    PlantingRecordIn,
    PlantingRecordOut,
    PlantingRecordUpdate,
    VerificationIn,
    VerificationOut,
)
from app.services import audit
from app.services.privacy import public_user_view
from app.services.geo import resolve_coordinates
from app.services.notifications import notify

router = APIRouter()

# Contract lists `PATCH /planting-records/{id}` at the API root. This router is
# exported so the integrator can mount it as ``/planting-records``; the same
# handler is also reachable as ``/farmers/planting-records/{id}``.
planting_records_router = APIRouter()

COMPLETED_ORDER_STATUS = "completed"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _meta(meta) -> dict:
    return {"ip_address": meta.ip, "user_agent": meta.user_agent, "request_id": meta.request_id}


FARMER_PROFILE_ROLES = (ROLE_FARMER, ROLE_COOPERATIVE_MANAGER)


def _require_farmer_profile(db: Session, user: User) -> FarmerProfile:
    profile = db.execute(
        select(FarmerProfile).where(FarmerProfile.user_id == user.id)
    ).scalar_one_or_none()
    if profile is None:
        raise NotFoundError("No farmer profile for this account; POST /farmers first", code="farmer_profile_missing")
    return profile


def _get_or_create_profile(db: Session, user: User, meta=None) -> tuple[FarmerProfile, bool]:
    """Return the caller's farmer profile, creating it on first read if absent.

    Accounts that predate the profile stub (or were created by staff without
    role details) get a minimal, explicitly audited profile instead of a 404.
    Accounts whose role cannot hold a farmer profile still get a 404.
    """
    profile = db.execute(
        select(FarmerProfile).where(FarmerProfile.user_id == user.id)
    ).scalar_one_or_none()
    if profile is not None:
        return profile, False
    if user.role not in FARMER_PROFILE_ROLES:
        raise NotFoundError(
            f"Role '{user.role}' does not hold a farmer profile", code="farmer_profile_missing"
        )
    profile = FarmerProfile(
        user_id=user.id,
        primary_crops=[],
        verification_status=user.verification_status or VERIFICATION_PENDING,
    )
    db.add(profile)
    db.flush()
    audit.record(
        db, action="farmer.profile_auto_created", entity_type="farmer_profile",
        entity_id=profile.id, actor=user, after=audit.snapshot(profile),
        **({"ip_address": meta.ip, "user_agent": meta.user_agent, "request_id": meta.request_id}
           if meta is not None else {}),
    )
    db.commit()
    db.refresh(profile)
    return profile, True


def _get_profile(db: Session, farmer_id: str) -> FarmerProfile:
    profile = db.get(FarmerProfile, farmer_id)
    if profile is None:
        profile = db.execute(
            select(FarmerProfile).where(FarmerProfile.user_id == farmer_id)
        ).scalar_one_or_none()
    if profile is None:
        raise NotFoundError("Farmer profile not found", code="farmer_not_found")
    return profile


def _coordinates(state: str | None, lga: str | None, lat: float | None, lon: float | None):
    """GPS coordinates, with a documented state/LGA centroid fallback."""
    if lat is not None and lon is not None:
        return lat, lon, "provided"
    fallback = resolve_coordinates(state, lga)
    if fallback:
        return fallback[0], fallback[1], "state_lga_centroid"
    return None, None, "unresolved"


def _farm_out(farm: Farm) -> FarmOut:
    _, _, source = _coordinates(farm.state, farm.lga, farm.latitude, farm.longitude)
    out = FarmOut.model_validate(farm)
    out.coordinates_source = source
    return out


def _profile_out(db: Session, profile: FarmerProfile, *, detail: bool = False, viewer: User | None = None) -> FarmerProfileOut:
    out = (FarmerDetailOut if detail else FarmerProfileOut).model_validate(profile)
    if detail:
        out.user = public_user_view(db.get(User, profile.user_id), viewer)
        if profile.cooperative_id:
            coop = db.get(Cooperative, profile.cooperative_id)
            out.cooperative_name = coop.name if coop else None
        farms = db.execute(
            select(Farm).where(Farm.farmer_id == profile.user_id).order_by(Farm.created_at.desc())
        ).scalars().all()
        out.farms = [_farm_out(f) for f in farms]
    return out


# --------------------------------------------------------------------------- #
# profiles
# --------------------------------------------------------------------------- #
@router.post("", response_model=FarmerProfileOut, status_code=201, summary="Create a farmer profile")
def create_farmer(payload: FarmerProfileIn, user: User = Depends(get_current_user),
                  db: Session = Depends(get_db), meta=Depends(client_meta)):
    target = user
    if payload.user_id and payload.user_id != user.id:
        if user.role not in STAFF_ROLES:
            raise PermissionDenied("Only staff may create a profile for another user", code="staff_only")
        target = db.get(User, payload.user_id)
        if target is None:
            raise NotFoundError("User not found", code="user_not_found")
    elif user.role not in (ROLE_FARMER, ROLE_COOPERATIVE_MANAGER) + tuple(STAFF_ROLES):
        raise PermissionDenied("Only farmer or cooperative accounts hold farmer profiles", code="role_not_allowed")

    existing = db.execute(
        select(FarmerProfile).where(FarmerProfile.user_id == target.id)
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("A farmer profile already exists for this account", code="farmer_profile_exists")
    if payload.cooperative_id and db.get(Cooperative, payload.cooperative_id) is None:
        raise NotFoundError("Cooperative not found", code="cooperative_not_found")

    profile = FarmerProfile(
        user_id=target.id,
        cooperative_id=payload.cooperative_id,
        farm_size_ha=payload.farm_size_ha,
        primary_crops=payload.primary_crops,
        years_experience=payload.years_experience,
        bank_name=payload.bank_name,
        account_number=payload.account_number,
        notes=payload.notes,
        verification_status=target.verification_status or VERIFICATION_PENDING,
    )
    db.add(profile)
    db.flush()
    audit.record(db, action="farmer.profile_created", entity_type="farmer_profile", entity_id=profile.id,
                 actor=user, after=audit.snapshot(profile), **_meta(meta))
    db.commit()
    db.refresh(profile)
    return _profile_out(db, profile)


@router.get("", response_model=Page[FarmerProfileOut], summary="List farmer profiles (staff: all, farmer: own)")
def list_farmers(
    params: PageParams = Depends(),
    verification_status: str | None = Query(default=None),
    cooperative_id: str | None = Query(default=None),
    state: str | None = Query(default=None),
    q: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    stmt = select(FarmerProfile)
    if user.role not in STAFF_ROLES:
        stmt = stmt.where(FarmerProfile.user_id == user.id)
    if verification_status:
        stmt = stmt.where(FarmerProfile.verification_status == verification_status)
    if cooperative_id:
        stmt = stmt.where(FarmerProfile.cooperative_id == cooperative_id)
    if state or q:
        stmt = stmt.join(User, User.id == FarmerProfile.user_id)
        if state:
            stmt = stmt.where(User.state == state)
        if q:
            stmt = stmt.where(User.full_name.ilike(f"%{q.strip()}%"))
    stmt = stmt.order_by(FarmerProfile.created_at.desc())
    rows, total = paginate_query(db, stmt, params)
    return Page[FarmerProfileOut](
        items=[FarmerProfileOut.model_validate(row) for row in rows],
        meta=page_meta(total, params),
        filters={"verification_status": verification_status, "cooperative_id": cooperative_id,
                 "state": state, "q": q, "scope": "all" if user.role in STAFF_ROLES else "own"},
    )


@router.get("/me", response_model=FarmerDetailOut, summary="My farmer profile (auto-created on first read)")
def read_my_profile(user: User = Depends(get_current_user), db: Session = Depends(get_db),
                    meta=Depends(client_meta)):
    profile, created = _get_or_create_profile(db, user, meta)
    out = _profile_out(db, profile, detail=True, viewer=user)
    out.auto_created = created
    return out


@router.patch("/me", response_model=FarmerProfileOut, summary="Update my farmer profile")
def update_my_profile(payload: FarmerProfileUpdate, user: User = Depends(get_current_user),
                      db: Session = Depends(get_db), meta=Depends(client_meta)):
    profile, _created = _get_or_create_profile(db, user, meta)
    before = audit.snapshot(profile)
    data = payload.model_dump(exclude_unset=True)
    if data.get("cooperative_id") and db.get(Cooperative, data["cooperative_id"]) is None:
        raise NotFoundError("Cooperative not found", code="cooperative_not_found")
    for field, value in data.items():
        setattr(profile, field, value)
    audit.record(db, action="farmer.profile_updated", entity_type="farmer_profile", entity_id=profile.id,
                 actor=user, before=before, after=audit.snapshot(profile), **_meta(meta))
    db.commit()
    db.refresh(profile)
    return _profile_out(db, profile)


@router.get("/me/analytics", response_model=FarmerAnalyticsOut, summary="Farmer analytics from listings and orders")
def my_analytics(user: User = Depends(get_current_user), db: Session = Depends(get_db),
                 meta=Depends(client_meta)):
    profile, _created = _get_or_create_profile(db, user, meta)
    as_of = utcnow()

    listings_total = int(db.execute(
        select(func.count()).select_from(ProduceListing).where(ProduceListing.farmer_id == user.id)
    ).scalar() or 0)
    listings_active = int(db.execute(
        select(func.count()).select_from(ProduceListing).where(
            ProduceListing.farmer_id == user.id,
            ProduceListing.status.in_(["active", "partially_reserved"]),
        )
    ).scalar() or 0)
    volume_listed = float(db.execute(
        select(func.coalesce(func.sum(ProduceListing.quantity_kg), 0)).where(ProduceListing.farmer_id == user.id)
    ).scalar() or 0)
    volume_available = float(db.execute(
        select(func.coalesce(func.sum(ProduceListing.quantity_kg - ProduceListing.quantity_reserved), 0)).where(
            ProduceListing.farmer_id == user.id,
            ProduceListing.status.in_(["active", "partially_reserved"]),
        )
    ).scalar() or 0)
    orders_total = int(db.execute(
        select(func.count()).select_from(Order).where(Order.farmer_id == user.id)
    ).scalar() or 0)
    completed_orders = int(db.execute(
        select(func.count()).select_from(Order).where(
            Order.farmer_id == user.id, Order.status == COMPLETED_ORDER_STATUS
        )
    ).scalar() or 0)
    revenue = float(db.execute(
        select(func.coalesce(func.sum(Order.total_amount), 0)).where(
            Order.farmer_id == user.id, Order.status == COMPLETED_ORDER_STATUS
        )
    ).scalar() or 0)
    avg_match = db.execute(
        select(func.avg(Match.score)).join(ProduceListing, ProduceListing.id == Match.listing_id).where(
            ProduceListing.farmer_id == user.id
        )
    ).scalar()
    matches_total = int(db.execute(
        select(func.count()).select_from(Match).join(ProduceListing, ProduceListing.id == Match.listing_id).where(
            ProduceListing.farmer_id == user.id
        )
    ).scalar() or 0)
    farms_total = int(db.execute(
        select(func.count()).select_from(Farm).where(Farm.farmer_id == user.id)
    ).scalar() or 0)

    return FarmerAnalyticsOut(
        farmer_id=user.id,
        listings_total=listings_total,
        listings_active=listings_active,
        volume_listed_kg=round(volume_listed, 3),
        volume_available_kg=round(max(volume_available, 0.0), 3),
        completed_orders=completed_orders,
        revenue_ngn=round(revenue, 2),
        orders_total=orders_total,
        average_match_score=round(float(avg_match), 1) if avg_match is not None else None,
        matches_total=matches_total,
        farms_total=farms_total,
        verified=profile.verification_status == VERIFICATION_VERIFIED,
        reliability_score=float(profile.reliability_score or 0),
        period="all-time (no date window applied)",
        as_of=as_of,
        currency="NGN",
        sources={
            "listings": "produce_listings rows for this farmer",
            "volume_kg": "sum(produce_listings.quantity_kg) normalised at creation",
            "completed_orders": "orders with status='completed'",
            "revenue_ngn": "sum(orders.total_amount) for completed orders (NGN)",
            "average_match_score": "avg(matches.score) over this farmer's listings",
        },
    )


# --------------------------------------------------------------------------- #
# farms
# --------------------------------------------------------------------------- #
@router.post("/me/farms", response_model=FarmOut, status_code=201, summary="Register a farm")
def create_farm(payload: FarmIn, user: User = Depends(get_current_user),
                db: Session = Depends(get_db), meta=Depends(client_meta)):
    _require_farmer_profile(db, user)
    lat, lon, source = _coordinates(payload.state, payload.lga, payload.latitude, payload.longitude)
    if lat is None and lon is None:
        raise ValidationFailed(
            "Could not resolve coordinates: provide latitude/longitude or a known state/LGA",
            code="coordinates_unresolved",
        )
    farm = Farm(
        farmer_id=user.id,
        name=payload.name,
        state=payload.state,
        lga=payload.lga,
        ward=payload.ward,
        address=payload.address,
        latitude=lat,
        longitude=lon,
        size_ha=payload.size_ha,
        soil_type=payload.soil_type,
        irrigation_type=payload.irrigation_type,
        is_active=payload.is_active,
    )
    db.add(farm)
    db.flush()
    audit.record(db, action="farmer.farm_created", entity_type="farm", entity_id=farm.id, actor=user,
                 after=audit.snapshot(farm), **_meta(meta))
    db.commit()
    db.refresh(farm)
    out = _farm_out(farm)
    out.coordinates_source = source
    return out


@router.get("/me/farms", response_model=Page[FarmOut], summary="List my farms")
def list_farms(params: PageParams = Depends(), user: User = Depends(get_current_user),
               db: Session = Depends(get_db)):
    stmt = select(Farm).where(Farm.farmer_id == user.id).order_by(Farm.created_at.desc())
    rows, total = paginate_query(db, stmt, params)
    return Page[FarmOut](items=[_farm_out(row) for row in rows], meta=page_meta(total, params))


@router.patch("/me/farms/{farm_id}", response_model=FarmOut, summary="Update one of my farms")
def update_farm(farm_id: str, payload: FarmUpdate, user: User = Depends(get_current_user),
                db: Session = Depends(get_db), meta=Depends(client_meta)):
    farm = db.get(Farm, farm_id)
    if farm is None or farm.farmer_id != user.id:
        raise NotFoundError("Farm not found for this account", code="farm_not_found")
    before = audit.snapshot(farm)
    data = payload.model_dump(exclude_unset=True)
    for field, value in data.items():
        setattr(farm, field, value)
    if {"state", "lga", "latitude", "longitude"} & set(data):
        lat, lon, _ = _coordinates(farm.state, farm.lga, farm.latitude, farm.longitude)
        farm.latitude, farm.longitude = lat, lon
    audit.record(db, action="farmer.farm_updated", entity_type="farm", entity_id=farm.id, actor=user,
                 before=before, after=audit.snapshot(farm), **_meta(meta))
    db.commit()
    db.refresh(farm)
    return _farm_out(farm)


@router.delete("/me/farms/{farm_id}", summary="Delete one of my farms")
def delete_farm(farm_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db),
                meta=Depends(client_meta)):
    farm = db.get(Farm, farm_id)
    if farm is None or farm.farmer_id != user.id:
        raise NotFoundError("Farm not found for this account", code="farm_not_found")
    linked = db.execute(
        select(func.count()).select_from(PlantingRecord).where(PlantingRecord.farm_id == farm.id)
    ).scalar() or 0
    if linked:
        raise ConflictError(
            "Farm has planting records; deactivate it instead",
            code="farm_in_use", details={"planting_records": int(linked)},
        )
    before = audit.snapshot(farm)
    db.delete(farm)
    audit.record(db, action="farmer.farm_deleted", entity_type="farm", entity_id=farm_id, actor=user,
                 before=before, **_meta(meta))
    db.commit()
    return {"deleted": True, "farm_id": farm_id}


# --------------------------------------------------------------------------- #
# planting records
# --------------------------------------------------------------------------- #
@router.post("/me/planting-records", response_model=PlantingRecordOut, status_code=201,
             summary="Record a planting")
def create_planting_record(payload: PlantingRecordIn, user: User = Depends(get_current_user),
                           db: Session = Depends(get_db), meta=Depends(client_meta)):
    farm = db.get(Farm, payload.farm_id)
    if farm is None or farm.farmer_id != user.id:
        raise NotFoundError("Farm not found for this account", code="farm_not_found")
    crop = db.get(Crop, payload.crop_id)
    if crop is None:
        raise NotFoundError("Crop not found", code="crop_not_found")
    record = PlantingRecord(**payload.model_dump())
    db.add(record)
    db.flush()
    audit.record(db, action="farmer.planting_record_created", entity_type="planting_record",
                 entity_id=record.id, actor=user, after=audit.snapshot(record), **_meta(meta))
    db.commit()
    db.refresh(record)
    out = PlantingRecordOut.model_validate(record)
    out.crop_name = crop.name
    out.farm_name = farm.name
    return out


@router.get("/me/planting-records", response_model=Page[PlantingRecordOut], summary="List my planting records")
def list_planting_records(params: PageParams = Depends(), farm_id: str | None = Query(default=None),
                          crop_id: str | None = Query(default=None),
                          user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    stmt = (
        select(PlantingRecord, Crop.name, Farm.name)
        .join(Farm, Farm.id == PlantingRecord.farm_id)
        .join(Crop, Crop.id == PlantingRecord.crop_id)
        .where(Farm.farmer_id == user.id)
    )
    if farm_id:
        stmt = stmt.where(PlantingRecord.farm_id == farm_id)
    if crop_id:
        stmt = stmt.where(PlantingRecord.crop_id == crop_id)
    stmt = stmt.order_by(PlantingRecord.created_at.desc())
    rows = db.execute(stmt.offset(params.offset).limit(params.limit)).all()
    total = int(db.execute(
        select(func.count()).select_from(stmt.order_by(None).subquery())
    ).scalar() or 0)
    items = []
    for record, crop_name, farm_name in rows:
        out = PlantingRecordOut.model_validate(record)
        out.crop_name = crop_name
        out.farm_name = farm_name
        items.append(out)
    return Page[PlantingRecordOut](items=items, meta=page_meta(total, params))


@router.patch("/planting-records/{record_id}", response_model=PlantingRecordOut, summary="Update a planting record")
@planting_records_router.patch("/{record_id}", response_model=PlantingRecordOut,
                               summary="Update a planting record (root path from the contract)")
def update_planting_record(record_id: str, payload: PlantingRecordUpdate,
                           user: User = Depends(get_current_user), db: Session = Depends(get_db),
                           meta=Depends(client_meta)):
    record = db.get(PlantingRecord, record_id)
    if record is None:
        raise NotFoundError("Planting record not found", code="planting_record_not_found")
    farm = db.get(Farm, record.farm_id)
    if farm is None or (farm.farmer_id != user.id and user.role not in STAFF_ROLES):
        raise PermissionDenied("Not your planting record", code="not_owner")
    before = audit.snapshot(record)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(record, field, value)
    audit.record(db, action="farmer.planting_record_updated", entity_type="planting_record",
                 entity_id=record.id, actor=user, before=before, after=audit.snapshot(record), **_meta(meta))
    db.commit()
    db.refresh(record)
    out = PlantingRecordOut.model_validate(record)
    crop = db.get(Crop, record.crop_id)
    out.crop_name = crop.name if crop else None
    out.farm_name = farm.name
    return out


# --------------------------------------------------------------------------- #
# cooperatives
# --------------------------------------------------------------------------- #
@router.get("/cooperatives", response_model=Page[CooperativeOut], summary="List cooperatives")
def list_cooperatives(params: PageParams = Depends(), state: str | None = Query(default=None),
                      q: str | None = Query(default=None), db: Session = Depends(get_db),
                      user: User = Depends(get_current_user)):
    stmt = select(Cooperative)
    if state:
        stmt = stmt.where(Cooperative.state == state)
    if q:
        stmt = stmt.where(Cooperative.name.ilike(f"%{q.strip()}%"))
    stmt = stmt.order_by(Cooperative.name.asc())
    rows, total = paginate_query(db, stmt, params)
    items = []
    for row in rows:
        out = CooperativeOut.model_validate(row)
        out.farmers_count = int(db.execute(
            select(func.count()).select_from(FarmerProfile).where(FarmerProfile.cooperative_id == row.id)
        ).scalar() or 0)
        items.append(out)
    return Page[CooperativeOut](items=items, meta=page_meta(total, params))


@router.post("/cooperatives", response_model=CooperativeOut, status_code=201, summary="Create a cooperative")
def create_cooperative(payload: CooperativeIn, user: User = Depends(get_current_user),
                       db: Session = Depends(get_db), meta=Depends(client_meta)):
    if user.role not in (ROLE_COOPERATIVE_MANAGER,) + tuple(STAFF_ROLES):
        raise PermissionDenied("Only cooperative managers or staff may create cooperatives",
                               code="role_not_allowed")
    code = payload.code or f"COOP-{uuid.uuid4().hex[:8].upper()}"
    if db.execute(select(Cooperative).where(Cooperative.code == code)).scalar_one_or_none():
        raise ConflictError("Cooperative code already exists", code="cooperative_code_taken")
    coop = Cooperative(
        name=payload.name, code=code, state=payload.state, lga=payload.lga, address=payload.address,
        contact_name=payload.contact_name, contact_phone=payload.contact_phone,
        contact_email=payload.contact_email, member_count=payload.member_count,
        manager_id=user.id, notes=payload.notes,
    )
    db.add(coop)
    db.flush()
    audit.record(db, action="farmer.cooperative_created", entity_type="cooperative", entity_id=coop.id,
                 actor=user, after=audit.snapshot(coop), **_meta(meta))
    db.commit()
    db.refresh(coop)
    out = CooperativeOut.model_validate(coop)
    out.farmers_count = int(db.execute(
        select(func.count()).select_from(FarmerProfile).where(FarmerProfile.cooperative_id == coop.id)
    ).scalar() or 0)
    return out


@router.get("/cooperatives/{coop_id}", response_model=CooperativeOut, summary="Cooperative detail")
def get_cooperative(coop_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    coop = db.get(Cooperative, coop_id)
    if coop is None:
        raise NotFoundError("Cooperative not found", code="cooperative_not_found")
    out = CooperativeOut.model_validate(coop)
    out.farmers_count = int(db.execute(
        select(func.count()).select_from(FarmerProfile).where(FarmerProfile.cooperative_id == coop.id)
    ).scalar() or 0)
    return out


# --------------------------------------------------------------------------- #
# staff verification + detail (declared last: dynamic path segment)
# --------------------------------------------------------------------------- #
@router.post("/{farmer_id}/verify", response_model=VerificationOut, summary="Verify a farmer (staff)")
def verify_farmer(farmer_id: str, payload: VerificationIn,
                  user: User = Depends(require_permissions("admin:verify")),
                  db: Session = Depends(get_db), meta=Depends(client_meta)):
    profile = _get_profile(db, farmer_id)
    before = audit.snapshot(profile, ["verification_status", "verified_by", "verified_at"])
    profile.verification_status = payload.status
    if payload.status == VERIFICATION_VERIFIED:
        profile.verified_by = user.id
        profile.verified_at = utcnow()
        user_row = db.get(User, profile.user_id)
        if user_row is not None:
            user_row.verification_status = VERIFICATION_VERIFIED
            user_row.is_verified = True
    else:
        profile.verified_by = user.id
        profile.verified_at = utcnow()
        user_row = db.get(User, profile.user_id)
        if user_row is not None and payload.status == "rejected":
            user_row.verification_status = "rejected"
    audit.record(db, action=f"farmer.verification_{payload.status}", entity_type="farmer_profile",
                 entity_id=profile.id, actor=user, before=before, after=audit.snapshot(
                     profile, ["verification_status", "verified_by", "verified_at"]), **_meta(meta))
    notify(
        db, user=profile.user_id,
        title=f"Farmer verification {payload.status}",
        body=payload.note or f"Your farmer profile verification is now '{payload.status}'.",
        category="alerts", channels=("in_app",), template="farmer.verification",
        payload={"farmer_profile_id": profile.id, "status": payload.status},
        dedupe_key=f"farmer-verify:{profile.id}:{payload.status}",
    )
    db.commit()
    db.refresh(profile)
    return VerificationOut(entity="farmer", id=profile.id, verification_status=profile.verification_status,
                           verified_by=profile.verified_by, verified_at=profile.verified_at,
                           note=payload.note)


@router.get("/{farmer_id}", response_model=FarmerDetailOut, summary="Farmer profile detail")
def get_farmer(farmer_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    profile = _get_profile(db, farmer_id)
    return _profile_out(db, profile, detail=True, viewer=user)
