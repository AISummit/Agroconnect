"""Quality API: image assessment (upload or URL), listing history and guide."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.constants import STAFF_ROLES
from app.core.config import settings
from app.core.db import get_db
from app.core.deps import client_meta, get_optional_user, require_permissions
from app.core.errors import ValidationFailed
from app.core.pagination import Page, PageParams, page_meta, paginate_query
from app.models import QualityAssessment, User
from app.schemas.quality import QualityAssessmentOut, QualityGuideOut
from app.services import quality as quality_service
from app.services import storage

router = APIRouter()


@router.get("/guide", response_model=QualityGuideOut,
            summary="Quality grading guide (grades come from crops.grade_scale)")
def guide(
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
):
    # Public reference content: the landing page shows the grading guide before login.
    return QualityGuideOut(**quality_service.guide(db))


@router.post(
    "/assess",
    response_model=QualityAssessmentOut,
    status_code=201,
    summary="Assess produce quality from an uploaded image or image URL",
    openapi_extra={
        "requestBody": {
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["listing_id"],
                        "properties": {
                            "listing_id": {"type": "string"},
                            "image_url": {"type": "string"},
                            "image": {"type": "string", "format": "binary"},
                        },
                    }
                },
                "application/json": {
                    "schema": {
                        "type": "object",
                        "required": ["listing_id"],
                        "properties": {
                            "listing_id": {"type": "string"},
                            "image_url": {"type": "string"},
                        },
                    }
                },
            }
        }
    },
)
async def assess(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("listing:read")),
    meta=Depends(client_meta),
):
    content_type = (request.headers.get("content-type") or "").lower()
    listing_id: str | None = None
    image_url: str | None = None
    image_bytes: bytes | None = None
    stored_url: str | None = None

    if content_type.startswith("application/json"):
        body = await request.json()
        if isinstance(body, dict):
            listing_id = body.get("listing_id")
            image_url = body.get("image_url")
    else:
        form = await request.form()
        listing_id = form.get("listing_id")  # type: ignore[assignment]
        image_url = form.get("image_url")  # type: ignore[assignment]
        upload = form.get("image")
        if upload is not None and hasattr(upload, "read"):
            data = await upload.read()  # type: ignore[union-attr]
            if not data:
                raise ValidationFailed("Uploaded image is empty", code="image_empty")
            if len(data) > settings.max_upload_bytes:
                raise ValidationFailed(
                    f"Image exceeds {settings.max_upload_bytes // (1024 * 1024)}MB limit",
                    code="image_too_large",
                )
            image_bytes = data
            try:
                upload.file.seek(0)  # type: ignore[union-attr]
                saved = storage.save_image(upload, subdir="quality")  # type: ignore[arg-type]
                stored_url = saved.get("url")
            except Exception:  # storage is best effort; the bytes are still analysed
                stored_url = None

    if not listing_id:
        raise ValidationFailed("listing_id is required", code="listing_id_required")

    listing = quality_service.get_listing(db, listing_id)
    assessed_by = "staff" if user.role in STAFF_ROLES else "user"
    assessment, payload = quality_service.assess_listing(
        db,
        listing,
        image_bytes=image_bytes,
        image_url=stored_url or image_url,
        assessed_by=assessed_by,
        actor=user,
        ip_address=meta.ip,
        request_id=meta.request_id,
    )
    db.commit()
    return QualityAssessmentOut(**payload)


@router.get("/assessments", response_model=Page[QualityAssessmentOut],
            summary="List quality assessments")
def list_assessments(
    listing_id: str | None = Query(default=None),
    method: str | None = Query(default=None),
    agent_execution_id: str | None = Query(default=None),
    params: PageParams = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("listing:read")),
):
    stmt = quality_service.list_query(listing_id=listing_id, method=method,
                                      agent_execution_id=agent_execution_id)
    rows, total = paginate_query(db, stmt, params)
    items = [QualityAssessmentOut(**quality_service.assessment_payload(db, row)) for row in rows]
    return Page[QualityAssessmentOut](
        items=items, meta=page_meta(total, params),
        filters={"listing_id": listing_id, "method": method},
    )


@router.get("/assessments/{assessment_id}", response_model=QualityAssessmentOut,
            summary="Quality assessment detail")
def get_assessment(
    assessment_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permissions("listing:read")),
):
    assessment: QualityAssessment = quality_service.get_assessment(db, assessment_id)
    return QualityAssessmentOut(**quality_service.assessment_payload(db, assessment))
