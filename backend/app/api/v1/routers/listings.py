"""Produce listing endpoints: marketplace search, moderation, images, voice intake, duplicates.

Also exports ``expire_listings(db)`` which other modules (jobs, agents, admin) can
call to move stale listings to ``expired`` - the listing analogue of the demand
expiry helper.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.constants import (
    GRADE_LABELS,
    LISTING_ACTIVE,
    LISTING_DRAFT,
    LISTING_EXPIRED,
    LISTING_PARTIALLY_RESERVED,
    LISTING_PENDING,
    LISTING_REJECTED,
    LISTING_RESERVED,
    LISTING_SELLABLE,
    LISTING_SOLD,
    LISTING_STATUSES,
    QUALITY_GRADES,
    ROLE_COOPERATIVE_MANAGER,
    STAFF_ROLES,
)
from app.core.config import settings
from app.core.db import get_db
from app.core.deps import client_meta, get_current_user, get_optional_user, require_permissions
from app.core.errors import ConflictError, NotFoundError, PermissionDenied, ValidationFailed
from app.core.pagination import Page, PageParams, page_meta, paginate_query
from app.models import (
    Cooperative,
    Crop,
    Farm,
    FarmerProfile,
    ProduceImage,
    ProduceListing,
    User,
    utcnow,
)
from app.schemas.listings import (
    DuplicateCandidate,
    DuplicateOut,
    ExtractedField,
    ListingCreate,
    ListingImageOut,
    ListingMatchOut,
    ListingOut,
    ListingUpdate,
    ModerationIn,
    ModerationOut,
    RefreshOut,
    ReserveIn,
    ReserveOut,
    VoiceExtraction,
    VoiceListingOut,
)
from app.services import audit, inventory, matching, storage, units as unit_service
from app.services.geo import KWARA_LGAS, STATE_CENTROIDS, bounding_box, haversine_km
from app.services.ids import business_reference
from app.services.notifications import notify

router = APIRouter()

SORT_OPTIONS = ["newest", "oldest", "price_asc", "price_desc", "freshness", "quantity_desc", "distance"]
DUPLICATE_WINDOW_DAYS = 7
DEFAULT_EXPIRY_HOURS = 72
MAX_EXPIRY_HOURS = 24 * 30

# Legal listing status transitions. Every value comes from ``app.constants``;
# ``constants.py`` has no transition table, so the listing domain owns this map
# (it only ever names constants' statuses - never new literals).
LISTING_TRANSITIONS: dict[str, list[str]] = {
    LISTING_DRAFT: [LISTING_PENDING, LISTING_ACTIVE, LISTING_REJECTED],
    LISTING_PENDING: [LISTING_ACTIVE, LISTING_REJECTED, LISTING_DRAFT],
    LISTING_ACTIVE: [LISTING_PARTIALLY_RESERVED, LISTING_RESERVED, LISTING_SOLD, LISTING_EXPIRED],
    LISTING_PARTIALLY_RESERVED: [LISTING_ACTIVE, LISTING_RESERVED, LISTING_SOLD, LISTING_EXPIRED],
    LISTING_RESERVED: [LISTING_ACTIVE, LISTING_SOLD, LISTING_EXPIRED],
    LISTING_SOLD: [],
    LISTING_EXPIRED: [LISTING_ACTIVE, LISTING_PENDING],
    LISTING_REJECTED: [LISTING_DRAFT, LISTING_PENDING],
}


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _meta(meta) -> dict:
    return {"ip_address": meta.ip, "user_agent": meta.user_agent, "request_id": meta.request_id}


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def available_kg(listing: ProduceListing) -> float:
    return round(max(float(listing.quantity_kg or 0) - float(listing.quantity_reserved or 0), 0.0), 3)


def _price_per_kg(listing: ProduceListing) -> float | None:
    if listing.unit_price is None:
        return None
    factor, _ = unit_service.default_kg_per_unit(listing.unit or "kg", listing.crop_name)
    if not factor:
        return None
    return round(float(listing.unit_price) / float(factor), 2)


def _listing_out(listing: ProduceListing, db: Session, *, distance_km: float | None = None,
                 farmer: User | None = None) -> ListingOut:
    out = ListingOut.model_validate(listing)
    out.available_kg = available_kg(listing)
    out.price_per_kg = _price_per_kg(listing)
    out.distance_km = distance_km
    farmer = farmer or db.get(User, listing.farmer_id)
    if farmer is not None:
        out.farmer_name = farmer.full_name
        out.farmer_verified = bool(farmer.is_verified)
    return out


def _can_manage(listing: ProduceListing, user: User, db: Session) -> bool:
    if listing.farmer_id == user.id:
        return True
    if user.role in STAFF_ROLES:
        return True
    if user.role == ROLE_COOPERATIVE_MANAGER and listing.cooperative_id:
        coop = db.get(Cooperative, listing.cooperative_id)
        if coop is not None and (coop.manager_id == user.id):
            return True
    return False


def _require_manage(listing: ProduceListing, user: User, db: Session) -> None:
    if not _can_manage(listing, user, db):
        raise PermissionDenied("You do not own this listing", code="not_listing_owner")


def _resolve_location(db: Session, user: User, farm: Farm | None, state: str | None, lga: str | None,
                      lat: float | None, lon: float | None) -> dict[str, Any]:
    state = state or (farm.state if farm else None) or user.state
    lga = lga or (farm.lga if farm else None) or user.lga
    if lat is not None and lon is not None:
        return {"state": state, "lga": lga, "latitude": lat, "longitude": lon, "source": "provided"}
    if farm is not None and farm.latitude is not None and farm.longitude is not None:
        return {"state": state, "lga": lga, "latitude": farm.latitude, "longitude": farm.longitude,
                "source": "farm"}
    from app.services.geo import resolve_coordinates

    resolved = resolve_coordinates(state, lga)
    if resolved:
        return {"state": state, "lga": lga, "latitude": resolved[0], "longitude": resolved[1],
                "source": "state_lga_centroid"}
    return {"state": state, "lga": lga, "latitude": None, "longitude": None, "source": "unresolved"}


def get_listing_or_404(db: Session, listing_id: str) -> ProduceListing:
    listing = db.get(ProduceListing, listing_id)
    if listing is None:
        listing = db.execute(
            select(ProduceListing).where(ProduceListing.reference == listing_id)
        ).scalar_one_or_none()
    if listing is None:
        raise NotFoundError("Listing not found", code="listing_not_found")
    return listing


UNIT_NORMALISE = {"ton": "tonne", "tons": "tonne", "kilo": "kg", "kilos": "kg", "bag": "bag_50",
                  "bags": "bag_50", "sack": "bag_50", "sacks": "bag_50", "litre": "litre", "liter": "litre"}


def normalise_unit(raw: str | None, default: str = "kg") -> str:
    if not raw:
        return default
    value = raw.strip().lower().rstrip("s") if raw.lower() not in UNIT_NORMALISE else raw.strip().lower()
    value = UNIT_NORMALISE.get(value, value)
    return value or default


# --------------------------------------------------------------------------- #
# creation
# --------------------------------------------------------------------------- #
@router.post("", response_model=ListingOut, status_code=201, summary="Create a listing (draft or active)")
def create_listing(payload: ListingCreate, user: User = Depends(require_permissions("listing:create")),
                   db: Session = Depends(get_db), meta=Depends(client_meta)):
    crop = db.get(Crop, payload.crop_id)
    if crop is None:
        crop = db.execute(select(Crop).where(func.lower(Crop.name) == payload.crop_id.lower())).scalar_one_or_none()
    if crop is None:
        raise NotFoundError("Crop not found", code="crop_not_found")
    if not crop.is_active:
        raise ValidationFailed("Crop is not active", code="crop_inactive")

    farm = None
    if payload.farm_id:
        farm = db.get(Farm, payload.farm_id)
        if farm is None or farm.farmer_id != user.id:
            raise NotFoundError("Farm not found for this account", code="farm_not_found")

    factor, factor_note = unit_service.kg_per_unit(db, payload.unit, crop.id, crop.name)
    quantity_kg = unit_service.to_kg(payload.quantity, payload.unit, factor)
    location = _resolve_location(db, user, farm, payload.state, payload.lga, payload.latitude, payload.longitude)

    now = utcnow()
    # Expiry is derived, not hard-coded: the crop's perishability profile is the
    # default lifetime, an explicit ``expires_in_hours`` overrides it, and a
    # declared availability window can shorten it further.
    perishability_hours = int(crop.perishability_hours or DEFAULT_EXPIRY_HOURS)
    if payload.expires_in_hours:
        expiry_hours = min(int(payload.expires_in_hours), MAX_EXPIRY_HOURS)
        expiry_basis = "requested_hours"
    else:
        expiry_hours = min(perishability_hours, MAX_EXPIRY_HOURS)
        expiry_basis = "crop_perishability_hours"
    expires_at = now + timedelta(hours=expiry_hours)
    if payload.available_until:
        availability_end = (datetime.combine(payload.available_until, datetime.min.time(), tzinfo=timezone.utc)
                            + timedelta(days=1))
        if availability_end < expires_at:
            expires_at = availability_end
            expiry_basis = "availability_window"
    expiry_hours = max(1, int((expires_at - now).total_seconds() // 3600))

    profile = db.execute(select(FarmerProfile).where(FarmerProfile.user_id == user.id)).scalar_one_or_none()
    listing = ProduceListing(
        reference=business_reference("listing"),
        farmer_id=user.id,
        farm_id=farm.id if farm else None,
        cooperative_id=payload.cooperative_id or (profile.cooperative_id if profile else None),
        crop_id=crop.id,
        crop_name=crop.name,
        crop_variety=payload.crop_variety,
        quantity=payload.quantity,
        unit=payload.unit,
        quantity_kg=quantity_kg,
        quantity_reserved=0,
        unit_price=payload.unit_price,
        currency="NGN",
        quality_grade=(payload.quality_grade or "").upper() or None,
        harvest_date=payload.harvest_date,
        available_from=payload.available_from,
        available_until=payload.available_until,
        expires_at=expires_at,
        status=LISTING_ACTIVE if payload.publish else LISTING_DRAFT,
        description=payload.description,
        photos=[],
        latitude=location["latitude"],
        longitude=location["longitude"],
        state=location["state"],
        lga=location["lga"],
        source_channel=payload.source_channel,
        is_demo=False,
    )
    db.add(listing)
    db.flush()

    if profile is not None:
        profile.total_listings = int(profile.total_listings or 0) + 1

    audit.record(db, action="listing.created", entity_type="produce_listing", entity_id=listing.id, actor=user,
                 after={**audit.snapshot(listing), "expiry_basis": expiry_basis,
                        "expiry_hours": expiry_hours, "unit_factor_kg": factor,
                        "unit_factor_note": factor_note, "location_source": location["source"]},
                 **_meta(meta))
    db.commit()
    db.refresh(listing)
    out = _listing_out(listing, db, farmer=user)
    out.risk_flags = list(listing.risk_flags or [])
    return out


# --------------------------------------------------------------------------- #
# search
# --------------------------------------------------------------------------- #
@router.get("", response_model=Page[ListingOut], summary="Marketplace search")
def search_listings(
    params: PageParams = Depends(),
    q: str | None = Query(default=None, description="Free-text search over crop, variety and description"),
    crop_id: str | None = Query(default=None),
    crop_name: str | None = Query(default=None),
    category: str | None = Query(default=None),
    state: str | None = Query(default=None),
    lga: str | None = Query(default=None),
    grade: str | None = Query(default=None),
    min_price: float | None = Query(default=None, ge=0),
    max_price: float | None = Query(default=None, ge=0),
    min_quantity_kg: float | None = Query(default=None, ge=0),
    available_before: date | None = Query(default=None),
    available_after: date | None = Query(default=None),
    radius_km: float | None = Query(default=None, gt=0, le=1000),
    lat: float | None = Query(default=None, ge=-90, le=90),
    lon: float | None = Query(default=None, ge=-180, le=180),
    status: str | None = Query(default=None, description="Comma separated; defaults to sellable statuses"),
    farmer_id: str | None = Query(default=None),
    sort: str = Query(default="newest"),
    db: Session = Depends(get_db),
    viewer: User | None = Depends(get_optional_user),
):
    if sort not in SORT_OPTIONS:
        raise ValidationFailed(f"sort must be one of {', '.join(SORT_OPTIONS)}", code="invalid_sort")
    if sort == "distance" and (lat is None or lon is None):
        raise ValidationFailed("sort=distance requires lat and lon", code="distance_requires_coordinates")

    stmt = select(ProduceListing)
    if status:
        statuses = [s.strip() for s in status.split(",") if s.strip()]
        unknown = [s for s in statuses if s not in LISTING_STATUSES]
        if unknown:
            raise ValidationFailed(f"Unknown listing status: {', '.join(unknown)}", code="invalid_status")
        stmt = stmt.where(ProduceListing.status.in_(statuses))
    else:
        stmt = stmt.where(ProduceListing.status.in_(LISTING_SELLABLE))
        # A listing whose expiry passed is no longer sellable, even before the expiry
        # job has flipped its status: hide it from the default marketplace listing.
        now = utcnow()
        stmt = stmt.where(or_(ProduceListing.expires_at.is_(None), ProduceListing.expires_at >= now))

    if crop_id:
        stmt = stmt.where(ProduceListing.crop_id == crop_id)
    if crop_name:
        stmt = stmt.where(func.lower(ProduceListing.crop_name) == crop_name.lower())
    if category:
        crop_ids = [c.id for c in db.execute(select(Crop).where(func.lower(Crop.category) == category.lower())).scalars()]
        stmt = stmt.where(ProduceListing.crop_id.in_(crop_ids))
    if state:
        stmt = stmt.where(func.lower(ProduceListing.state) == state.lower())
    if lga:
        stmt = stmt.where(func.lower(ProduceListing.lga) == lga.lower())
    if grade:
        stmt = stmt.where(func.upper(ProduceListing.quality_grade) == grade.upper())
    if min_price is not None:
        stmt = stmt.where(ProduceListing.unit_price.is_not(None), ProduceListing.unit_price >= min_price)
    if max_price is not None:
        stmt = stmt.where(ProduceListing.unit_price.is_not(None), ProduceListing.unit_price <= max_price)
    if min_quantity_kg is not None:
        stmt = stmt.where(ProduceListing.quantity_kg >= min_quantity_kg)
    if available_before:
        stmt = stmt.where(ProduceListing.available_from.is_(None) | (ProduceListing.available_from <= available_before))
    if available_after:
        stmt = stmt.where(ProduceListing.available_from.is_not(None), ProduceListing.available_from >= available_after)
    if farmer_id:
        stmt = stmt.where(ProduceListing.farmer_id == farmer_id)
    if q:
        term = f"%{q.strip()}%"
        stmt = stmt.where(or_(ProduceListing.crop_name.ilike(term), ProduceListing.crop_variety.ilike(term),
                             ProduceListing.description.ilike(term), ProduceListing.reference.ilike(term)))

    center = None
    if radius_km and lat is not None and lon is not None:
        center = (lat, lon)
        min_lat, max_lat, min_lon, max_lon = bounding_box(lat, lon, radius_km)
        stmt = stmt.where(
            ProduceListing.latitude.is_not(None),
            ProduceListing.longitude.is_not(None),
            ProduceListing.latitude.between(min_lat, max_lat),
            ProduceListing.longitude.between(min_lon, max_lon),
        )
    elif radius_km and (lat is None or lon is None):
        raise ValidationFailed("radius_km requires lat and lon", code="radius_requires_coordinates")

    order = {
        "newest": ProduceListing.created_at.desc(),
        "oldest": ProduceListing.created_at.asc(),
        "price_asc": ProduceListing.unit_price.asc(),
        "price_desc": ProduceListing.unit_price.desc(),
        "freshness": ProduceListing.expires_at.asc(),
        "quantity_desc": ProduceListing.quantity_kg.desc(),
        "distance": ProduceListing.created_at.desc(),
    }[sort]
    stmt = stmt.order_by(order)

    if center is None:
        rows, total = paginate_query(db, stmt, params)
        items = [_listing_out(row, db) for row in rows]
    else:
        candidates = list(db.execute(stmt.limit(500)).scalars().all())
        scored = []
        for row in candidates:
            distance = haversine_km(center[0], center[1], row.latitude, row.longitude)
            if distance is not None and distance <= radius_km:
                scored.append((row, distance))
        if sort == "distance":
            scored.sort(key=lambda pair: pair[1])
        total = len(scored)
        window = scored[params.offset: params.offset + params.limit]
        items = [_listing_out(row, db, distance_km=round(distance, 2)) for row, distance in window]

    return Page[ListingOut](
        items=items, meta=page_meta(total, params),
        filters={"q": q, "crop_id": crop_id, "category": category, "state": state, "lga": lga,
                 "grade": grade, "min_price": min_price, "max_price": max_price, "sort": sort,
                 "radius_km": radius_km, "status": status or "sellable",
                 "price_basis": "asking price per listing unit (unit_price)"},
    )


@router.get("/mine", response_model=Page[ListingOut], summary="My listings")
def my_listings(params: PageParams = Depends(), status: str | None = Query(default=None),
                user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    stmt = select(ProduceListing).where(ProduceListing.farmer_id == user.id)
    if status:
        stmt = stmt.where(ProduceListing.status.in_([s.strip() for s in status.split(",") if s.strip()]))
    stmt = stmt.order_by(ProduceListing.created_at.desc())
    rows, total = paginate_query(db, stmt, params)
    return Page[ListingOut](items=[_listing_out(row, db, farmer=user) for row in rows],
                            meta=page_meta(total, params), filters={"status": status})


@router.get("/meta/filters", summary="Filter metadata for the marketplace UI")
def filter_metadata(db: Session = Depends(get_db)):
    crops = db.execute(select(Crop).where(Crop.is_active.is_(True)).order_by(Crop.name.asc())).scalars().all()
    price_bounds = db.execute(
        select(func.min(ProduceListing.unit_price), func.max(ProduceListing.unit_price)).where(
            ProduceListing.status.in_(LISTING_SELLABLE), ProduceListing.unit_price.is_not(None)
        )
    ).one()
    lgas = db.execute(
        select(ProduceListing.lga).where(ProduceListing.lga.is_not(None)).distinct()
    ).scalars().all()
    return {
        "crops": [{"id": c.id, "name": c.name, "category": c.category, "default_unit": c.default_unit}
                  for c in crops],
        "categories": sorted({c.category for c in crops}),
        "grades": list(QUALITY_GRADES),
        "grade_labels": GRADE_LABELS,
        "states": sorted(STATE_CENTROIDS.keys()),
        "lgas": sorted(set(list(KWARA_LGAS.keys()) + [l for l in lgas if l])),
        "units": sorted({c.default_unit for c in crops}),
        "sort_options": SORT_OPTIONS,
        "statuses": list(LISTING_STATUSES),
        "sellable_statuses": list(LISTING_SELLABLE),
        "price_range_ngn": {"min": float(price_bounds[0] or 0), "max": float(price_bounds[1] or 0),
                            "basis": "min/max asking unit_price across sellable listings (database rows)"},
    }


@router.get("/duplicates/{listing_id}", response_model=DuplicateOut, summary="Duplicate detection")
def duplicates(listing_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    listing = get_listing_or_404(db, listing_id)
    if user.role not in STAFF_ROLES and listing.farmer_id != user.id:
        raise PermissionDenied("Only the owner or staff may inspect duplicates", code="not_listing_owner")

    since = utcnow() - timedelta(days=DUPLICATE_WINDOW_DAYS)
    candidates = db.execute(
        select(ProduceListing).where(
            ProduceListing.id != listing.id,
            ProduceListing.farmer_id == listing.farmer_id,
            ProduceListing.crop_id == listing.crop_id,
            ProduceListing.created_at >= since,
        )
    ).scalars().all()

    quantity = float(listing.quantity_kg or 0)
    out: list[DuplicateCandidate] = []
    for candidate in candidates:
        cand_qty = float(candidate.quantity_kg or 0)
        reasons: list[str] = ["same farmer", "same crop", f"created within {DUPLICATE_WINDOW_DAYS} days"]
        similarity = 0.5
        if quantity > 0:
            delta = abs(cand_qty - quantity) / quantity
            if delta <= 0.25:
                reasons.append(f"quantity within {int(delta * 100)}% of {quantity:g} kg")
                similarity += 0.2 * (1 - delta / 0.25)
        windows_overlap = True
        if listing.available_from and candidate.available_until:
            windows_overlap = listing.available_from <= candidate.available_until
        if listing.available_until and candidate.available_from:
            windows_overlap = windows_overlap and candidate.available_from <= listing.available_until
        if windows_overlap:
            reasons.append("availability windows overlap")
            similarity += 0.2
        if listing.unit_price and candidate.unit_price:
            price_delta = abs(float(candidate.unit_price) - float(listing.unit_price)) / float(listing.unit_price)
            if price_delta <= 0.1:
                reasons.append("asking price within 10%")
                similarity += 0.1 * (1 - price_delta / 0.1)
        out.append(DuplicateCandidate(
            listing_id=candidate.id, reference=candidate.reference, crop_name=candidate.crop_name,
            quantity_kg=round(cand_qty, 3), unit_price=candidate.unit_price, status=candidate.status,
            created_at=candidate.created_at, similarity=round(min(similarity, 1.0), 2), reasons=reasons,
        ))
    out.sort(key=lambda c: c.similarity, reverse=True)
    return DuplicateOut(listing_id=listing.id, candidates=out)


# --------------------------------------------------------------------------- #
# voice intake (deterministic extractor)
# --------------------------------------------------------------------------- #
CROP_SYNONYMS: dict[str, dict[str, list[str]]] = {
    "tomato": {"en": ["tomato", "tomatoes"], "yo": ["tomati"], "ha": ["tumatir", "tumatiri"], "ig": ["tomato"]},
    "pepper": {"en": ["pepper", "peppers", "chilli", "tatashe"], "yo": ["ata", "ata rodo"], "ha": ["attarugu", "barkono"], "ig": ["ose"]},
    "onion": {"en": ["onion", "onions"], "yo": ["alubosa"], "ha": ["albasa"], "ig": ["yabasi", "yabasị"]},
    "okra": {"en": ["okra"], "yo": ["ila"], "ha": ["kubewa"], "ig": ["okwuru"]},
    "maize": {"en": ["maize", "corn"], "yo": ["agbado"], "ha": ["masara"], "ig": ["oka", "ọka"]},
    "rice": {"en": ["rice", "paddy"], "yo": ["iresi"], "ha": ["shinkafa"], "ig": ["osikapa"]},
    "yam": {"en": ["yam", "yams"], "yo": ["isu"], "ha": ["doya"], "ig": ["ji"]},
    "cassava": {"en": ["cassava", "garri", "gari"], "yo": ["ege", "gbaguda"], "ha": ["rogo"], "ig": ["akpu", "akpụ"]},
    "plantain": {"en": ["plantain", "plantains"], "yo": ["ogede"], "ha": ["ayaba"], "ig": ["unere"]},
    "cowpea": {"en": ["cowpea", "beans", "bean"], "yo": ["ewa"], "ha": ["wake"], "ig": ["agwa"]},
    "groundnut": {"en": ["groundnut", "groundnuts", "peanut"], "yo": ["epa"], "ha": ["gyada"], "ig": ["ahuekere"]},
    "sorghum": {"en": ["sorghum", "guinea corn"], "yo": ["sorghum"], "ha": ["dawa"], "ig": ["sorghum"]},
    "soybean": {"en": ["soybean", "soya"], "yo": ["soya"], "ha": ["waken soya"], "ig": ["soya"]},
    "ginger": {"en": ["ginger"], "yo": ["atale"], "ha": ["citta"], "ig": ["jinja"]},
    "mango": {"en": ["mango", "mangoes"], "yo": ["mangoro"], "ha": ["mangoro"], "ig": ["mango"]},
    "sesame": {"en": ["sesame", "beniseed"], "yo": ["sesame"], "ha": ["ridi"], "ig": ["sesame"]},
}

UNIT_SYNONYMS: dict[str, list[str]] = {
    "crate": ["crate", "crates", "kereji"],
    "basket": ["basket", "baskets", "koko"],
    "bag_100": ["100kg bag", "100 kg bag", "jute bag", "big bag"],
    "bag_50": ["50kg bag", "50 kg bag", "bag_50"],
    "bag": ["bag", "bags", "sacks", "sack"],
    "kg": ["kg", "kilo", "kilos", "kilogram", "kilograms"],
    "tonne": ["tonne", "tonnes", "ton", "tons"],
    "tuber": ["tuber", "tubers"],
    "bunch": ["bunch", "bunches"],
    "litre": ["litre", "litres", "liter", "liters"],
}

NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30,
    "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "hundred": 100, "dozen": 12, "half": 0.5,
}

LANGUAGE_MARKERS = {"yo": ["tomati", "alubosa", "agbado", "iresi", "isu", "ege", "ogede", "ewa", "epa", "ata"],
                    "ha": ["tumatir", "albasa", "masara", "shinkafa", "doya", "rogo", "ayaba", "wake", "gyada", "dawa"],
                    "ig": ["yabasi", "ọka", "osikapa", "ji", "akpu", "unere", "agwa", "ahuekere", "ose", "okwuru"]}

_PRICE_RE = re.compile(r"(?:₦|n|ngn|naira)?\s*([0-9][0-9,\.]{2,})\s*(k|thousand|naira|ngn|₦)?", re.IGNORECASE)


class _Extraction:
    """Deterministic, dependency-free extraction of listing fields from speech text."""

    def __init__(self, transcript: str):
        self.text = transcript or ""
        self.lower = self.text.lower()
        self.fields: dict[str, ExtractedField] = {}

    def crop(self) -> None:
        best: tuple[int, str, str, str] | None = None
        for crop, langs in CROP_SYNONYMS.items():
            for lang, words in langs.items():
                for word in words:
                    if word and word.lower() in self.lower:
                        rank = len(word)
                        if best is None or rank > best[0]:
                            best = (rank, crop, word, lang)
        if best:
            _, crop, word, lang = best
            self.fields["crop"] = ExtractedField(value=crop, confidence=0.9 if len(word) > 5 else 0.75,
                                                 matched_text=word, source=f"rule_based_extractor:{lang}")
            self.fields["crop"].source = f"rule_based_extractor:{lang}"

    def quantity(self) -> None:
        match = re.search(r"(?<![0-9])([0-9]{1,6}(?:[\.,][0-9]{1,3})?)\s*(crates?|baskets?|bags?|kg|kilos?|tonnes?|tons?|tubers?|bunch(?:es)?|litres?)",
                          self.lower)
        if match:
            value = float(match.group(1).replace(",", ""))
            self.fields["quantity"] = ExtractedField(value=value, confidence=0.9, matched_text=match.group(0))
            self.fields["unit"] = ExtractedField(value=match.group(2).rstrip("s"), confidence=0.8,
                                                 matched_text=match.group(2))
            return
        for word, value in NUMBER_WORDS.items():
            if re.search(rf"\b{word}\b", self.lower):
                self.fields["quantity"] = ExtractedField(value=value, confidence=0.55, matched_text=word,
                                                         source="rule_based_extractor:number_word")
                break
        for unit, words in UNIT_SYNONYMS.items():
            for word in words:
                if re.search(rf"\b{re.escape(word)}\b", self.lower):
                    self.fields["unit"] = ExtractedField(
                        value=normalise_unit(unit), confidence=0.7, matched_text=word
                    )
                    return

    def price(self) -> None:
        best = None
        for match in _PRICE_RE.finditer(self.text):
            raw = match.group(1)
            if not raw:
                continue
            try:
                value = float(raw.replace(",", ""))
            except ValueError:
                continue
            if value < 100:
                continue
            best = (value * 1000 if (match.group(2) or "").lower() in {"k", "thousand"} else value, match.group(0))
        if best:
            self.fields["unit_price"] = ExtractedField(value=round(best[0], 2), confidence=0.8,
                                                       matched_text=best[1])

    def location(self) -> None:
        for state in STATE_CENTROIDS:
            if re.search(rf"\b{re.escape(state.lower())}\b", self.lower):
                self.fields["state"] = ExtractedField(value=state, confidence=0.85, matched_text=state)
                break
        for lga in KWARA_LGAS:
            if re.search(rf"\b{re.escape(lga.lower())}\b", self.lower):
                self.fields["lga"] = ExtractedField(value=lga, confidence=0.8, matched_text=lga)
                self.fields.setdefault("state", ExtractedField(value="Kwara", confidence=0.7,
                                                               matched_text="Kwara (inferred from LGA)"))
                break

    def grade(self) -> None:
        match = re.search(r"\bgrade\s*([a-d])\b", self.lower)
        if match:
            self.fields["quality_grade"] = ExtractedField(value=match.group(1).upper(), confidence=0.9,
                                                          matched_text=match.group(0))

    def harvest_date(self) -> None:
        """Harvest/ready date: absolute dates first, then simple relative phrases."""
        iso = re.search(r"\b(20[0-9]{2}-[01][0-9]-[0-3][0-9])\b", self.lower)
        if iso:
            self.fields["harvest_date"] = ExtractedField(value=iso.group(1), confidence=0.9,
                                                         matched_text=iso.group(1))
            return
        dmy = re.search(r"\b([0-3]?[0-9])/([01]?[0-9])/(20[0-9]{2})\b", self.lower)
        if dmy:
            day, month, year = (int(dmy.group(1)), int(dmy.group(2)), int(dmy.group(3)))
            try:
                value = date(year, month, day)
            except ValueError:
                value = None
            if value is not None:
                self.fields["harvest_date"] = ExtractedField(value=value.isoformat(), confidence=0.85,
                                                             matched_text=dmy.group(0))
                return
        relative = {
            "today": 0, "tomorrow": 1, "next week": 7, "in a week": 7, "next month": 30,
        }
        for phrase, days in relative.items():
            if re.search(rf"\b{re.escape(phrase)}\b", self.lower):
                value = (date.today() + timedelta(days=days)).isoformat()
                self.fields["harvest_date"] = ExtractedField(value=value, confidence=0.6,
                                                             matched_text=phrase,
                                                             source="rule_based_extractor:relative_date")
                return
        in_days = re.search(r"\bin\s+([0-9]{1,2})\s+days?\b", self.lower)
        if in_days:
            value = (date.today() + timedelta(days=int(in_days.group(1)))).isoformat()
            self.fields["harvest_date"] = ExtractedField(value=value, confidence=0.7,
                                                         matched_text=in_days.group(0),
                                                         source="rule_based_extractor:relative_date")

    def run(self) -> VoiceExtraction:
        self.crop()
        self.quantity()
        self.price()
        self.location()
        self.grade()
        self.harvest_date()
        language, confidence = self._language()
        missing = [f for f in ("crop", "quantity", "unit", "unit_price", "state") if f not in self.fields]
        notes = []
        if "unit_price" in self.fields:
            notes.append("Price was spoken; it is proposed only and requires explicit confirmation.")
        if "quantity" in self.fields and "unit" not in self.fields:
            notes.append("Quantity detected without a unit; confirm kilograms or crates before publishing.")
        if self.stt_configured:
            notes.append("A speech provider is configured but this endpoint used the deterministic "
                         "rule-based extractor; treat the values as proposals.")
        else:
            notes.append(
                "No speech-to-text provider is configured (LLM_PROVIDER=heuristic): the extraction is a "
                "deterministic rule-based heuristic over the supplied transcript, not a live transcription."
            )
        return VoiceExtraction(
            transcript=self.text, language=language, language_confidence=confidence, fields=self.fields,
            missing_fields=missing, needs_confirmation=True, provider="heuristic",
            provider_configured=self.stt_configured,
            confirmation_required_fields=[f for f in ("crop", "quantity", "unit", "unit_price",
                                                      "harvest_date") if f in self.fields],
            notes=notes,
        )

    @property
    def stt_configured(self) -> bool:
        """True only when a real speech/LLM provider is configured in settings."""
        return bool(settings.llm_api_key) and settings.llm_provider != "heuristic"

    def _language(self) -> tuple[str, float]:
        scores = {"en": 0.4}
        for lang, words in LANGUAGE_MARKERS.items():
            scores[lang] = sum(1 for w in words if re.search(rf"\b{re.escape(w)}\b", self.lower))
        best = max(scores, key=scores.get)
        total = sum(scores.values()) or 1
        return best, round(min(scores[best] / total + 0.3, 0.99), 2)


@router.post("/voice", response_model=VoiceListingOut, summary="Voice/text listing intake (needs confirmation)")
async def voice_listing(
    audio: UploadFile | None = File(default=None),
    transcript: str | None = Form(default=None),
    confirm: bool = Form(default=False),
    language_hint: str | None = Form(default=None),
    user: User = Depends(require_permissions("listing:create")),
    db: Session = Depends(get_db),
    meta=Depends(client_meta),
):
    text = (transcript or "").strip()
    notes: list[str] = []
    if not text and audio is not None:
        notes.append(
            "Audio received but no live speech-to-text provider is configured (LLM_PROVIDER=heuristic); "
            "send a transcript to extract fields."
        )
    if not text and audio is None:
        raise ValidationFailed("Provide an audio file or a transcript", code="missing_voice_input")

    extraction = _Extraction(text).run()
    if language_hint in {"en", "yo", "ha", "ig"}:
        extraction.language = language_hint
    extraction.notes.extend(notes)

    created_listing = None
    created = False
    if confirm:
        if text == "":
            raise ValidationFailed("Cannot create a listing from audio without a transcript",
                                   code="transcript_required")
        crop_field = extraction.fields.get("crop")
        quantity_field = extraction.fields.get("quantity")
        if crop_field is None or quantity_field is None:
            raise ValidationFailed(
                "Crop and quantity must be confirmed before creating the draft",
                code="confirmation_incomplete",
                details={"missing": [f for f in ("crop", "quantity") if f not in extraction.fields]},
            )
        crop = db.execute(select(Crop).where(func.lower(Crop.name) == str(crop_field.value).lower())).scalar_one_or_none()
        if crop is None:
            raise ValidationFailed(f"Crop '{crop_field.value}' is not in the catalogue",
                                   code="unknown_crop")
        unit = str(extraction.fields.get("unit").value) if extraction.fields.get("unit") else crop.default_unit
        factor, _ = unit_service.kg_per_unit(db, unit, crop.id, crop.name)
        state = extraction.fields.get("state")
        lga = extraction.fields.get("lga")
        location = _resolve_location(db, user, None, state.value if state else None,
                                     lga.value if lga else None, None, None)
        price = extraction.fields.get("unit_price")
        harvest_field = extraction.fields.get("harvest_date")
        harvest_date = None
        if harvest_field is not None:
            try:
                harvest_date = date.fromisoformat(str(harvest_field.value))
            except ValueError:  # pragma: no cover - defensive
                harvest_date = None
        perishability_hours = min(int(crop.perishability_hours or DEFAULT_EXPIRY_HOURS), MAX_EXPIRY_HOURS)
        listing = ProduceListing(
            reference=business_reference("listing"), farmer_id=user.id, crop_id=crop.id, crop_name=crop.name,
            quantity=float(quantity_field.value), unit=unit,
            quantity_kg=unit_service.to_kg(float(quantity_field.value), unit, factor), quantity_reserved=0,
            unit_price=float(price.value) if price else None, currency="NGN",
            quality_grade=(extraction.fields["quality_grade"].value if "quality_grade" in extraction.fields else None),
            harvest_date=harvest_date,
            expires_at=utcnow() + timedelta(hours=perishability_hours),
            status=LISTING_DRAFT, description=f"Voice listing draft: {text[:400]}",
            photos=[], latitude=location["latitude"], longitude=location["longitude"],
            state=location["state"], lga=location["lga"], source_channel="voice",
            risk_flags=["voice_extraction_confirmed"],
        )
        db.add(listing)
        db.flush()
        audit.record(db, action="listing.voice_created", entity_type="produce_listing", entity_id=listing.id,
                     actor=user, after=audit.snapshot(listing), **_meta(meta))
        db.commit()
        db.refresh(listing)
        created_listing = _listing_out(listing, db, farmer=user)
        created = True

    return VoiceListingOut(
        extraction=extraction, listing=created_listing, created=created,
        provider=extraction.provider,
        confirmation_required_fields=extraction.confirmation_required_fields,
    )


# --------------------------------------------------------------------------- #
# detail & owner mutations
# --------------------------------------------------------------------------- #
@router.get("/{listing_id}", response_model=ListingOut, summary="Listing detail (increments views)")
def get_listing(listing_id: str, db: Session = Depends(get_db),
                viewer: User | None = Depends(get_optional_user)):
    listing = get_listing_or_404(db, listing_id)
    listing.views = int(listing.views or 0) + 1
    db.commit()
    db.refresh(listing)
    return _listing_out(listing, db)


@router.patch("/{listing_id}", response_model=ListingOut, summary="Update a listing (owner or staff)")
def update_listing(listing_id: str, payload: ListingUpdate, user: User = Depends(get_current_user),
                   db: Session = Depends(get_db), meta=Depends(client_meta)):
    listing = get_listing_or_404(db, listing_id)
    _require_manage(listing, user, db)
    before = audit.snapshot(listing)
    data = payload.model_dump(exclude_unset=True)

    if data.get("farm_id"):
        farm = db.get(Farm, data["farm_id"])
        if farm is None or (farm.farmer_id != listing.farmer_id and user.role not in STAFF_ROLES):
            raise NotFoundError("Farm not found for this listing", code="farm_not_found")

    if data.get("status"):
        if data["status"] not in LISTING_STATUSES:
            raise ValidationFailed(f"Unknown status '{data['status']}'", code="invalid_status")
        allowed = LISTING_TRANSITIONS.get(listing.status, [])
        if data["status"] != listing.status and data["status"] not in allowed:
            raise ConflictError(
                f"Listing cannot move from '{listing.status}' to '{data['status']}'",
                code="invalid_status_transition",
                details={"from": listing.status, "to": data["status"], "allowed": allowed},
            )

    new_quantity = data.get("quantity", listing.quantity)
    new_unit = data.get("unit", listing.unit)
    if "quantity" in data or "unit" in data:
        if float(new_quantity) < float(listing.quantity_reserved or 0):
            raise ValidationFailed(
                "Quantity cannot be below the quantity already reserved",
                code="quantity_below_reserved",
                details={"reserved_kg": float(listing.quantity_reserved or 0)},
            )
        crop = db.get(Crop, listing.crop_id)
        factor, _ = unit_service.kg_per_unit(db, new_unit, listing.crop_id, crop.name if crop else listing.crop_name)
        listing.quantity = float(new_quantity)
        listing.unit = new_unit
        listing.quantity_kg = unit_service.to_kg(float(new_quantity), new_unit, factor)

    if data.get("expires_in_hours"):
        listing.expires_at = utcnow() + timedelta(hours=min(int(data["expires_in_hours"]), MAX_EXPIRY_HOURS))
    if "latitude" in data or "longitude" in data or "state" in data or "lga" in data:
        location = _resolve_location(db, user, None, data.get("state", listing.state),
                                     data.get("lga", listing.lga),
                                     data.get("latitude", listing.latitude),
                                     data.get("longitude", listing.longitude))
        listing.state = location["state"]
        listing.lga = location["lga"]
        listing.latitude = location["latitude"]
        listing.longitude = location["longitude"]

    for field in ("crop_variety", "unit_price", "quality_grade", "harvest_date", "available_from",
                  "available_until", "description", "status", "farm_id"):
        if field in data:
            value = data[field]
            if field == "quality_grade" and value:
                value = str(value).upper()
            setattr(listing, field, value)

    audit.record(db, action="listing.updated", entity_type="produce_listing", entity_id=listing.id, actor=user,
                 before=before, after=audit.snapshot(listing), **_meta(meta))
    db.commit()
    db.refresh(listing)
    return _listing_out(listing, db)


@router.delete("/{listing_id}", summary="Delete a listing (owner or staff)")
def delete_listing(listing_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db),
                   meta=Depends(client_meta)):
    from app.models import Order

    listing = get_listing_or_404(db, listing_id)
    _require_manage(listing, user, db)
    if float(listing.quantity_reserved or 0) > 0:
        raise ConflictError("Listing has reserved stock; release reservations first", code="listing_reserved")
    orders = int(db.execute(
        select(func.count()).select_from(Order).where(Order.listing_id == listing.id)
    ).scalar() or 0)
    if orders:
        raise ConflictError("Listing has orders and cannot be deleted", code="listing_has_orders",
                            details={"orders": orders})
    before = audit.snapshot(listing)
    for image in db.execute(select(ProduceImage).where(ProduceImage.listing_id == listing.id)).scalars().all():
        db.delete(image)
    db.delete(listing)
    audit.record(db, action="listing.deleted", entity_type="produce_listing", entity_id=listing_id, actor=user,
                 before=before, **_meta(meta))
    db.commit()
    return {"deleted": True, "listing_id": listing_id}


@router.post("/{listing_id}/submit", response_model=ListingOut, summary="Submit a draft for review")
def submit_listing(listing_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db),
                   meta=Depends(client_meta)):
    listing = get_listing_or_404(db, listing_id)
    _require_manage(listing, user, db)
    if listing.status not in (LISTING_DRAFT, LISTING_REJECTED, LISTING_EXPIRED):
        raise ConflictError(f"Listing in status '{listing.status}' cannot be submitted",
                            code="invalid_status_transition")
    before = {"status": listing.status}
    listing.status = LISTING_PENDING
    listing.moderation_note = None
    audit.record(db, action="listing.submitted", entity_type="produce_listing", entity_id=listing.id, actor=user,
                 before=before, after={"status": listing.status}, **_meta(meta))
    db.commit()
    db.refresh(listing)
    return _listing_out(listing, db)


@router.post("/{listing_id}/reserve", response_model=ReserveOut, summary="Reserve stock atomically (409 on over-reservation)")
def reserve_listing(listing_id: str, payload: ReserveIn, user: User = Depends(get_current_user),
                    db: Session = Depends(get_db), meta=Depends(client_meta)):
    listing = get_listing_or_404(db, listing_id)
    expires_at = _aware(listing.expires_at)
    if listing.status == LISTING_EXPIRED or (expires_at is not None and expires_at < utcnow()):
        raise ConflictError("Listing has expired and cannot be reserved", code="listing_expired",
                            details={"status": listing.status,
                                     "expires_at": expires_at.isoformat() if expires_at else None})

    # ``inventory.reserve`` is a single conditional UPDATE
    # (quantity_reserved + qty <= quantity_kg) guarded by its rowcount; nothing is
    # read-modify-written in Python, so concurrent callers cannot over-commit stock.
    result = inventory.reserve(db, listing.id, payload.quantity_kg, ttl_minutes=payload.ttl_minutes)
    if not result["success"]:
        db.rollback()
        raise ConflictError(
            "Insufficient available quantity for this reservation",
            code="insufficient_stock",
            details={"requested_kg": round(float(payload.quantity_kg), 3),
                     "remaining_kg": result.get("remaining_kg"),
                     "reason": result.get("reason")},
        )

    db.refresh(listing)
    reserved = float(listing.quantity_reserved or 0)
    total = float(listing.quantity_kg or 0)
    if reserved >= total and listing.status in LISTING_SELLABLE:
        listing.status = LISTING_RESERVED
    elif reserved > 0 and listing.status == LISTING_ACTIVE:
        listing.status = LISTING_PARTIALLY_RESERVED

    audit.record(
        db, action="listing.reserved" if result["success"] else "listing.reserve_failed",
        entity_type="produce_listing", entity_id=listing.id, actor=user,
        after={"quantity_kg": round(float(payload.quantity_kg), 3), "success": result["success"],
               "remaining_kg": result.get("remaining_kg"), "status": listing.status,
               "reservation_id": result.get("reservation_id"), "ttl_minutes": payload.ttl_minutes},
        **_meta(meta),
    )
    db.commit()
    return ReserveOut(
        success=True,
        listing_id=listing.id,
        quantity_kg=round(float(payload.quantity_kg), 3),
        remaining_kg=result["remaining_kg"],
        reserved_total_kg=result["reserved_total_kg"],
        reservation_id=result["reservation_id"],
        expires_at=datetime.fromisoformat(result["expires_at"]) if result.get("expires_at") else None,
        reason=None,
    )


@router.post("/{listing_id}/moderate", response_model=ModerationOut, summary="Approve or reject a listing (staff)")
def moderate_listing(listing_id: str, payload: ModerationIn,
                     user: User = Depends(require_permissions("listing:moderate")),
                     db: Session = Depends(get_db), meta=Depends(client_meta)):
    listing = get_listing_or_404(db, listing_id)
    if payload.decision == "reject" and not (payload.note or "").strip():
        raise ValidationFailed("A rejection must include a reason", code="moderation_reason_required")
    previous = listing.status
    listing.status = LISTING_ACTIVE if payload.decision == "approve" else LISTING_REJECTED
    listing.moderation_note = payload.note
    if payload.risk_flags is not None:
        listing.risk_flags = payload.risk_flags
    if payload.decision == "approve" and (_aware(listing.expires_at) is None or _aware(listing.expires_at) < utcnow()):
        listing.expires_at = utcnow() + timedelta(hours=DEFAULT_EXPIRY_HOURS)
    audit.record(db, action=f"listing.moderated_{payload.decision}", entity_type="produce_listing",
                 entity_id=listing.id, actor=user, before={"status": previous},
                 after={"status": listing.status, "note": payload.note}, **_meta(meta))
    notify(
        db, user=listing.farmer_id,
        title=f"Listing {payload.decision}d",
        body=payload.note or (
            f"Your listing {listing.reference} ({listing.crop_name}) was {payload.decision}d."
        ),
        category="alerts", channels=("in_app",), template="listing.moderated",
        payload={"listing_id": listing.id, "decision": payload.decision},
        dedupe_key=f"listing:{listing.id}:moderated:{payload.decision}",
    )
    db.commit()
    db.refresh(listing)
    return ModerationOut(listing_id=listing.id, status=listing.status, moderation_note=listing.moderation_note,
                         moderated_by=user.id, previous_status=previous)


@router.post("/{listing_id}/refresh", response_model=RefreshOut, summary="Extend a listing's expiry")
def refresh_listing(listing_id: str, hours: int = Query(default=DEFAULT_EXPIRY_HOURS, ge=1, le=MAX_EXPIRY_HOURS),
                    user: User = Depends(get_current_user), db: Session = Depends(get_db),
                    meta=Depends(client_meta)):
    listing = get_listing_or_404(db, listing_id)
    _require_manage(listing, user, db)
    base = _aware(listing.expires_at) or utcnow()
    if base < utcnow():
        base = utcnow()
    listing.expires_at = base + timedelta(hours=hours)
    if listing.status == LISTING_EXPIRED:
        listing.status = LISTING_ACTIVE
    audit.record(db, action="listing.refreshed", entity_type="produce_listing", entity_id=listing.id,
                 actor=user, after={"expires_at": listing.expires_at.isoformat(), "hours": hours}, **_meta(meta))
    db.commit()
    return RefreshOut(listing_id=listing.id, status=listing.status, expires_at=listing.expires_at,
                      extended_hours=hours)


# --------------------------------------------------------------------------- #
# images
# --------------------------------------------------------------------------- #
@router.post("/{listing_id}/images", response_model=ListingImageOut, status_code=201,
             summary="Upload a listing image")
def upload_image(listing_id: str, file: UploadFile = File(...), user: User = Depends(get_current_user),
                 db: Session = Depends(get_db), meta=Depends(client_meta)):
    listing = get_listing_or_404(db, listing_id)
    _require_manage(listing, user, db)
    saved = storage.save_image(file, subdir="listings")
    image = ProduceImage(listing_id=listing.id, url=saved["url"], content_type=saved["content_type"],
                         size_bytes=saved["size_bytes"], uploaded_by=user.id)
    db.add(image)
    db.flush()
    photos = list(listing.photos or [])
    photos.append({"id": image.id, "url": image.url, "content_type": image.content_type,
                   "size_bytes": image.size_bytes})
    listing.photos = photos
    if not listing.primary_photo_url:
        listing.primary_photo_url = image.url
    audit.record(db, action="listing.image_added", entity_type="produce_listing", entity_id=listing.id,
                 actor=user, after={"image_id": image.id, "url": image.url}, **_meta(meta))
    db.commit()
    db.refresh(image)
    return ListingImageOut.model_validate(image)


@router.delete("/{listing_id}/images/{image_id}", summary="Delete a listing image")
def delete_image(listing_id: str, image_id: str, user: User = Depends(get_current_user),
                 db: Session = Depends(get_db), meta=Depends(client_meta)):
    listing = get_listing_or_404(db, listing_id)
    _require_manage(listing, user, db)
    image = db.get(ProduceImage, image_id)
    if image is None or image.listing_id != listing.id:
        raise NotFoundError("Image not found for this listing", code="image_not_found")
    url = image.url
    photos = [p for p in (listing.photos or []) if p.get("id") != image.id]
    listing.photos = photos
    if listing.primary_photo_url == url:
        listing.primary_photo_url = photos[0]["url"] if photos else None
    db.delete(image)
    audit.record(db, action="listing.image_deleted", entity_type="produce_listing", entity_id=listing.id,
                 actor=user, before={"url": url}, **_meta(meta))
    db.commit()
    storage.delete_upload(url)
    return {"deleted": True, "image_id": image_id}


# --------------------------------------------------------------------------- #
# matches preview + expiry helper
# --------------------------------------------------------------------------- #
@router.get("/{listing_id}/matches", response_model=Page[ListingMatchOut],
             summary="Rank, persist and explain matched demand for a listing")
def listing_matches(listing_id: str, limit: int = Query(default=10, ge=1, le=50),
                    min_score: float = Query(default=0.0, ge=0, le=100),
                    params: PageParams = Depends(),
                    user: User = Depends(get_current_user), db: Session = Depends(get_db),
                    meta=Depends(client_meta)):
    listing = get_listing_or_404(db, listing_id)
    if not _can_manage(listing, user, db):
        raise PermissionDenied("Only the owner or staff may preview matches", code="not_listing_owner")
    ranked = matching.rank_matches(db, listing=listing, limit=limit, min_score=min_score)
    results = []
    persisted = 0
    for item in ranked:
        scored = {key: item[key] for key in ("score", "feasible", "distance_km", "components", "weights",
                                             "detail", "blockers", "explanation")}
        match = matching.upsert_match(db, listing=listing, demand=item["demand"], scored=scored,
                                      created_by="listing.matches_endpoint")
        persisted += 1
        results.append(ListingMatchOut(
            match_id=match.id, listing_id=listing.id, demand_id=item["demand"].id, score=item["score"],
            feasible=item["feasible"], distance_km=item["distance_km"], components=item["components"],
            weights=item["weights"], detail=item["detail"], blockers=item["blockers"],
            explanation=item["explanation"], status=match.status,
        ))
    audit.record(db, action="listing.matches_ranked", entity_type="produce_listing", entity_id=listing.id,
                 actor=user, after={"ranked": len(results), "persisted": persisted,
                                    "min_score": min_score, "limit": limit}, **_meta(meta))
    db.commit()
    return Page[ListingMatchOut](
        items=results, meta=page_meta(len(results), params),
        filters={"listing_id": listing.id, "limit": limit, "min_score": min_score,
                 "persisted": persisted, "weights": dict(matching.WEIGHTS)},
    )


def expire_listings(db: Session, *, now: datetime | None = None) -> dict[str, Any]:
    """Move listings past ``expires_at`` to ``expired``. Call from a scheduled job."""
    now = _aware(now) or utcnow()
    rows = db.execute(
        select(ProduceListing).where(
            ProduceListing.expires_at.is_not(None),
            ProduceListing.expires_at < now,
            ProduceListing.status.in_([LISTING_ACTIVE, LISTING_PARTIALLY_RESERVED, LISTING_PENDING]),
        )
    ).scalars().all()
    for listing in rows:
        listing.status = LISTING_EXPIRED
    # Sell-through: fully reserved listings become 'reserved'
    reserved_rows = db.execute(
        select(ProduceListing).where(
            ProduceListing.status.in_(LISTING_SELLABLE),
            ProduceListing.quantity_reserved >= ProduceListing.quantity_kg,
        )
    ).scalars().all()
    for listing in reserved_rows:
        listing.status = LISTING_RESERVED
    db.flush()
    return {"expired": len(rows), "marked_reserved": len(reserved_rows), "checked_at": now.isoformat()}
