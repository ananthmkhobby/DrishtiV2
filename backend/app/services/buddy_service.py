"""
Buddies: two children on Neighbourhood Lane whose parents BOTH said yes.

  * One parent makes a short code for their child (valid 24 hours, one use). The other parent types it and picks their own child.
    A child never makes, sees or types a code: pairing is something grown-ups do, outside the app, with each other.
  * Both children must be at the same school, have a parent's consent and classmates switched on. If any of that is switched off later
    the pair stays on file but stops working on the street (see `buddy_ids`).
  * Either parent can end a pair at any time. It takes effect on the street within a moment.
  * What a buddy shows on the street: a "Buddy" badge on the avatar. Never a name. The parents see the other child's avatar and
    made-up nickname too, never their real name.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import ratelimit
from app.exceptions import ACIError
from app.models.buddy import Buddy, BuddyInvite
from app.models.child import Child
from app.security import hash_link_code, new_link_code
from app.services import presence

INVITE_TTL = timedelta(hours=24)
MAX_BUDDIES = 3
CODE_LEN = 6


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _pair(a: uuid.UUID, b: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    return (a, b) if a.int < b.int else (b, a)


def ready(child: Child) -> bool:
    """Can this child be on the street with classmates at all?"""
    return bool(child.consent_at and child.multiplayer_ok and child.school_code)


def _require_ready(child: Child) -> None:
    if child.consent_at is None:
        raise ACIError("CONSENT_REQUIRED", f"Turn on {child.name}'s learning profile first.", 403)
    if not (child.multiplayer_ok and child.school_code):
        raise ACIError("CLASSMATES_OFF", f"Switch on classmates for {child.name} first (it needs a school code).", 422)


def _new_code() -> str:
    return new_link_code()[:CODE_LEN]


async def active_pairs(db: AsyncSession, child_id: uuid.UUID) -> list[Buddy]:
    rows = await db.execute(select(Buddy).where(
        Buddy.status == "active", or_(Buddy.child_a_id == child_id, Buddy.child_b_id == child_id)).order_by(Buddy.created_at))
    return list(rows.scalars().all())


def _other(b: Buddy, child_id: uuid.UUID) -> uuid.UUID:
    return b.child_b_id if b.child_a_id == child_id else b.child_a_id


async def buddy_ids(db: AsyncSession, child_id: uuid.UUID) -> set[uuid.UUID]:
    """The children who are this child's buddies on the street right now: an active pair, and the other child is still ready."""
    pairs = await active_pairs(db, child_id)
    out: set[uuid.UUID] = set()
    for b in pairs:
        other = await db.get(Child, _other(b, child_id))
        mine = await db.get(Child, child_id)
        if other and mine and ready(other) and ready(mine) and other.school_code == mine.school_code:
            out.add(other.id)
    return out


async def create_invite(db: AsyncSession, child: Child) -> dict:
    """A code for this child's parent to hand to the other parent. A new code replaces any earlier unused one."""
    _require_ready(child)
    await ratelimit.enforce(f"buddy-invite:{child.parent_id}", 10, 3600, "That's a lot of codes. Try again in a little while.")
    if len(await active_pairs(db, child.id)) >= MAX_BUDDIES:
        raise ACIError("TOO_MANY_BUDDIES", f"{child.name} already has {MAX_BUDDIES} buddies. End one to add another.", 409)
    old = await db.execute(select(BuddyInvite).where(BuddyInvite.child_id == child.id, BuddyInvite.used_at.is_(None)))
    for inv in old.scalars():
        await db.delete(inv)
    for _ in range(5):
        code = _new_code()
        inv = BuddyInvite(child_id=child.id, code_hash=hash_link_code(code), school_code=child.school_code, expires_at=_now() + INVITE_TTL)
        db.add(inv)
        try:
            await db.commit()
            return {"code": code, "expires_at": _aware(inv.expires_at).isoformat()}
        except IntegrityError:  # the same code twice in a million: try another
            await db.rollback()
    raise ACIError("TRY_AGAIN", "Couldn't make a code. Try again.", 503)


async def accept(db: AsyncSession, parent_id: uuid.UUID, child: Child, code: str) -> dict:
    """The other parent types the code and picks their own child. Every way this can go wrong looks the same from outside."""
    await ratelimit.enforce(f"buddy-accept:{parent_id}", 10, 600, "Too many tries. Wait ten minutes, then ask for a fresh code.")
    _require_ready(child)
    bad = ACIError("BAD_CODE", "That code didn't work. Check it, or ask for a new one.", 404)
    code = (code or "").strip().upper()
    if len(code) != CODE_LEN:
        raise bad
    inv = (await db.execute(select(BuddyInvite).where(BuddyInvite.code_hash == hash_link_code(code)))).scalar_one_or_none()
    if inv is None or inv.used_at is not None or _aware(inv.expires_at) <= _now():
        raise bad
    other = await db.get(Child, inv.child_id)
    if other is None or other.id == child.id or not ready(other) or other.school_code != child.school_code:
        raise bad
    a, b = _pair(child.id, other.id)
    existing = (await db.execute(select(Buddy).where(Buddy.child_a_id == a, Buddy.child_b_id == b))).scalar_one_or_none()
    if existing is not None and existing.status == "active":
        raise ACIError("ALREADY_BUDDIES", f"{child.name} and that child are already buddies.", 409)
    for c in (child, other):
        if len(await active_pairs(db, c.id)) >= MAX_BUDDIES:
            raise ACIError("TOO_MANY_BUDDIES", f"{c.name} already has {MAX_BUDDIES} buddies. End one to add another.", 409)
    inv.used_at = _now()
    if existing is not None:  # an ended pair is made again
        existing.status, existing.ended_at = "active", None
        pair = existing
    else:
        pair = Buddy(child_a_id=a, child_b_id=b)
        db.add(pair)
    await db.commit()
    await refresh_street(db, child.id, other.id)
    return await _view(db, pair, child.id)


async def _view(db: AsyncSession, b: Buddy, mine: uuid.UUID) -> dict:
    other = await db.get(Child, _other(b, mine))
    return {"id": str(b.id), "avatar": other.avatar, "nickname": presence.nickname(other.id, other.avatar),
            "created_at": _aware(b.created_at).isoformat() if b.created_at else None}


async def list_for_parent(db: AsyncSession, child: Child) -> dict:
    pairs = await active_pairs(db, child.id)
    inv = (await db.execute(select(BuddyInvite).where(BuddyInvite.child_id == child.id, BuddyInvite.used_at.is_(None)))).scalar_one_or_none()
    return {
        "buddies": [await _view(db, b, child.id) for b in pairs],
        "pending_invite_until": _aware(inv.expires_at).isoformat() if inv and _aware(inv.expires_at) > _now() else None,
        "max": MAX_BUDDIES,
    }


async def list_for_kid(db: AsyncSession, child: Child) -> list[dict]:
    """What the child sees: their buddies' avatar and made-up nickname, and whether they are on the street (visible) right now."""
    hub = presence.peek_hub()
    out = []
    for oid in sorted(await buddy_ids(db, child.id), key=lambda i: i.int):
        other = await db.get(Child, oid)
        pair = next(b for b in await active_pairs(db, child.id) if oid in (b.child_a_id, b.child_b_id))
        out.append({"id": str(pair.id), "avatar": other.avatar, "nickname": presence.nickname(other.id, other.avatar),
                    "here": bool(hub and hub.is_visible(other.id))})
    return out


async def end(db: AsyncSession, parent_id: uuid.UUID, buddy_id: uuid.UUID) -> None:
    """Either parent can end a pair. A pair that isn't theirs is 'not found', so ids cannot be probed."""
    b = await db.get(Buddy, buddy_id)
    if b is None or b.status != "active":
        raise ACIError("BUDDY_NOT_FOUND", "Buddy not found.", 404)
    a, c = await db.get(Child, b.child_a_id), await db.get(Child, b.child_b_id)
    if parent_id not in {x.parent_id for x in (a, c) if x}:
        raise ACIError("BUDDY_NOT_FOUND", "Buddy not found.", 404)
    b.status, b.ended_at = "ended", _now()
    await db.commit()
    await refresh_street(db, b.child_a_id, b.child_b_id)


async def refresh_street(db: AsyncSession, *child_ids: uuid.UUID) -> None:
    """Tell the street about a pair that was made or ended, for whichever of these children are on it now."""
    hub = presence.peek_hub()
    if hub is None:
        return
    for cid in child_ids:
        hub.set_buddies(cid, await buddy_ids(db, cid))
