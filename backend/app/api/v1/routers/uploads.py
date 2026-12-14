"""Generic image upload endpoint (validation is delegated to the storage service)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Query, UploadFile
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import client_meta, get_current_user
from app.models import User
from app.services import audit, storage

router = APIRouter()


@router.post("/image", summary="Upload an image (jpeg/png/webp, size validated)")
def upload_image(file: UploadFile = File(...), subdir: str = Query(default="general", max_length=40),
                 user: User = Depends(get_current_user), db: Session = Depends(get_db),
                 meta=Depends(client_meta)):
    saved = storage.save_image(file, subdir=subdir)
    audit.record(db, action="upload.image", entity_type="upload", entity_id=None, actor=user,
                 after={"url": saved["url"], "size_bytes": saved["size_bytes"],
                        "content_type": saved["content_type"]},
                 ip_address=meta.ip, user_agent=meta.user_agent, request_id=meta.request_id)
    db.commit()
    return {
        "url": saved["url"],
        "content_type": saved["content_type"],
        "size_bytes": saved["size_bytes"],
        "storage": saved["storage"],
        "max_bytes": storage.settings.max_upload_bytes,
        "allowed_types": sorted(storage.ALLOWED.keys()),
    }
