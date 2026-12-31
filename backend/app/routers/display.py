"""
Connect: show the phone-on-a-stand's question and hints on a bigger screen (a TV or laptop browser).

Two kinds of caller, kept apart on purpose:
  * the PHONE (a station credential): claims a pairing code, publishes what to show, pings, disconnects.
  * the RECEIVER (a browser with a secret it was given at pairing): asks for a code, then long-polls for events. It can read one station's
    screen and nothing else, and it can never write.

The receiver is long-polling, not a WebSocket: ordinary requests are what pass through the frontend proxy and the HTTPS tunnel, and each
request is held for at most WAIT_MAX seconds (under the proxy's own 30 second limit). Events are numbered per station; the receiver draws
from the `state` that comes back with every answer, so a missed event never leaves it wrong.
"""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Header, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from app import display_events as ev
from app.dependencies import DB, StationAny
from app.exceptions import ACIError
from app.models.display import DisplayEvent, DisplayReceiver, DisplayState
from app.config import get_settings
from app.ratelimit import client_ip, enforce

router = APIRouter(tags=["display"])

CODE_TTL = timedelta(minutes=5)
EVENT_KEEP = timedelta(minutes=10)
PHONE_STALE_S = 30        # no word from the phone for this long and the receiver clears the child's content
RECEIVER_LIVE_S = 20      # a receiver that has polled this recently counts as connected
WAIT_MAX = 25
POLL_STEP = 0.4


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d: datetime | None) -> datetime | None:
    return d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)


def _h(value: str) -> str:
    return hashlib.sha256(value.strip().encode()).hexdigest()


NAMES = ["Mango", "Lotus", "Jasmine", "Peacock", "Banyan", "Sparrow", "Coconut", "Tulsi", "Marigold", "Monsoon"]


def _net(request: Request) -> str:
    """A one-way fingerprint of the caller's network address. Phones and screens in one home reach us from the same public address."""
    s = get_settings()
    return hashlib.sha256(f"{s.jwt_secret_key}|net|{_net_key(client_ip(request))}".encode()).hexdigest()


def _net_key(ip: str) -> str:
    """One home is one address on IPv4, but every device at home gets its own IPv6 address inside one /64 block: compare the block."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if isinstance(a, ipaddress.IPv6Address):
        if a.ipv4_mapped:
            return str(a.ipv4_mapped)
        return str(ipaddress.ip_network(f"{a}/64", strict=False))
    return str(a)


def _nearby_on() -> bool:
    """Only believe "same address means same home" when we can trust the address: behind our own proxies the address is the proxy's,
    which would make every family look like neighbours."""
    s = get_settings()
    return bool(s.display_nearby) and (s.trusted_proxy_hops > 0 or s.environment in ("development", "test"))


def _age(d: datetime | None) -> int | None:
    d = _aware(d)
    return None if d is None else max(0, int((_now() - d).total_seconds()))


# ─── The receiver (a TV or laptop browser) ─────────────────────────────────────

class PairingOut(BaseModel):
    receiver_id: str
    label: str
    secret: str
    code: str
    expires_in: int


@router.post("/display/pairing", response_model=PairingOut)
async def create_pairing(request: Request, response: Response, db: DB):
    """A receiver asks for a code to show on its screen. The secret is returned once and only this browser holds it."""
    response.headers["Cache-Control"] = "no-store"
    await enforce(f"display-pairing:{client_ip(request)}", 20, 600, "Too many screens asking for a code. Wait a few minutes.")
    for _ in range(8):
        code = f"{secrets.randbelow(1_000_000):06d}"
        taken = (await db.execute(select(DisplayReceiver.id).where(
            DisplayReceiver.code_hash == _h(code), DisplayReceiver.claimed_at.is_(None), DisplayReceiver.code_expires_at > _now()))).first()
        if not taken:
            break
    else:
        raise ACIError("BUSY", "Couldn't make a code just now. Try again.", 503)
    secret = secrets.token_urlsafe(32)
    label = secrets.choice(NAMES)
    row = DisplayReceiver(secret_hash=_h(secret), code_hash=_h(code), code_expires_at=_now() + CODE_TTL, label=label, net_hash=_net(request))
    db.add(row)
    await db.commit()
    return PairingOut(receiver_id=str(row.id), label=label, secret=secret, code=code, expires_in=int(CODE_TTL.total_seconds()))


async def _receiver(db, authorization: str | None) -> DisplayReceiver:
    token = (authorization or "").removeprefix("Bearer ").strip()
    row = (await db.execute(select(DisplayReceiver).where(DisplayReceiver.secret_hash == _h(token)))).scalar_one_or_none() if token else None
    if row is None or row.revoked_at is not None:
        raise ACIError("RECEIVER_REVOKED", "This screen is no longer connected.", 401)
    return row


async def _snapshot(db, station_id: uuid.UUID) -> DisplayState | None:
    return (await db.execute(select(DisplayState).where(DisplayState.station_id == station_id)
                             .execution_options(populate_existing=True))).scalar_one_or_none()


@router.get("/display/events")
async def receiver_events(response: Response, db: DB, after: int = Query(0, ge=0), wait: int = Query(0, ge=0, le=WAIT_MAX),
                          authorization: str | None = Header(None)):
    """
    Long-poll. Before a phone claims the code: status "waiting" (or "expired"). After: status "active" with the newest picture of the
    screen as soon as there is anything after `after`, or an unchanged answer after `wait` seconds. 401 means this screen was revoked:
    it must clear itself and ask for a new code.
    """
    response.headers["Cache-Control"] = "no-store"
    rec = await _receiver(db, authorization)
    rec.last_seen_at = _now()
    await db.commit()
    if rec.station_id is None:
        if _aware(rec.code_expires_at) <= _now():
            return {"status": "expired"}
        return {"status": "waiting", "expires_in": int((_aware(rec.code_expires_at) - _now()).total_seconds())}
    station_id = rec.station_id
    deadline = _now() + timedelta(seconds=wait)
    while True:
        st = await _snapshot(db, station_id)
        seq = st.seq if st else 0
        seen = _aware(st.phone_seen_at) if st else None
        if seen is not None:   # come back the moment the phone turns stale, so the screen clears on time instead of after a full hold
            stale_at = seen + timedelta(seconds=PHONE_STALE_S + 1)
            if stale_at > _now():
                deadline = min(deadline, stale_at)
        if seq > after or _now() >= deadline:
            break
        await db.rollback()          # never hold a read lock while waiting: the phone's writes must get through
        await asyncio.sleep(POLL_STEP)
        rec = await _receiver(db, authorization)   # revoked while waiting: answer 401 now
    events = (await db.execute(select(DisplayEvent).where(DisplayEvent.station_id == station_id, DisplayEvent.seq > after)
                               .order_by(DisplayEvent.seq).limit(50))).scalars().all() if seq > after else []
    phone_age = _age(st.phone_seen_at) if st else None
    return {
        "status": "active", "seq": seq, "state": (st.state if st else ev.initial_state()),
        "events": [{"seq": e.seq, "type": e.type, "payload": e.payload, "ts": _aware(e.created_at).isoformat()} for e in events],
        "phone_age_s": phone_age, "stale": phone_age is None or phone_age > PHONE_STALE_S, "schema": ev.SCHEMA_VERSION,
    }


# ─── The phone (a station credential) ────────────────────────────────────────

class ClaimIn(BaseModel):
    code: str | None = Field(default=None, min_length=6, max_length=6, pattern=r"^\d{6}$")
    receiver_id: uuid.UUID | None = None     # a screen picked from the "near you" list instead of typing its code


class NearbyScreen(BaseModel):
    id: str
    label: str
    expires_in: int


@router.get("/practice-stations/{station_id}/display/nearby")
async def nearby(station_id: uuid.UUID, request: Request, db: DB, p: StationAny) -> dict:
    """Screens waiting for a phone on the same network as this one, newest first. Only a name is shown: the phone still picks one by hand."""
    if not _nearby_on():
        return {"screens": [], "elsewhere": False}
    await enforce(f"display-nearby:{station_id}", 120, 300, "Looking too often. Wait a moment.")
    rows = (await db.execute(select(DisplayReceiver).where(
        DisplayReceiver.net_hash == _net(request), DisplayReceiver.claimed_at.is_(None), DisplayReceiver.revoked_at.is_(None),
        DisplayReceiver.code_expires_at > _now()).order_by(DisplayReceiver.created_at.desc()).limit(4))).scalars().all()
    # When nothing is near, say whether a screen is waiting somewhere else (a phone on mobile data, a TV on Wi-Fi): the parent can then fix it.
    elsewhere = bool(not rows and (await db.execute(select(DisplayReceiver.id).where(
        DisplayReceiver.claimed_at.is_(None), DisplayReceiver.revoked_at.is_(None), DisplayReceiver.code_expires_at > _now()).limit(1))).first())
    return {"elsewhere": elsewhere,
            "screens": [NearbyScreen(id=str(r.id), label=r.label or "Screen",
                                     expires_in=max(0, int((_aware(r.code_expires_at) - _now()).total_seconds()))).model_dump() for r in rows]}


async def _ensure_state(db, station_id: uuid.UUID) -> DisplayState:
    st = await _snapshot(db, station_id)
    if st is None:
        st = DisplayState(station_id=station_id, seq=0, state=ev.initial_state(), phone_seen_at=_now())
        db.add(st)
        await db.flush()
    return st


async def _revoke(db, station_id: uuid.UUID) -> None:
    await db.execute(update(DisplayReceiver).where(DisplayReceiver.station_id == station_id, DisplayReceiver.revoked_at.is_(None))
                     .values(revoked_at=_now()))


@router.post("/practice-stations/{station_id}/display/claim")
async def claim(station_id: uuid.UUID, body: ClaimIn, request: Request, db: DB, p: StationAny):
    """The phone enters the code shown on the screen. A code works once and for five minutes; a new claim replaces any earlier screen."""
    await enforce(f"display-claim:{station_id}", 8, 300, "Too many wrong codes. Wait a few minutes, then try the newest code.")
    if (body.code is None) == (body.receiver_id is None):
        raise ACIError("BAD_CODE", "Type the code shown on the screen, or pick the screen near you.", 400)
    live = (DisplayReceiver.claimed_at.is_(None), DisplayReceiver.revoked_at.is_(None), DisplayReceiver.code_expires_at > _now())
    if body.code is not None:
        rec = (await db.execute(select(DisplayReceiver).where(DisplayReceiver.code_hash == _h(body.code), *live))).scalar_one_or_none()
    else:
        # Picking from the list is allowed only for a screen on this phone's own network.
        rec = (await db.execute(select(DisplayReceiver).where(
            DisplayReceiver.id == body.receiver_id, DisplayReceiver.net_hash == _net(request), *live))).scalar_one_or_none() if _nearby_on() else None
    if rec is None:
        raise ACIError("BAD_CODE", "That didn't work. Look at the screen for the newest code.", 400)
    await _revoke(db, station_id)
    rec.station_id, rec.claimed_at, rec.code_hash, rec.last_seen_at = station_id, _now(), "", _now()
    st = await _ensure_state(db, station_id)
    st.phone_seen_at = _now()
    await db.commit()
    return {"connected": True}


class PublishIn(BaseModel):
    type: str = Field(min_length=1, max_length=30)
    payload: dict = Field(default_factory=dict)


async def _publish(db, station_id: uuid.UUID, type_: str, payload: dict) -> int:
    payload = ev.validate(type_, payload)
    for _ in range(3):
        st = await _ensure_state(db, station_id)
        new_state = ev.apply(st.state, type_, payload)
        st.seq, st.state, st.phone_seen_at, st.updated_at = st.seq + 1, new_state, _now(), _now()
        db.add(DisplayEvent(station_id=station_id, seq=st.seq, type=type_, payload=payload))
        try:
            await db.execute(delete(DisplayEvent).where(DisplayEvent.station_id == station_id, DisplayEvent.created_at < _now() - EVENT_KEEP))
            await db.commit()
            return st.seq
        except IntegrityError:
            await db.rollback()          # two publishes raced for the same number: take the next one
    raise ACIError("BUSY", "The display is busy. Try again.", 409)


@router.post("/practice-stations/{station_id}/display/events")
async def publish(station_id: uuid.UUID, body: PublishIn, db: DB, p: StationAny):
    """The phone says what the screen should show now. Checked against a fixed shape; hints and answers are refused in an assessment."""
    return {"seq": await _publish(db, station_id, body.type, body.payload)}


@router.post("/practice-stations/{station_id}/display/ping")
async def ping(station_id: uuid.UUID, db: DB, p: StationAny):
    """The phone is still here. Without this for 30 seconds the receiver clears the child's content."""
    st = await _ensure_state(db, station_id)
    st.phone_seen_at = _now()
    await db.commit()
    return {"ok": True}


@router.get("/practice-stations/{station_id}/display")
async def status(station_id: uuid.UUID, db: DB, p: StationAny):
    """Is a screen connected? (For the phone to show.)"""
    rec = (await db.execute(select(DisplayReceiver).where(
        DisplayReceiver.station_id == station_id, DisplayReceiver.revoked_at.is_(None)).order_by(DisplayReceiver.claimed_at.desc()))).scalars().first()
    age = _age(rec.last_seen_at) if rec else None
    return {"claimed": rec is not None, "connected": age is not None and age <= RECEIVER_LIVE_S, "receiver_age_s": age}


@router.post("/practice-stations/{station_id}/display/disconnect")
async def disconnect(station_id: uuid.UUID, db: DB, p: StationAny):
    """End of session, logout or a switch of child: the screen is told, cleared and cut off."""
    if (await _snapshot(db, station_id)) is not None:
        await _publish(db, station_id, "SESSION_END", {})
    await _revoke(db, station_id)
    await db.commit()
    return {"connected": False}
