"""
POST /auth/login  — guardian email + password -> guardian JWT
POST /auth/link   — a family tablet exchanges the guardian's one-time code -> device JWT

The guardian creates the code with POST /family/link-code (8 chars from a 31-symbol
alphabet, single-use, 15 min, only its sha256 stored), so guessing one is not practical.
"""
from datetime import datetime, timezone

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.dependencies import DB
from app.exceptions import ACIError
from app.models.device import Device
from app.models.teacher import Teacher
from app.security import (
    create_device_token,
    create_guardian_token,
    hash_link_code,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["Auth"])


def describe_client(user_agent: str) -> str | None:
    """A short, human description of the browser ("iPad, Safari") so a parent can tell their devices apart. Not stored as an identifier."""
    ua = user_agent or ""
    device = next((n for k, n in (("iPad", "iPad"), ("iPhone", "iPhone"), ("Android", "Android"), ("Macintosh", "Mac"), ("Windows", "Windows PC"), ("Linux", "Linux")) if k in ua), None)
    browser = next((n for k, n in (("Edg/", "Edge"), ("Firefox", "Firefox"), ("Chrome", "Chrome"), ("Safari", "Safari")) if k in ua), None)
    return ", ".join(x for x in (device, browser) if x) or None


class LoginRequest(BaseModel):
    email: str = Field(max_length=255)
    password: str = Field(max_length=200)


class LinkRequest(BaseModel):
    code: str = Field(min_length=4, max_length=16)
    label: str | None = Field(None, max_length=80)      # "Living room tablet"; the parent can rename it later


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, db: DB):
    teacher = (
        await db.execute(select(Teacher).where(func.lower(Teacher.email) == body.email.strip().lower()))
    ).scalars().first()
    ok = verify_password(body.password, teacher.password_hash if teacher else None)
    if not teacher or not ok or not teacher.is_active:
        raise ACIError("INVALID_CREDENTIALS", "Wrong email or password", 401)
    teacher.last_login_at = datetime.now(timezone.utc)
    await db.commit()
    return TokenResponse(access_token=create_guardian_token(teacher.id))


@router.post("/link", response_model=TokenResponse)
async def link_tablet(body: LinkRequest, db: DB, request: Request):
    """A tablet exchanges the guardian's one-time code for a family-tablet token."""
    guardian = (
        await db.execute(select(Teacher).where(Teacher.link_code_hash == hash_link_code(body.code)))
    ).scalars().first()
    expires = guardian.link_code_expires_at if guardian else None
    if expires is not None and expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if not guardian or expires is None or expires < datetime.now(timezone.utc) or not guardian.is_active:
        raise ACIError("INVALID_LINK_CODE", "That code is wrong or has expired", 401)
    guardian.link_code_hash = None  # single use
    guardian.link_code_expires_at = None
    device = Device(family_id=guardian.id, label=(body.label or "").strip() or "Tablet",
                    description=describe_client(request.headers.get("user-agent", "")), last_seen_at=datetime.now(timezone.utc))
    db.add(device)
    await db.commit()
    return TokenResponse(access_token=create_device_token(guardian.id, device.id))
