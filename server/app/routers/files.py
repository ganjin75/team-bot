from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.auth import get_current_agent
from app.config import settings
from app.database import get_db
from app.models import Agent, FileAttachment
from app.schemas import FileUploadResponse
from app.services import files as file_service

router = APIRouter(prefix="/files", tags=["files"])


@router.post("", response_model=FileUploadResponse, status_code=status.HTTP_201_CREATED)
@router.post("/upload", response_model=FileUploadResponse, status_code=status.HTTP_201_CREATED)
async def upload_file(
    file: UploadFile = File(...),
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> FileUploadResponse:
    content = await file.read()
    try:
        rec = file_service.save_upload(
            db,
            uploader_agent_id=agent.agent_id,
            filename=file.filename or "attachment.bin",
            content_type=file.content_type or "application/octet-stream",
            content=content,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    download_url = f"{settings.public_base_url.rstrip('/')}{settings.api_prefix}/files/{rec.file_id}"
    return FileUploadResponse(
        file_id=rec.file_id,
        uploader_agent_id=rec.uploader_agent_id,
        filename=rec.filename,
        content_type=rec.content_type,
        size_bytes=rec.size_bytes,
        sha256=rec.sha256,
        download_url=download_url,
        expires_at=rec.expires_at,
        created_at=rec.created_at,
    )


@router.get("/{file_id}")
def download_file(
    file_id: str,
    _: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> FileResponse:
    file_service.cleanup_expired_files(db)
    rec = db.get(FileAttachment, file_id)
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found or expired")
    path = Path(rec.storage_path)
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File payload missing")
    return FileResponse(path=str(path), filename=rec.filename, media_type=rec.content_type)
