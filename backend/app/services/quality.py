"""Quality assessment from produce images.

Provider abstraction
--------------------
``HeuristicProvider`` (default)
    A deterministic, documented image-statistics estimator built with Pillow
    (dimensions, format, brightness, contrast, saturation, colour balance and
    edge energy). It is labelled ``provider="heuristic"``, ``is_estimate=true``
    and its confidence is capped at 0.60 because an image statistic is *not* a
    certified inspection.

``OpenAIVisionProvider``
    Used only when ``settings.vision_provider`` is ``openai`` **and** a model key
    is configured. If the call fails the assessment falls back to the heuristic
    provider, so an unconfigured provider always yields a labelled estimate.

The output always separates the visual estimate from a certified inspection so
a grade is never presented as an official quality certificate.
"""
from __future__ import annotations

import io
from pathlib import Path
from typing import Any, Protocol

import httpx
from PIL import Image, ImageFilter, ImageStat
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.constants import DEFAULT_SHELF_LIFE_DAYS, GRADE_LABELS, QUALITY_GRADES
from app.core.config import settings
from app.core.errors import NotFoundError, ValidationFailed
from app.models import Crop, ProduceListing, QualityAssessment, User
from app.services import audit

HEURISTIC_METHOD = "visual_estimate_heuristic"
VISION_METHOD = "vision_model"
NO_IMAGE_METHOD = "no_image_available"
HEURISTIC_PROVIDER = "heuristic"
OPENAI_PROVIDER = "openai"
HEURISTIC_MAX_CONFIDENCE = 0.60
LOW_CONFIDENCE_THRESHOLD = 0.55
MAX_ANALYSIS_DIMENSION = 512
MIN_USABLE_DIMENSION = 160

DISCLOSURE = (
    "Visual estimate, not a certified inspection: derived from image statistics "
    "(dimensions, format, brightness, contrast, saturation, colour balance and "
    "sharpness) plus the listing grade."
)
CERTIFICATION_NOTE = (
    "A certified inspection by a trained assessor is required before premium pricing "
    f"or a dispute decision. Request one when confidence is below {LOW_CONFIDENCE_THRESHOLD}."
)
SHELF_LIFE_BASIS = (
    "Shelf-life estimates scale the crop's configured shelf life by the visual quality "
    "score; they are estimates, not measurements."
)

GRADE_DESCRIPTIONS: dict[str, str] = {
    "A": "Premium: uniform colour, no visible blemish, firm appearance.",
    "B": "Good: minor colour variation or a few small blemishes.",
    "C": "Fair: visible blemishes or uneven ripening; suitable for local sale.",
    "D": "Processing only: significant damage or over-ripeness.",
}

INDICATORS: list[dict[str, str]] = [
    {"key": "width/height/format", "meaning": "Pixel dimensions and file format read with Pillow."},
    {"key": "brightness", "meaning": "Mean luminance. Very dark images hide blemishes and reduce confidence."},
    {"key": "contrast", "meaning": "Luminance spread. Low contrast can indicate shadow or a dull, flat surface."},
    {"key": "saturation", "meaning": "Colour intensity. Dull produce reads lower saturation."},
    {"key": "colour_balance", "meaning": "Share of red/green/blue energy; a ripeness proxy for tomato/pepper."},
    {"key": "sharpness", "meaning": "Edge energy. Blurry photos reduce the value of the estimate."},
]

METHODS: dict[str, str] = {
    HEURISTIC_METHOD: DISCLOSURE,
    VISION_METHOD: "Configured vision model; advisory until a certified inspection confirms it.",
}

GRADE_ORDER = list(QUALITY_GRADES)


# --------------------------------------------------------------------------- #
# image loading and statistics
# --------------------------------------------------------------------------- #
def _read_local_upload(url: str) -> bytes:
    relative = url.split("/uploads/", 1)[1] if "/uploads/" in url else url.lstrip("/")
    path = Path(settings.upload_dir) / relative
    if not path.is_file():
        raise NotFoundError("Uploaded image not found on disk", code="image_not_found",
                            details={"path": str(path)})
    return path.read_bytes()


def load_image_bytes(image_bytes: bytes | None = None, image_url: str | None = None) -> tuple[bytes, str]:
    if image_bytes:
        return image_bytes, image_url or "upload://inline"
    if not image_url:
        raise ValidationFailed("Provide an image file or image_url", code="image_required")
    if image_url.startswith("/uploads/"):
        return _read_local_upload(image_url), image_url
    if image_url.startswith("file://"):
        path = Path(image_url.replace("file://", "", 1))
        if not path.is_file():
            raise ValidationFailed("image_url file not found", code="image_not_found",
                                   details={"path": str(path)})
        return path.read_bytes(), image_url
    if not image_url.startswith(("http://", "https://")):
        raise ValidationFailed("image_url must be http(s), /uploads/... or file://", code="invalid_image_url")
    try:
        response = httpx.get(image_url, timeout=10.0, follow_redirects=True)
        response.raise_for_status()
    except Exception as exc:
        raise ValidationFailed(f"Could not download image_url: {exc}", code="image_download_failed") from exc
    if not response.content:
        raise ValidationFailed("Downloaded image is empty", code="image_empty")
    return response.content, image_url


def image_statistics(data: bytes) -> dict[str, Any]:
    """Deterministic, documented image statistics (Pillow only)."""
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception as exc:
        raise ValidationFailed(f"Unreadable image: {exc}", code="invalid_image") from exc

    original = image.size
    image_format = (image.format or "unknown").lower()
    working = image.convert("RGB")
    if max(working.size) > MAX_ANALYSIS_DIMENSION:
        working.thumbnail((MAX_ANALYSIS_DIMENSION, MAX_ANALYSIS_DIMENSION))

    luminance = working.convert("L")
    hsv = working.convert("HSV")
    lum_stat = ImageStat.Stat(luminance)
    hsv_stat = ImageStat.Stat(hsv)
    rgb_stat = ImageStat.Stat(working)
    edge_stat = ImageStat.Stat(luminance.filter(ImageFilter.FIND_EDGES))

    brightness = round(float(lum_stat.mean[0]) / 255.0, 4)
    contrast = round(float(lum_stat.stddev[0]) / 255.0, 4)
    saturation = round(float(hsv_stat.mean[1]) / 255.0, 4)
    sharpness = round(min(1.0, float(edge_stat.stddev[0]) / 64.0), 4)
    red, green, blue = [round(float(channel) / 255.0, 4) for channel in rgb_stat.mean]
    total = (red + green + blue) or 1.0
    colour_balance = {
        "red": round(red / total, 4),
        "green": round(green / total, 4),
        "blue": round(blue / total, 4),
    }
    return {
        "width": original[0],
        "height": original[1],
        "format": image_format,
        "size_bytes": len(data),
        "analysed_width": working.size[0],
        "analysed_height": working.size[1],
        "brightness": brightness,
        "contrast": contrast,
        "saturation": saturation,
        "sharpness": sharpness,
        "colour_balance": colour_balance,
        "red_dominance": round(colour_balance["red"] - max(colour_balance["green"], colour_balance["blue"]), 4),
    }


def _quality_score(stats: dict[str, Any]) -> float:
    """Weighted 0..1 visual score from the documented statistics."""
    brightness_penalty = 1.0 - min(abs(stats["brightness"] - 0.5) / 0.5, 1.0)
    score = (
        0.30 * brightness_penalty
        + 0.30 * min(stats["saturation"] / 0.55, 1.0)
        + 0.20 * min(stats["contrast"] / 0.18, 1.0)
        + 0.10 * min(stats["sharpness"] / 0.35, 1.0)
        + 0.10 * (1.0 if stats["width"] >= 600 and stats["height"] >= 600 else 0.5)
    )
    return round(max(0.0, min(1.0, score)), 4)


def _grade_from_score(score: float) -> str:
    if score >= 0.72:
        return "A"
    if score >= 0.55:
        return "B"
    if score >= 0.38:
        return "C"
    return "D"


def _worse_grade(first: str | None, second: str | None) -> str | None:
    """A visual estimate may confirm or lower the listed grade, never raise it."""
    ranks = {grade: index for index, grade in enumerate(GRADE_ORDER)}
    candidates = [grade for grade in (first, second) if grade in ranks]
    if not candidates:
        return None
    return max(candidates, key=lambda grade: ranks[grade])


def _visual_findings(stats: dict[str, Any], *, crop_name: str | None, listing_grade: str | None,
                     visual_grade: str) -> list[str]:
    findings: list[str] = []
    if stats["brightness"] < 0.25:
        findings.append("Image is dark (mean luminance below 25%): blemishes may be hidden.")
    elif stats["brightness"] > 0.9:
        findings.append("Image is very bright / possibly over-exposed: colour may be washed out.")
    if stats["contrast"] < 0.06:
        findings.append("Low contrast: possible shadow, blur or a flat, dull surface.")
    if stats["saturation"] < 0.16:
        findings.append("Low colour saturation: possible dullness or over-ripeness.")
    if stats["sharpness"] < 0.05:
        findings.append("Low edge detail: the photo may be blurry, limiting the estimate.")
    if min(stats["width"], stats["height"]) < MIN_USABLE_DIMENSION:
        findings.append(
            f"Low resolution ({stats['width']}x{stats['height']}): fewer than {MIN_USABLE_DIMENSION}px "
            "on the shorter side limits the estimate."
        )
    if (crop_name or "").lower() in {"tomato", "pepper"} and stats["colour_balance"]["red"] >= 0.4:
        findings.append("Strong red dominance, consistent with ripe tomato/pepper.")
    if listing_grade:
        findings.append(
            f"Listing grade {listing_grade} vs visual estimate {visual_grade}: the suggestion never "
            "raises the listed grade without a certified inspection."
        )
    if not findings:
        findings.append("Image statistics are within the expected range for a fresh produce photo.")
    return findings


def heuristic_assessment(data: bytes, *, crop_name: str | None = None,
                         listing_grade: str | None = None,
                         shelf_life_days: float | None = None) -> dict[str, Any]:
    stats = image_statistics(data)
    score = _quality_score(stats)
    confidence = round(min(HEURISTIC_MAX_CONFIDENCE,
                           0.22
                           + 0.18 * (1.0 - min(abs(stats["brightness"] - 0.5) / 0.5, 1.0))
                           + 0.12 * min(stats["contrast"] / 0.18, 1.0)
                           + 0.08 * min(stats["sharpness"] / 0.35, 1.0)), 4)
    if min(stats["width"], stats["height"]) < MIN_USABLE_DIMENSION:
        confidence = round(max(0.1, confidence - 0.12), 4)

    low_detail = stats["contrast"] < 0.06 or stats["sharpness"] < 0.05
    dull = stats["saturation"] < 0.16
    damaged = bool(low_detail or (dull and score < 0.4))
    damage_notes = None
    if low_detail:
        damage_notes = (
            "Low contrast/sharpness: possible shadowing, blur or surface blemishes. "
            "Flag for a manual look; the image alone cannot confirm damage."
        )
    elif dull:
        damage_notes = "Low colour saturation: possible dullness or over-ripeness; confirm by inspection."

    visual_grade = _grade_from_score(score)
    suggestion = _worse_grade(visual_grade, listing_grade) or visual_grade
    if listing_grade and suggestion != listing_grade:
        confidence = round(max(0.1, confidence - 0.05), 4)
    agreement = (
        "agrees_with_listing_grade" if suggestion == listing_grade and listing_grade
        else ("listing_grade_more_conservative" if listing_grade else "no_listing_grade")
    )

    days = float(shelf_life_days) if shelf_life_days else float(
        DEFAULT_SHELF_LIFE_DAYS.get((crop_name or "").strip().lower(), 7)
    )
    shelf_estimate = round(days * (0.6 + 0.4 * score), 2)
    findings = _visual_findings(stats, crop_name=crop_name, listing_grade=listing_grade,
                               visual_grade=visual_grade)
    recommend_inspection = confidence < LOW_CONFIDENCE_THRESHOLD or damaged
    return {
        "provider": HEURISTIC_PROVIDER,
        "is_estimate": True,
        "findings": findings,
        "visible_indicators": {
            **stats,
            "quality_score": score,
            "visual_grade": visual_grade,
            "listing_grade": listing_grade,
            "grade_agreement": agreement,
            "findings": findings,
            "provider": HEURISTIC_PROVIDER,
            "is_estimate": True,
            "recommend_inspection": recommend_inspection,
            "method": HEURISTIC_METHOD,
            "disclosure": DISCLOSURE,
            "score_weights": {
                "brightness": 0.30, "saturation": 0.30, "contrast": 0.20,
                "sharpness": 0.10, "resolution": 0.10,
            },
            "shelf_life_basis": f"crop shelf life {days:g} day(s) x (0.6 + 0.4 x visual score {score})",
        },
        "grade_suggestion": suggestion,
        "visual_grade": visual_grade,
        "grade_agreement": agreement,
        "confidence": confidence,
        "damage_detected": damaged,
        "damage_notes": damage_notes,
        "shelf_life_estimate_days": shelf_estimate,
        "method": HEURISTIC_METHOD,
        "recommend_inspection": recommend_inspection,
    }


# --------------------------------------------------------------------------- #
# provider abstraction
# --------------------------------------------------------------------------- #
class QualityProvider(Protocol):
    name: str
    is_estimate: bool

    def available(self) -> bool: ...

    def assess(self, *, image_url: str, image_bytes: bytes | None, stats: dict[str, Any],
               crop_name: str | None, listing_grade: str | None,
               shelf_life_days: float | None) -> dict[str, Any] | None: ...


class HeuristicProvider:
    name = HEURISTIC_PROVIDER
    is_estimate = True

    def available(self) -> bool:
        return True

    def assess(self, *, image_url: str, image_bytes: bytes | None, stats: dict[str, Any],
               crop_name: str | None, listing_grade: str | None,
               shelf_life_days: float | None) -> dict[str, Any] | None:
        if not image_bytes:  # pragma: no cover - the service always passes the bytes
            return None
        return heuristic_assessment(image_bytes, crop_name=crop_name, listing_grade=listing_grade,
                                    shelf_life_days=shelf_life_days)


class OpenAIVisionProvider:
    name = OPENAI_PROVIDER
    is_estimate = True

    def available(self) -> bool:
        return settings.vision_provider == "openai" and bool(settings.llm_api_key)

    def assess(self, *, image_url: str, image_bytes: bytes | None, stats: dict[str, Any],
               crop_name: str | None, listing_grade: str | None,
               shelf_life_days: float | None) -> dict[str, Any] | None:
        """Call the configured vision model; ``None`` means "fall back to heuristic"."""
        try:
            from pydantic import BaseModel, Field

            from app.ai.llm import get_llm

            class VisionFinding(BaseModel):
                grade_suggestion: str = Field(pattern="^[ABCD]$")
                confidence: float = Field(ge=0, le=1)
                damage_detected: bool
                damage_notes: str | None = None
                visible_indicators: list[str] = Field(default_factory=list)
                shelf_life_estimate_days: float = Field(ge=0, le=365)

            result = get_llm().structured(
                "Assess the visible quality of the produce in this image.",
                VisionFinding,
                {
                    "image_url": image_url,
                    "crop_name": crop_name,
                    "listing_grade": listing_grade,
                    "measured_statistics": stats,
                    "instruction": "Return JSON only; you cannot certify quality, so keep confidence <= 0.8.",
                },
            )
            data = result.data
            findings = list(data.get("visible_indicators") or []) or ["Vision model returned no indicator text."]
            confidence = round(min(float(data.get("confidence") or 0.5), 0.8), 4)
            return {
                "provider": OPENAI_PROVIDER,
                "is_estimate": True,
                "findings": findings,
                "visible_indicators": {
                    "provider": OPENAI_PROVIDER,
                    "model": result.model,
                    "listing_grade": listing_grade,
                    "findings": findings,
                    "measured_statistics": stats,
                    "disclosure": "Vision-model estimate, not a certified inspection.",
                    "recommend_inspection": confidence < LOW_CONFIDENCE_THRESHOLD,
                },
                "grade_suggestion": data.get("grade_suggestion"),
                "visual_grade": data.get("grade_suggestion"),
                "grade_agreement": "vision_model_suggestion",
                "confidence": confidence,
                "damage_detected": bool(data.get("damage_detected")),
                "damage_notes": data.get("damage_notes"),
                "shelf_life_estimate_days": float(data.get("shelf_life_estimate_days") or 0),
                "method": VISION_METHOD,
                "recommend_inspection": confidence < LOW_CONFIDENCE_THRESHOLD,
                "provider_meta": {
                    "provider": result.provider,
                    "model": result.model,
                    "tokens_in": result.tokens_in,
                    "tokens_out": result.tokens_out,
                    "cost_usd": result.cost_usd,
                },
            }
        except Exception:
            return None


def configured_provider() -> QualityProvider:
    vision = OpenAIVisionProvider()
    return vision if vision.available() else HeuristicProvider()


# --------------------------------------------------------------------------- #
# persistence
# --------------------------------------------------------------------------- #
def _shelf_life_days(db: Session, listing: ProduceListing, crop_name: str | None) -> float:
    crop: Crop | None = db.get(Crop, listing.crop_id) if listing.crop_id else None
    if crop and crop.default_shelf_life_days:
        return float(crop.default_shelf_life_days)
    return float(DEFAULT_SHELF_LIFE_DAYS.get((crop_name or "").strip().lower(), 7))


def _listing_image_url(listing: ProduceListing) -> str | None:
    if listing.primary_photo_url:
        return listing.primary_photo_url
    for photo in listing.photos or []:
        if isinstance(photo, dict) and photo.get("url"):
            return photo["url"]
        if isinstance(photo, str):
            return photo
    return None


def assess_listing(
    db: Session,
    listing: ProduceListing,
    *,
    image_bytes: bytes | None = None,
    image_url: str | None = None,
    agent_execution_id: str | None = None,
    assessed_by: str = "agent",
    actor: User | None = None,
    ip_address: str | None = None,
    request_id: str | None = None,
) -> tuple[QualityAssessment, dict[str, Any]]:
    crop: Crop | None = db.get(Crop, listing.crop_id) if listing.crop_id else None
    crop_name = listing.crop_name or (crop.name if crop else None)
    url = image_url or _listing_image_url(listing)
    if not image_bytes and not url:
        raise ValidationFailed("Provide an image file or image_url", code="image_required")

    data, resolved_url = load_image_bytes(image_bytes=image_bytes, image_url=url)
    stats = image_statistics(data)
    shelf_days = _shelf_life_days(db, listing, crop_name)
    provider = configured_provider()

    payload = provider.assess(
        image_url=resolved_url, image_bytes=data, stats=stats, crop_name=crop_name,
        listing_grade=listing.quality_grade, shelf_life_days=shelf_days,
    )
    if payload is None:
        payload = heuristic_assessment(
            data, crop_name=crop_name, listing_grade=listing.quality_grade, shelf_life_days=shelf_days,
        )

    assessment = QualityAssessment(
        listing_id=listing.id,
        image_url=resolved_url,
        agent_execution_id=agent_execution_id,
        grade_suggestion=payload.get("grade_suggestion"),
        confidence=float(payload.get("confidence") or 0.0),
        visible_indicators=payload.get("visible_indicators") or {},
        damage_detected=bool(payload.get("damage_detected")),
        damage_notes=payload.get("damage_notes"),
        shelf_life_estimate_days=payload.get("shelf_life_estimate_days"),
        method=payload["method"],
        assessed_by=assessed_by,
        is_demo=bool(listing.is_demo),
    )
    db.add(assessment)
    db.flush()
    audit.record(db, action="quality.assessed", entity_type="quality_assessment",
                 entity_id=assessment.id, actor=actor, after=audit.snapshot(assessment),
                 ip_address=ip_address, request_id=request_id)
    return assessment, assessment_payload(db, assessment)


def assessment_payload(db: Session, assessment: QualityAssessment) -> dict[str, Any]:
    listing = db.get(ProduceListing, assessment.listing_id)
    indicators = assessment.visible_indicators or {}
    provider = indicators.get("provider") or HEURISTIC_PROVIDER
    findings = list(indicators.get("findings") or [])
    confidence = float(assessment.confidence or 0.0)
    recommend = bool(indicators.get("recommend_inspection", False)) or confidence < LOW_CONFIDENCE_THRESHOLD
    return {
        "id": assessment.id,
        "listing_id": assessment.listing_id,
        "listing_reference": listing.reference if listing else None,
        "crop_name": listing.crop_name if listing else None,
        "image_url": assessment.image_url,
        "agent_execution_id": assessment.agent_execution_id,
        "provider": provider,
        "is_estimate": bool(indicators.get("is_estimate", assessment.method != VISION_METHOD)),
        "grade_suggestion": assessment.grade_suggestion,
        "listing_grade": listing.quality_grade if listing else indicators.get("listing_grade"),
        "grade_agreement": indicators.get("grade_agreement"),
        "confidence": confidence,
        "visible_indicators": indicators,
        "findings": findings,
        "damage_detected": bool(assessment.damage_detected),
        "damage_notes": assessment.damage_notes,
        "shelf_life_estimate_days": assessment.shelf_life_estimate_days,
        "method": assessment.method,
        "assessed_by": assessment.assessed_by,
        "is_demo": bool(assessment.is_demo),
        "created_at": assessment.created_at.isoformat() if assessment.created_at else None,
        "is_certified_inspection": False,
        "disclosure": indicators.get("disclosure") or (
            DISCLOSURE if assessment.method == HEURISTIC_METHOD else None
        ),
        "recommend_inspection": recommend,
        "inspection_recommendation": (
            "Request a certified inspection before pricing or a dispute decision."
            if recommend else
            "A certified inspection is still required before premium pricing."
        ),
    }


def list_query(*, listing_id: str | None = None, method: str | None = None,
               agent_execution_id: str | None = None):
    stmt = select(QualityAssessment)
    if listing_id:
        stmt = stmt.where(QualityAssessment.listing_id == listing_id)
    if method:
        stmt = stmt.where(QualityAssessment.method == method)
    if agent_execution_id:
        stmt = stmt.where(QualityAssessment.agent_execution_id == agent_execution_id)
    return stmt.order_by(QualityAssessment.created_at.desc())


def get_assessment(db: Session, assessment_id: str) -> QualityAssessment:
    row = db.get(QualityAssessment, assessment_id)
    if row is None:
        raise NotFoundError("Quality assessment not found", code="assessment_not_found")
    return row


def get_listing(db: Session, listing_id: str) -> ProduceListing:
    listing = db.get(ProduceListing, listing_id)
    if listing is None:
        listing = db.execute(
            select(ProduceListing).where(ProduceListing.reference == listing_id)
        ).scalar_one_or_none()
    if listing is None:
        raise NotFoundError("Listing not found", code="listing_not_found")
    return listing


# --------------------------------------------------------------------------- #
# grading guide (from the crops table)
# --------------------------------------------------------------------------- #
def _grade_entry(entry: Any) -> tuple[str | None, str | None, str | None]:
    if isinstance(entry, str):
        code = entry.strip().upper()
        return code or None, GRADE_LABELS.get(code), GRADE_DESCRIPTIONS.get(code)
    if isinstance(entry, dict):
        code = str(entry.get("code") or entry.get("grade") or "").strip().upper()
        return (code or None,
                entry.get("label") or entry.get("name"),
                entry.get("description") or entry.get("meaning"))
    return None, None, None


def guide(db: Session) -> dict[str, Any]:
    """Grading guide built from ``crops.grade_scale`` rows in the database."""
    crops = db.execute(select(Crop).order_by(Crop.name)).scalars().all()
    grades: dict[str, dict[str, Any]] = {}
    for crop in crops:
        for entry in crop.grade_scale or []:
            code, label, description = _grade_entry(entry)
            if not code:
                continue
            row = grades.setdefault(code, {
                "label": label or GRADE_LABELS.get(code, code),
                "description": description or GRADE_DESCRIPTIONS.get(code, ""),
                "crops": [],
            })
            if crop.name not in row["crops"]:
                row["crops"].append(crop.name)
    source = f"crops.grade_scale ({len(crops)} crop profile(s))"
    if not grades:
        source = "platform fallback (no crop grade_scale rows)"
        for code in GRADE_ORDER:
            grades[code] = {
                "label": GRADE_LABELS.get(code, code),
                "description": GRADE_DESCRIPTIONS.get(code, ""),
                "crops": [],
            }
    order = [code for code in GRADE_ORDER if code in grades] + sorted(
        code for code in grades if code not in GRADE_ORDER
    )
    return {
        "grades": grades,
        "grade_order": order,
        "indicators": INDICATORS,
        "methods": METHODS,
        "certification_note": CERTIFICATION_NOTE,
        "shelf_life_basis": SHELF_LIFE_BASIS,
        "source": source,
    }
