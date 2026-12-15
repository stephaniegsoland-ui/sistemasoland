import uuid
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, UploadFile, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.core.auth import current_active_user
from app.core.db import get_async_session
from app.core.storage import media_dir, read_upload, safe_filename_suffix
from app.models.peaje import Peaje
from app.models.user import User

STATIC_PEAJES_DIR = media_dir("peajes")

router = APIRouter()


@router.get("/", status_code=status.HTTP_200_OK)
async def list_peajes(
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    result = await session.execute(
        select(Peaje).order_by(Peaje.created_at.desc())
    )
    return result.scalars().all()


@router.post("/", status_code=status.HTTP_201_CREATED)
async def create_peaje(
    driver: str = Form(...),
    vehicle: str = Form(""),
    plate: str = Form(""),
    route: str = Form(""),
    amount: str = Form(...),
    date: str = Form(""),
    type: str = Form(""),
    notes: Optional[str] = Form(None),
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    # basic validation
    try:
        _ = float(amount)
    except Exception:
        raise HTTPException(status_code=400, detail="Monto inválido")

    # save file
    suffix = safe_filename_suffix(file.filename, ".jpg")
    filename = f"{uuid.uuid4().hex}{suffix}"
    dest = STATIC_PEAJES_DIR / filename
    contents = await read_upload(
        file,
        allowed_extensions={".png", ".jpg", ".jpeg", ".webp"},
        allowed_content_types={"image/png", "image/jpeg", "image/webp"},
    )
    dest.write_bytes(contents)

    # build response
    created = Peaje(
        driver=driver,
        vehicle=vehicle,
        plate=plate,
        route=route,
        amount=float(amount),
        date=date,
        type=type,
        notes=notes,
        file_path=f"/static/peajes/{filename}",
        status="pendiente",
        created_by=getattr(user, "id", None),
    )
    session.add(created)
    await session.commit()
    await session.refresh(created)
    return created
