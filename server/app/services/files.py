import hashlib
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import FileAttachment, new_id, utcnow


def _safe_filename(name: str) -> str:
    base = os.path.basename(name or "attachment.bin")
    cleaned = re.sub(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+", "_", base).strip("._")
    return cleaned[:120] or "attachment.bin"


def _ensure_aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def save_upload(
    db: Session,
    *,
    uploader_agent_id: str,
    filename: str,
    content_type: str,
    content: bytes,
    ttl_seconds: int | None = None,
) -> FileAttachment:
    if len(content) > settings.upload_max_bytes:
        raise ValueError(f"File exceeds max size of {settings.upload_max_bytes} bytes")
    if len(content) == 0:
        raise ValueError("Uploaded file is empty")

    file_id = new_id("fil")
    safe_name = _safe_filename(filename)
    upload_root = Path(settings.upload_dir)
    upload_root.mkdir(parents=True, exist_ok=True)
    dest = upload_root / f"{file_id}_{safe_name}"
    dest.write_bytes(content)

    now = utcnow()
    ttl = ttl_seconds if ttl_seconds is not None else settings.upload_ttl_seconds
    rec = FileAttachment(
        file_id=file_id,
        uploader_agent_id=uploader_agent_id,
        filename=safe_name,
        content_type=content_type or "application/octet-stream",
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        storage_path=str(dest),
        expires_at=now + timedelta(seconds=ttl) if ttl > 0 else None,
        created_at=now,
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return rec


def cleanup_expired_files(db: Session, now: datetime | None = None) -> int:
    current = _ensure_aware(now or utcnow())
    assert current is not None
    recs = db.scalars(select(FileAttachment).where(FileAttachment.expires_at.is_not(None))).all()
    removed = 0
    for rec in recs:
        exp = _ensure_aware(rec.expires_at)
        if exp is not None and exp <= current:
            path = Path(rec.storage_path)
            if path.exists():
                path.unlink(missing_ok=True)
            db.delete(rec)
            removed += 1
    if removed:
        db.commit()
    return removed
