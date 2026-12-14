import hashlib
import logging
import os
import uuid
from pathlib import Path

from fastapi import UploadFile

from app.core.config import settings
from app.core.errors import ValidationFailed

log = logging.getLogger("agroconnect.storage")

ALLOWED = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}


def save_image(upload: UploadFile, *, subdir: str = "listings") -> dict:
    content_type = (upload.content_type or "").lower()
    if content_type not in ALLOWED:
        raise ValidationFailed(f"Unsupported image type '{content_type}'. Allowed: jpeg, png, webp")
    data = upload.file.read()
    if not data:
        raise ValidationFailed("Uploaded file is empty")
    if len(data) > settings.max_upload_bytes:
        raise ValidationFailed(f"Image exceeds {settings.max_upload_bytes // (1024 * 1024)}MB limit")
    digest = hashlib.sha256(data).hexdigest()[:16]
    name = f"{uuid.uuid4().hex[:12]}-{digest}{ALLOWED[content_type]}"
    if settings.storage_backend == "s3" and settings.s3_bucket:
        try:
            import boto3

            client_kwargs = {"region_name": settings.s3_region} if settings.s3_region else {}
            if settings.s3_endpoint_url:
                client_kwargs["endpoint_url"] = settings.s3_endpoint_url
            if settings.s3_access_key_id:
                client_kwargs["aws_access_key_id"] = settings.s3_access_key_id
                client_kwargs["aws_secret_access_key"] = settings.s3_secret_access_key
            client = boto3.client("s3", **client_kwargs)
            key = f"{subdir}/{name}"
            client.put_object(Bucket=settings.s3_bucket, Key=key, Body=data, ContentType=content_type)
            base = settings.s3_public_base_url or f"https://{settings.s3_bucket}.s3.amazonaws.com"
            return {"url": f"{base}/{key}", "size_bytes": len(data), "content_type": content_type, "storage": "s3"}
        except Exception as exc:  # fall back to local storage, never lose the upload
            log.warning("S3 upload failed, falling back to local storage: %s", exc)
    target_dir = Path(settings.upload_dir) / subdir
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / name
    path.write_bytes(data)
    return {
        "url": f"/uploads/{subdir}/{name}",
        "size_bytes": len(data),
        "content_type": content_type,
        "storage": "local",
        "path": str(path),
    }


def delete_upload(url: str) -> None:
    if not url.startswith("/uploads/"):
        return
    relative = url.replace("/uploads/", "", 1)
    path = Path(settings.upload_dir) / relative
    try:
        if path.is_file():
            os.remove(path)
    except OSError:  # pragma: no cover
        log.warning("could not delete upload %s", path)
