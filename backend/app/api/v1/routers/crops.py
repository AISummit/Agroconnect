"""Crop catalogue, units and unit-conversion endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.constants import GRADE_LABELS, QUALITY_GRADES
from app.core.db import get_db
from app.core.deps import client_meta, get_current_user, require_permissions
from app.core.errors import ConflictError, NotFoundError, ValidationFailed
from app.core.pagination import Page, PageParams, page_meta, paginate_query
from app.models import Crop, CropUnit, Unit, User
from app.schemas.crops import (
    ConversionIn,
    ConversionOut,
    CropCreate,
    CropFilterMetaOut,
    CropOut,
    CropUpdate,
    UnitIn,
    UnitOut,
)
from app.services import audit, units as unit_service
from app.services.geo import STATE_CENTROIDS

router = APIRouter()

SORT_OPTIONS = ["name", "category", "created_at"]


def _unit_codes(db: Session) -> set[str]:
    return set(db.execute(select(Unit.code)).scalars().all())


def _ensure_units(db: Session, *codes: str) -> None:
    """Reject unit codes the platform has no configured factor for."""
    known = _unit_codes(db)
    unknown = sorted({code for code in codes if code and code not in known})
    if unknown:
        raise ValidationFailed(
            f"Unknown unit code(s): {', '.join(unknown)}",
            code="unit_not_found",
            details={"units": unknown, "known_units": sorted(known)},
        )


@router.get("", response_model=Page[CropOut], summary="List crops (filterable)")
def list_crops(
    params: PageParams = Depends(),
    category: str | None = Query(default=None),
    q: str | None = Query(default=None, description="Name search"),
    season_month: int | None = Query(default=None, ge=1, le=12),
    is_active: bool | None = Query(default=True),
    db: Session = Depends(get_db),
):
    stmt = select(Crop)
    if category:
        stmt = stmt.where(func.lower(Crop.category) == category.lower())
    if q:
        stmt = stmt.where(Crop.name.ilike(f"%{q.strip()}%"))
    if is_active is not None:
        stmt = stmt.where(Crop.is_active.is_(is_active))
    stmt = stmt.order_by(Crop.name.asc())
    if season_month is None:
        rows, total = paginate_query(db, stmt, params)
        items = [CropOut.model_validate(row) for row in rows]
    else:
        # Season lives in a JSON column; filter the full matching set first so
        # the page envelope still describes the filtered population.
        matching = [
            row for row in db.execute(stmt).scalars().all()
            if season_month in (row.season_months or [])
        ]
        total = len(matching)
        window = matching[params.offset: params.offset + params.limit]
        items = [CropOut.model_validate(row) for row in window]
    return Page[CropOut](items=items, meta=page_meta(total, params),
                         filters={"category": category, "q": q, "season_month": season_month,
                                  "is_active": is_active,
                                  "season_month_basis": "in-season filter applied to crops.season_months"})


@router.get("/units", response_model=Page[UnitOut], summary="List configured units")
def list_units(params: PageParams = Depends(), db: Session = Depends(get_db)):
    stmt = select(Unit).order_by(Unit.code.asc())
    rows, total = paginate_query(db, stmt, params)
    return Page[UnitOut](items=[UnitOut.model_validate(row) for row in rows], meta=page_meta(total, params))


@router.post("/units", response_model=UnitOut, status_code=201, summary="Create a unit (admin)")
def create_unit(payload: UnitIn, user: User = Depends(require_permissions("admin:config")),
                db: Session = Depends(get_db), meta=Depends(client_meta)):
    crop = None
    if payload.crop_id:
        crop = db.get(Crop, payload.crop_id)
        if crop is None:
            raise NotFoundError("Crop not found", code="crop_not_found")
    unit = db.execute(select(Unit).where(Unit.code == payload.code)).scalar_one_or_none()
    created = unit is None
    if unit is not None and crop is None:
        raise ConflictError(f"Unit '{payload.code}' already exists", code="unit_exists")
    if unit is None:
        unit = Unit(code=payload.code, label=payload.label, category=payload.category,
                    kilograms=payload.kilograms, is_standard=payload.is_standard)
        db.add(unit)
        db.flush()
    if crop is not None:
        override = db.execute(
            select(CropUnit).where(CropUnit.crop_id == crop.id, CropUnit.unit_code == payload.code)
        ).scalar_one_or_none()
        if override is None:
            db.add(CropUnit(crop_id=crop.id, unit_code=payload.code, kg_per_unit=payload.kilograms,
                            source_note=payload.source_note or "created via POST /crops/units"))
        else:
            override.kg_per_unit = payload.kilograms
            override.source_note = payload.source_note or override.source_note
    audit.record(db, action="crop.unit_created" if created else "crop.unit_updated", entity_type="unit",
                 entity_id=unit.id, actor=user, after=audit.snapshot(unit), ip_address=meta.ip,
                 user_agent=meta.user_agent, request_id=meta.request_id)
    db.commit()
    db.refresh(unit)
    return UnitOut.model_validate(unit)


@router.post("/convert", response_model=ConversionOut, summary="Convert a quantity between units (factor + provenance)")
def convert(payload: ConversionIn, db: Session = Depends(get_db)):
    crop = db.get(Crop, payload.crop_id) if payload.crop_id else None
    if payload.crop_id and crop is None:
        raise NotFoundError("Crop not found", code="crop_not_found")
    _ensure_units(db, payload.from_unit, payload.to_unit)
    crop_name = crop.name if crop else None

    from_factor, from_note = unit_service.kg_per_unit(
        db, payload.from_unit, payload.crop_id, crop_name
    )
    to_factor, to_note = unit_service.kg_per_unit(db, payload.to_unit, payload.crop_id, crop_name)
    quantity_kg = unit_service.to_kg(payload.quantity, payload.from_unit, from_factor)
    converted = unit_service.from_kg(quantity_kg, to_factor)
    return ConversionOut(
        quantity=payload.quantity,
        from_unit=payload.from_unit,
        to_unit=payload.to_unit,
        quantity_kg=quantity_kg,
        converted_quantity=converted,
        kg_per_from_unit=round(float(from_factor), 6),
        kg_per_to_unit=round(float(to_factor), 6),
        factor=round(float(from_factor) / float(to_factor), 6) if to_factor else 1.0,
        provenance={"from_unit": from_note, "to_unit": to_note,
                    "resolver": "app.services.units.kg_per_unit (crop_units -> units -> platform default)"},
        crop_id=payload.crop_id,
        crop_name=crop_name,
    )


@router.get("/meta/filters", response_model=CropFilterMetaOut, summary="Filter metadata for crop/listing UIs")
def filter_metadata(db: Session = Depends(get_db)):
    crops = db.execute(select(Crop).where(Crop.is_active.is_(True)).order_by(Crop.name.asc())).scalars().all()
    categories = sorted({c.category for c in crops})
    unit_codes = db.execute(select(Unit.code).order_by(Unit.code.asc())).scalars().all()
    return CropFilterMetaOut(
        crops=[{"id": c.id, "name": c.name, "category": c.category, "default_unit": c.default_unit,
                "shelf_life_days": c.default_shelf_life_days, "grade_scale": c.grade_scale or []} for c in crops],
        categories=categories,
        grades=list(QUALITY_GRADES),
        grade_labels=GRADE_LABELS,
        units=list(unit_codes),
        states=sorted(STATE_CENTROIDS.keys()),
        sort_options=SORT_OPTIONS,
    )


@router.get("/{crop_id}", response_model=CropOut, summary="Crop detail")
def get_crop(crop_id: str, db: Session = Depends(get_db)):
    crop = db.get(Crop, crop_id)
    if crop is None:
        crop = db.execute(select(Crop).where(func.lower(Crop.name) == crop_id.lower())).scalar_one_or_none()
    if crop is None:
        raise NotFoundError("Crop not found", code="crop_not_found")
    return CropOut.model_validate(crop)


@router.post("", response_model=CropOut, status_code=201, summary="Create a crop (admin)")
def create_crop(payload: CropCreate, user: User = Depends(require_permissions("admin:config")),
                db: Session = Depends(get_db), meta=Depends(client_meta)):
    if db.execute(select(Crop).where(func.lower(Crop.name) == payload.name.lower())).scalar_one_or_none():
        raise ConflictError(f"Crop '{payload.name}' already exists", code="crop_exists")
    _ensure_units(db, payload.default_unit)
    crop = Crop(
        name=payload.name.strip().lower(),
        category=payload.category.strip().lower(),
        default_unit=payload.default_unit,
        default_shelf_life_days=payload.default_shelf_life_days,
        perishability_hours=payload.perishability_hours or payload.default_shelf_life_days * 24,
        grade_scale=payload.grade_scale,
        season_months=payload.season_months,
        description=payload.description,
        is_active=payload.is_active,
    )
    db.add(crop)
    db.flush()
    audit.record(db, action="crop.created", entity_type="crop", entity_id=crop.id, actor=user,
                 after=audit.snapshot(crop), ip_address=meta.ip, user_agent=meta.user_agent,
                 request_id=meta.request_id)
    db.commit()
    db.refresh(crop)
    return CropOut.model_validate(crop)


@router.patch("/{crop_id}", response_model=CropOut, summary="Update a crop (admin)")
def update_crop(crop_id: str, payload: CropUpdate, user: User = Depends(require_permissions("admin:config")),
                db: Session = Depends(get_db), meta=Depends(client_meta)):
    crop = db.get(Crop, crop_id)
    if crop is None:
        raise NotFoundError("Crop not found", code="crop_not_found")
    data = payload.model_dump(exclude_unset=True)
    if data.get("name"):
        clash = db.execute(
            select(Crop).where(func.lower(Crop.name) == data["name"].strip().lower(), Crop.id != crop.id)
        ).scalar_one_or_none()
        if clash is not None:
            raise ConflictError(f"Crop '{data['name']}' already exists", code="crop_exists")
        data["name"] = data["name"].strip().lower()
    if data.get("category"):
        data["category"] = data["category"].strip().lower()
    if data.get("default_unit"):
        _ensure_units(db, data["default_unit"])
    before = audit.snapshot(crop)
    for field, value in data.items():
        setattr(crop, field, value)
    audit.record(db, action="crop.updated", entity_type="crop", entity_id=crop.id, actor=user,
                 before=before, after=audit.snapshot(crop), ip_address=meta.ip,
                 user_agent=meta.user_agent, request_id=meta.request_id)
    db.commit()
    db.refresh(crop)
    return CropOut.model_validate(crop)
