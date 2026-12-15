import uuid
from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import Depends, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from jose import JWTError, jwt
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings, Settings
from app.database import get_db
from app.exceptions import ACIError
from datetime import datetime, timedelta, timezone

from app.models.device import Device
from app.models.practice_attempt import PracticeAttempt
from app.models.practice_station import PracticeStation
from app.models.session import Session
from app.models.teacher import Teacher

security = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Principal:
    """
    Who is calling. A *guardian* is the family account (parent or guardian) and owns
    homework (sessions); a *device* is a linked family tablet (lists children, starts
    homework); a *station* is one child on one homework, scoped to that station.
    teacher_id is the guardian account id (the table is still called teachers).
    `dev` is set only under SKIP_AUTH (development/test) and bypasses ownership.
    """

    kind: Literal["guardian", "station", "device"]
    teacher_id: uuid.UUID | None = None
    station_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    dev: bool = False


_SEEN_EVERY = timedelta(minutes=10)


async def _check_device(db: AsyncSession, parent: Teacher, payload: dict) -> None:
    """A tablet token works only while the tablet is still registered and not removed, and was not issued before a "sign out all tablets"."""
    gone = ACIError("DEVICE_REMOVED", "This tablet was removed. Ask a parent for a new link code.", 401)
    after = parent.devices_valid_after
    if after is not None:
        after = after if after.tzinfo else after.replace(tzinfo=timezone.utc)
        if int(payload.get("iat", 0)) < int(after.timestamp()):
            raise gone
    did = payload.get("did")
    if not did:
        return                      # linked before devices were registered: valid until it expires or the parent signs out every tablet
    dev = await db.get(Device, uuid.UUID(did))
    if dev is None or dev.family_id != parent.id or dev.revoked_at is not None:
        raise gone
    now = datetime.now(timezone.utc)
    seen = dev.last_seen_at
    if seen is not None and seen.tzinfo is None:
        seen = seen.replace(tzinfo=timezone.utc)
    if seen is None or now - seen > _SEEN_EVERY:
        dev.last_seen_at = now
        await db.commit()


async def get_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Principal:
    if settings.skip_auth:
        return Principal(kind="guardian", teacher_id=settings.dev_teacher_id, dev=True)

    if credentials is None:
        raise ACIError("UNAUTHORIZED", "Missing authorization token", 401)

    try:
        payload = jwt.decode(
            credentials.credentials,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
        )
        sub = uuid.UUID(payload["sub"])
        role = payload.get("role")
        if role in ("guardian", "device"):
            # A signed token is not enough: the account must still exist and be active, otherwise a
            # deleted family keeps working for the life of the token (and lists look mysteriously empty).
            parent = await db.get(Teacher, sub)
            if parent is None or not parent.is_active:
                raise ACIError("INVALID_TOKEN", "This sign-in is no longer valid. Please sign in again.", 401)
            # A family that registered by QR is locked until its first WhatsApp message (see routers/onboarding.py).
            if role == "device" and parent.phone and not parent.whatsapp_verified_at \
                    and not request.url.path.endswith("/auth/device-status"):
                raise ACIError("WHATSAPP_REQUIRED", "Send Hi on WhatsApp to finish setting up", 403)
            if role == "device":
                await _check_device(db, parent, payload)
            return Principal(kind=role, teacher_id=sub)
        if role == "station":
            return Principal(kind="station", station_id=sub, session_id=uuid.UUID(payload["sid"]))
        raise ValueError("Unknown role")
    except (JWTError, ValueError, KeyError):
        raise ACIError("INVALID_TOKEN", "Invalid or expired token", 401)


AnyPrincipal = Annotated[Principal, Depends(get_principal)]


def family_id(p: Principal) -> uuid.UUID:
    """The guardian account a guardian or linked-tablet caller belongs to."""
    if p.kind not in ("guardian", "device") or p.teacher_id is None:
        raise ACIError("FORBIDDEN", "This action needs a family account", 403)
    return p.teacher_id



async def get_current_guardian_id(p: AnyPrincipal) -> uuid.UUID:
    if p.kind != "guardian" or p.teacher_id is None:
        raise ACIError("FORBIDDEN", "This action needs a guardian account", 403)
    return p.teacher_id


# Convenience type aliases for route signatures
CurrentGuardian = Annotated[uuid.UUID, Depends(get_current_guardian_id)]
DB = Annotated[AsyncSession, Depends(get_db)]


# ─── Ownership guards ─────────────────────────────────────────────────────────
# Every resource hangs off a Session, and a Session belongs to one guardian.
# Missing and not-yours both answer 404 so ids can't be probed.


def _not_found(code: str, msg: str) -> ACIError:
    return ACIError(code, msg, 404)


async def _check_session(db: AsyncSession, session_id: uuid.UUID, p: Principal) -> Session:
    session = await db.get(Session, session_id)
    if not session or session.deleted_at is not None:
        raise _not_found("SESSION_NOT_FOUND", "Homework not found")
    if p.dev:
        return session
    if p.kind == "guardian":
        if session.teacher_id != p.teacher_id:
            raise _not_found("SESSION_NOT_FOUND", "Homework not found")
    elif p.session_id != session_id:
        raise _not_found("SESSION_NOT_FOUND", "Homework not found")
    return session


def guard_station():
    async def dep(station_id: uuid.UUID, db: DB, p: AnyPrincipal) -> Principal:
        st = await db.get(PracticeStation, station_id)
        if not st:
            raise _not_found("STATION_NOT_FOUND", "Practice station not found")
        await _check_session(db, st.session_id, p)
        if p.kind == "station" and not p.dev and p.station_id != station_id:
            raise _not_found("STATION_NOT_FOUND", "Practice station not found")
        return p

    return Depends(dep)


def guard_attempt():
    async def dep(attempt_id: uuid.UUID, db: DB, p: AnyPrincipal) -> Principal:
        a = await db.get(PracticeAttempt, attempt_id)
        if not a:
            raise _not_found("ATTEMPT_NOT_FOUND", "Practice attempt not found")
        await _check_session(db, a.session_id, p)
        if p.kind == "station" and not p.dev and p.station_id != a.station_id:
            raise _not_found("ATTEMPT_NOT_FOUND", "Practice attempt not found")
        return p

    return Depends(dep)


# Pre-built aliases so route signatures stay one short line.
StationAny = Annotated[Principal, guard_station()]
AttemptAny = Annotated[Principal, guard_attempt()]
