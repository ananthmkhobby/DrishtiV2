"""
Classmates on Neighbourhood Lane (presence only: see presence.py).

  WS /neighbourhood/ws     first message: {"type":"hello","token":<tablet token>,"child_id":<id>}
                           then:          {"type":"move","x":..,"z":..}  {"type":"visible","value":true|false}  {"type":"signal","code":"wave"}
                           server sends:  {"type":"welcome",...}  {"type":"players","players":[...]}  {"type":"signal",...}  {"type":"replaced"}  {"type":"denied","reason":...}
                           a signal is one of a short fixed list (presence.SIGNALS), goes only to the sender's buddies, and carries no text.

The token travels in the first message and not in the URL, because URLs end up in logs.
"""
import asyncio
import json
import logging
import uuid
from typing import Protocol

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from jose import JWTError, jwt

from app.config import Settings, get_settings
from app.models.child import Child
from app.models.teacher import Teacher
from app.services import buddy_service, presence

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Neighbourhood"])

MAX_MESSAGE_CHARS = 512
HELLO_TIMEOUT_SEC = 5
MAX_DROPPED = 60  # a connection that keeps flooding is closed


class Socket(Protocol):
    async def receive_text(self) -> str: ...
    async def send_json(self, data: dict) -> None: ...
    async def close(self, code: int = 1000) -> None: ...


async def eligible(settings: Settings, token: str, child_id: str, factory) -> tuple[Child | None, str]:
    """The child, or why not. A signed tablet token is not enough: the family and the child must exist, and the parent must have opted in."""
    try:
        payload = jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
        if payload.get("role") not in ("device", "guardian"):
            return None, "This sign-in can't be used here."
        parent_id, cid = uuid.UUID(payload["sub"]), uuid.UUID(child_id)
    except (JWTError, ValueError, KeyError, TypeError):
        return None, "Please sign in again."
    async with factory() as db:
        parent = await db.get(Teacher, parent_id)
        child = await db.get(Child, cid)
        if parent is None or not parent.is_active or child is None or child.parent_id != parent_id:
            return None, "Please sign in again."
        if child.consent_at is None:
            return None, "A grown-up needs to turn on the learning profile first."
        if not (child.multiplayer_ok and child.school_code):
            return None, "Classmates aren't switched on for this child."
        db.expunge(child)
        return child, ""


async def serve(ws: Socket, settings: Settings, factory, hub: presence.PresenceHub | None = None) -> None:
    """One classmate connection, from hello to goodbye. Written against a tiny socket interface so it is testable without a network."""
    hub = hub or presence.get_hub(settings.presence_max_room, settings.presence_tick_sec)
    player: presence.Player | None = None
    try:
        try:
            raw = await asyncio.wait_for(ws.receive_text(), HELLO_TIMEOUT_SEC)
            hello = json.loads(raw) if len(raw) <= MAX_MESSAGE_CHARS * 4 else None
        except (asyncio.TimeoutError, ValueError):
            hello = None
        if not isinstance(hello, dict) or hello.get("type") != "hello":
            await ws.send_json({"type": "denied", "reason": "Please sign in again."})
            return await ws.close(1008)
        child, reason = await eligible(settings, str(hello.get("token") or ""), str(hello.get("child_id") or ""), factory)
        if child is None:
            await ws.send_json({"type": "denied", "reason": reason})
            return await ws.close(1008)

        player = presence.Player(child_id=child.id, nick=presence.nickname(child.id, child.avatar), avatar=child.avatar, send=ws.send_json)
        async with factory() as db:
            player.buddies = await buddy_service.buddy_ids(db, child.id)
        await hub.join(child.school_code, player)
        await ws.send_json({"type": "welcome", "you": player.conn_id, "nickname": player.nick,
                            "note": "Classmates appear only while they choose to be visible. There is no chat.",
                            "signals": presence.signal_menu()})
        limiter, dropped = presence.RateLimiter(), 0
        while True:
            try:
                raw = await asyncio.wait_for(ws.receive_text(), settings.presence_idle_sec)
            except asyncio.TimeoutError:
                return await ws.close(1000)
            if len(raw) > MAX_MESSAGE_CHARS:
                return await ws.close(1009)
            if not limiter.allow():
                dropped += 1
                if dropped > MAX_DROPPED:
                    return await ws.close(1008)
                continue
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            kind = msg.get("type") if isinstance(msg, dict) else None
            if kind == "move":
                hub.move(player, msg.get("x"), msg.get("z"))
            elif kind == "visible":
                hub.set_visible(player, msg.get("value"))
            elif kind == "signal":
                await hub.signal(player, msg.get("code"))
            elif kind == "bye":
                return
            # anything else is ignored: there is no other thing a child can send
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("presence connection ended with an error")
    finally:
        if player is not None:
            await hub.leave(player)


@router.websocket("/neighbourhood/ws")
async def classmates(websocket: WebSocket):
    from app.database import _get_session_factory

    await websocket.accept()
    await serve(websocket, get_settings(), _get_session_factory())
