"""
Namma Bengaluru: a small neighbourhood on the idle screen where a child can meet friends their parents have approved.

Safety rules, all enforced here and not in the app:
  - Off by default. A parent turns it on for each child.
  - A friendship needs a parent on each side: one family makes a one-use code, the other types it, and the first family
    approves. Either parent can end it at any time.
  - Children never type to each other. They pick from a fixed list of phrases (PHRASES); anything else is refused.
  - Others see only a made-up nickname ("Sunny Mango"), an avatar and a position. Never a real name, grade, school, phone, place or family name.
  - A child can ask to be friends with someone nearby in the street, but it only happens when BOTH parents say yes: first the asking
    child's parent, then the other child's parent. Until then the two cannot say anything to each other.
  - Friends can send each other a little challenge (three questions made by the server). No free typing.
  - A child can stay invisible: they look around the street and see their friends, but friends do not see them.
  - Everything a child does there is written to a log the parent can read.
"""
import hashlib
import random
import time
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from app.friends_cast import CAST
from app.dependencies import DB, AnyPrincipal, CurrentGuardian, family_id
from app.exceptions import ACIError
from app.models.child import Child
from app import town_challenges as ch
from app.models.town import FriendCode, Friendship, TownLog
from app.routers.family import _child_for
from app.security import hash_link_code, new_link_code

router = APIRouter(tags=["Neighbourhood"])

# The only things one child can say to another. Ids travel over the wire; the words live here.
PHRASES = {
    "hello": "Namaste! 👋", "play": "Want to play?", "nice": "Nice to see you!", "chai": "Let's get some filter coffee ☕",
    "dosa": "I love dosa! 🥞", "lalbagh": "Let's go to Lalbagh 🌳", "metro": "Let's ride the Namma Metro 🚇",
    "wow": "Wow, look at that!", "bye": "Bye bye! See you soon 👋", "thanks": "Thank you! 😊",
}
MAX_FRIENDS = 20
CODE_TTL = timedelta(hours=24)
PRESENT_FOR = 15.0   # seconds without a tick before a child counts as gone
SAY_VISIBLE = 8.0
SAY_EVERY = 2.0

_PRESENT: dict[uuid.UUID, dict] = {}                 # child id -> {x, y, t, name, avatar}
_SAYS: list[tuple[float, uuid.UUID, str, str]] = []  # (time, from child, first name, phrase id)
_LAST_SAY: dict[uuid.UUID, float] = {}
_LAST_TICK: dict[uuid.UUID, float] = {}
_MET: set[tuple[uuid.UUID, uuid.UUID]] = set()       # pairs already logged during this visit
_JOINS: dict[uuid.UUID, list[float]] = {}            # family -> recent join attempts
_ASKS: dict[uuid.UUID, list[float]] = {}             # child -> recent "be friends?" asks
_CHALLENGES: dict[str, dict] = {}                    # id -> a challenge between two friends (in memory, a few minutes)
CHALLENGE_TTL = 600.0
NEARBY = 90.0        # how far along the street a child can see strangers who chose to be seen
MAX_ASKS = 5         # "be friends?" asks per child per hour


def _first(name: str) -> str:
    return (name or "").split()[0][:20] if name else "Friend"


_ADJ = ["Sunny", "Happy", "Brave", "Jolly", "Zippy", "Cheery", "Clever", "Gentle", "Lucky", "Merry", "Bright", "Speedy"]
_NOUN = ["Mango", "Jasmine", "Peacock", "Dosa", "Lotus", "Kaapi", "Parrot", "Marigold", "Tiger", "Coconut", "Banyan", "Kite"]


def nick_for(child_id: uuid.UUID) -> str:
    """A made-up name that stays the same for a child but says nothing about them: what friends see in the street."""
    h = hashlib.sha256(b"drishti-nick:" + child_id.bytes).digest()
    return f"{_ADJ[h[0] % len(_ADJ)]} {_NOUN[h[1] % len(_NOUN)]}"


def public_id(child_id: uuid.UUID) -> str:
    """An opaque id for the street (not the child's real id)."""
    return hashlib.sha256(b"drishti-pid:" + child_id.bytes).hexdigest()[:12]


async def _friend_ids(db, child_id: uuid.UUID) -> list[uuid.UUID]:
    rows = (await db.execute(select(Friendship).where(
        Friendship.status == "active", or_(Friendship.inviter_id == child_id, Friendship.joiner_id == child_id)))).scalars().all()
    return [f.joiner_id if f.inviter_id == child_id else f.inviter_id for f in rows]


async def _log(db, child_id, kind: str, other=None, detail: str | None = None) -> None:
    db.add(TownLog(child_id=child_id, other_child_id=other, kind=kind, detail=detail))


# ─── The child, on the tablet ─────────────────────────────────────────────────

class Tick(BaseModel):
    x: float = Field(ge=-60, le=420)   # along the street, in the 3D world's own units
    z: float = Field(ge=-100, le=100)
    visible: bool = True               # false = a ghost: sees friends, is not seen


@router.post("/town/{child_id}/tick")
async def tick(child_id: uuid.UUID, body: Tick, db: DB, p: AnyPrincipal):
    """Send my position, get back the friends who are here too and what they just said. Called every second or two."""
    c = await _child_for(db, child_id, p)
    if not c.town_enabled:
        raise ACIError("TOWN_OFF", "The neighbourhood is switched off for you. Ask a grown-up.", 403)
    now = time.monotonic()
    entering = now - _LAST_TICK.get(child_id, -1e9) > PRESENT_FOR   # ghosts are not in _PRESENT, so track ticks separately
    _LAST_TICK[child_id] = now
    if body.visible:
        _PRESENT[child_id] = {"x": body.x, "z": body.z, "t": now, "nick": nick_for(child_id), "avatar": c.avatar}
    else:
        _PRESENT.pop(child_id, None)   # a ghost is not on the street as far as anyone else is concerned
    if entering:
        _MET.difference_update({pair for pair in _MET if child_id in pair})
        await _log(db, child_id, "entered")
    friends = []
    for fid in await _friend_ids(db, child_id):
        here = _PRESENT.get(fid)
        if not here or now - here["t"] > PRESENT_FOR:
            continue
        other = await db.get(Child, fid)
        if other is None or not other.town_enabled:  # their parent switched it off: they vanish at once
            continue
        friends.append({"id": public_id(fid), "nick": here["nick"], "avatar": here["avatar"], "x": here["x"], "z": here["z"]})
        if body.visible and (child_id, fid) not in _MET:
            _MET.add((child_id, fid))
            await _log(db, child_id, "met", fid, _first(other.name))
    fids = await _friend_ids(db, child_id)
    near = []
    for oid, here in list(_PRESENT.items()):
        if oid == child_id or oid in fids or now - here["t"] > PRESENT_FOR or abs(here["x"] - body.x) > NEARBY:
            continue
        other = await db.get(Child, oid)
        if other is None or not other.town_enabled or other.parent_id == c.parent_id:
            continue
        rel = await _pair(db, child_id, oid)
        if rel is not None and rel.status == "active":
            continue
        near.append({"id": public_id(oid), "nick": here["nick"], "avatar": here["avatar"], "x": here["x"], "z": here["z"],
                     "asked": rel is not None})
        if len(near) >= 8:
            break
    _expire_challenges(now)
    incoming = [{"id": k, "from": public_id(v["from"]), "nick": nick_for(v["from"]), "kind": v["kind"], "label": ch.KINDS[v["kind"]],
                 "level": v["level"], "questions": [x["q"] for x in v["qs"]]}
                for k, v in _CHALLENGES.items() if v["to"] == child_id and v["status"] == "open"]
    results = [{"id": k, "nick": nick_for(v["to"]), "label": ch.KINDS[v["kind"]], "score": v["score"], "of": ch.QUESTIONS}
               for k, v in _CHALLENGES.items() if v["from"] == child_id and v["status"] == "done" and not v.get("seen")]
    for k in [k for k, v in _CHALLENGES.items() if v["from"] == child_id and v["status"] == "done" and not v.get("seen")]:
        _CHALLENGES[k]["seen"] = True
    ids = {public_id(fid) for fid in fids}
    says = [{"id": public_id(src), "nick": nick_for(src), "phrase": ph, "text": PHRASES[ph]} for t, src, nm, ph in _SAYS
            if public_id(src) in ids and now - t < SAY_VISIBLE and src != child_id]
    await db.commit()
    return {"friends": friends, "nearby": near, "says": says, "challenges": incoming, "results": results,
            "phrases": [{"id": k, "text": v} for k, v in PHRASES.items()],
            "kinds": [{"id": k, "label": v} for k, v in ch.KINDS.items()], "levels": list(ch.LEVELS)}


async def _pair(db, a: uuid.UUID, b: uuid.UUID) -> Friendship | None:
    cond = or_((Friendship.inviter_id == a) & (Friendship.joiner_id == b), (Friendship.inviter_id == b) & (Friendship.joiner_id == a))
    return (await db.execute(select(Friendship).where(cond, Friendship.status != "ended"))).scalars().first()


def _expire_challenges(now: float) -> None:
    for k in [k for k, v in _CHALLENGES.items() if now - v["t"] > CHALLENGE_TTL]:
        del _CHALLENGES[k]


def _present_by_public_id(pid: str, now: float) -> uuid.UUID | None:
    for oid, here in _PRESENT.items():
        if public_id(oid) == pid and now - here["t"] <= PRESENT_FOR:
            return oid
    return None


class Befriend(BaseModel):
    id: str = Field(min_length=4, max_length=32)


@router.post("/town/{child_id}/befriend", status_code=201)
async def befriend(child_id: uuid.UUID, body: Befriend, db: DB, p: AnyPrincipal):
    """"Be friends?" to someone nearby. Nothing happens between the two children until BOTH parents say yes (asker's first)."""
    me = await _child_for(db, child_id, p)
    if not me.town_enabled:
        raise ACIError("TOWN_OFF", "The neighbourhood is switched off for you. Ask a grown-up.", 403)
    now = time.monotonic()
    tries = [t for t in _ASKS.get(child_id, []) if now - t < 3600]
    if len(tries) >= MAX_ASKS:
        raise ACIError("SLOW_DOWN", "You have asked a few times already. Try again later.", 429)
    other_id = _present_by_public_id(body.id, now)
    other = await db.get(Child, other_id) if other_id else None
    if other is None or not other.town_enabled or other.id == me.id:
        raise ACIError("NOT_HERE", "They have gone. Try again when you see them.", 404)
    if other.parent_id == me.parent_id:
        raise ACIError("SAME_FAMILY", "That is someone from your own family.", 400)
    if await _pair(db, me.id, other.id):
        raise ACIError("ALREADY_FRIENDS", "You have already asked, or you are friends.", 409)
    if len(await _friend_ids(db, me.id)) >= MAX_FRIENDS:
        raise ACIError("TOO_MANY_FRIENDS", f"You already have {MAX_FRIENDS} friends.", 400)
    _ASKS[child_id] = tries + [now]
    old = (await db.execute(select(Friendship).where(or_(
        (Friendship.inviter_id == other.id) & (Friendship.joiner_id == me.id),
        (Friendship.inviter_id == me.id) & (Friendship.joiner_id == other.id))))).scalars().first()
    if old:   # an ended friendship can be asked for again
        old.inviter_id, old.joiner_id, old.status, old.ended_by, old.approved_at = other.id, me.id, "asked", None, None
    else:
        db.add(Friendship(inviter_id=other.id, joiner_id=me.id, status="asked"))
    await _log(db, me.id, "befriend", other.id, "asked to be friends")
    await db.commit()
    return {"ok": True, "message": "Asked! Your grown-up has to say yes first, then theirs."}


class Challenge(BaseModel):
    to: str = Field(min_length=4, max_length=32)
    kind: str
    level: str = "easy"


@router.post("/town/{child_id}/challenge", status_code=201)
async def give_challenge(child_id: uuid.UUID, body: Challenge, db: DB, p: AnyPrincipal):
    """Send a friend a challenge. They must be an approved friend who is in the street."""
    me = await _child_for(db, child_id, p)
    if not me.town_enabled:
        raise ACIError("TOWN_OFF", "The neighbourhood is switched off for you. Ask a grown-up.", 403)
    if body.kind not in ch.KINDS or body.level not in ch.LEVELS:
        raise ACIError("BAD_CHALLENGE", "Pick one of the challenges on the list.", 400)
    now = time.monotonic()
    _expire_challenges(now)
    fid = next((f for f in await _friend_ids(db, me.id) if public_id(f) == body.to), None)
    other = await db.get(Child, fid) if fid else None
    if other is None or not other.town_enabled:
        raise ACIError("NOT_A_FRIEND", "You can only challenge your friends.", 403)
    if sum(1 for v in _CHALLENGES.values() if v["from"] == me.id and v["status"] == "open") >= 3:
        raise ACIError("SLOW_DOWN", "Wait for your friends to take the ones you sent.", 429)
    if any(v["from"] == me.id and v["to"] == other.id and v["status"] == "open" for v in _CHALLENGES.values()):
        raise ACIError("SLOW_DOWN", "They already have a challenge from you.", 409)
    level = ch.clamp_level(body.level, other.grade)   # never harder than the taker can manage
    cid = uuid.uuid4().hex[:10]
    _CHALLENGES[cid] = {"from": me.id, "to": other.id, "kind": body.kind, "level": level, "qs": ch.make(body.kind, level, random.SystemRandom().randrange(1 << 30)),
                        "status": "open", "t": now}
    await _log(db, me.id, "challenge", other.id, f"sent {ch.KINDS[body.kind]} ({level})")
    await db.commit()
    return {"id": cid, "level": level}


class Answers(BaseModel):
    answers: list[int] = Field(min_length=ch.QUESTIONS, max_length=ch.QUESTIONS)


@router.post("/town/{child_id}/challenge/{challenge_id}/answer")
async def take_challenge(child_id: uuid.UUID, challenge_id: str, body: Answers, db: DB, p: AnyPrincipal):
    me = await _child_for(db, child_id, p)
    v = _CHALLENGES.get(challenge_id)
    if v is None or v["to"] != me.id or v["status"] != "open":
        raise ACIError("NOT_FOUND", "That challenge is gone.", 404)
    if v["from"] not in await _friend_ids(db, me.id):   # the friendship ended in the meantime
        _CHALLENGES.pop(challenge_id, None)
        raise ACIError("NOT_FOUND", "That challenge is gone.", 404)
    score = sum(1 for given, q in zip(body.answers, v["qs"]) if given == q["a"])
    v.update(status="done", score=score, t=time.monotonic())
    await _log(db, me.id, "challenge", v["from"], f"took {ch.KINDS[v['kind']]}: {score}/{ch.QUESTIONS}")
    await db.commit()
    return {"score": score, "of": ch.QUESTIONS, "right": [q["a"] for q in v["qs"]]}


class Say(BaseModel):
    phrase: str


@router.get("/town/world")
async def world(p: AnyPrincipal):
    """The invented "people of Bengaluru" who live on the street (none is a real person or child)."""
    return {"friends": [{"id": f.id, "name": f.name, "emoji": f.emoji, "x": f.x, "place": f.place, "role": f.role, "age": f.age,
                         "setting": f.setting, "story": f.story, "loves": f.loves, "home": f.home} for f in CAST],
            "note": "Made-up friends, played by the app. Not real people."}


@router.post("/town/{child_id}/say")
async def say(child_id: uuid.UUID, body: Say, db: DB, p: AnyPrincipal):
    c = await _child_for(db, child_id, p)
    if not c.town_enabled:
        raise ACIError("TOWN_OFF", "The neighbourhood is switched off for you. Ask a grown-up.", 403)
    if body.phrase not in PHRASES:  # no free text, ever
        raise ACIError("PHRASE_NOT_ALLOWED", "Pick one of the phrases.", 400)
    now = time.monotonic()
    if now - _LAST_SAY.get(child_id, -99) < SAY_EVERY:
        raise ACIError("SLOW_DOWN", "Not so fast!", 429)
    _LAST_SAY[child_id] = now
    _SAYS[:] = [s for s in _SAYS if now - s[0] < SAY_VISIBLE] + [(now, child_id, _first(c.name), body.phrase)]
    await _log(db, child_id, "said", detail=PHRASES[body.phrase])
    await db.commit()
    return {"ok": True}


@router.post("/town/{child_id}/leave", status_code=204)
async def leave(child_id: uuid.UUID, db: DB, p: AnyPrincipal):
    await _child_for(db, child_id, p)
    _PRESENT.pop(child_id, None)
    _LAST_TICK.pop(child_id, None)
    _MET.difference_update({pair for pair in _MET if child_id in pair})


# ─── The parent ───────────────────────────────────────────────────────────────

class Enabled(BaseModel):
    enabled: bool


@router.post("/town/children/{child_id}/enabled")
async def set_enabled(child_id: uuid.UUID, body: Enabled, db: DB, p: AnyPrincipal, _: CurrentGuardian):
    c = await _child_for(db, child_id, p)
    c.town_enabled = body.enabled
    if not body.enabled:
        _PRESENT.pop(child_id, None)
    await db.commit()
    return {"child_id": str(c.id), "enabled": c.town_enabled}


@router.post("/town/children/{child_id}/code")
async def make_code(child_id: uuid.UUID, db: DB, p: AnyPrincipal, _: CurrentGuardian):
    """A one-use code for another family to type. It does nothing until you approve the request that follows."""
    c = await _child_for(db, child_id, p)
    code = new_link_code()
    db.add(FriendCode(child_id=c.id, code_hash=hash_link_code(code), expires_at=datetime.now(timezone.utc) + CODE_TTL))
    await db.commit()
    return {"code": code, "child_name": _first(c.name), "expires_in_hours": int(CODE_TTL.total_seconds() // 3600)}


class Join(BaseModel):
    child_id: uuid.UUID   # my child
    code: str = Field(min_length=4, max_length=12)


@router.post("/town/join", status_code=201)
async def join(body: Join, db: DB, p: AnyPrincipal, tid: CurrentGuardian):
    mine = await _child_for(db, body.child_id, p)
    now = time.monotonic()
    tries = [t for t in _JOINS.get(tid, []) if now - t < 3600]
    if len(tries) >= 10:
        raise ACIError("TOO_MANY_REQUESTS", "Too many tries. Try again later.", 429)
    _JOINS[tid] = tries + [now]
    bad = ACIError("INVALID_CODE", "That code is wrong or has expired.", 404)
    fc = (await db.execute(select(FriendCode).where(FriendCode.code_hash == hash_link_code(body.code)))).scalars().first()
    if fc is None:
        raise bad
    exp = fc.expires_at if fc.expires_at.tzinfo else fc.expires_at.replace(tzinfo=timezone.utc)
    other = await db.get(Child, fc.child_id)
    if exp < datetime.now(timezone.utc) or other is None:
        raise bad
    if other.parent_id == tid:
        raise ACIError("SAME_FAMILY", "That code is from your own family.", 400)
    pair = or_((Friendship.inviter_id == other.id) & (Friendship.joiner_id == mine.id), (Friendship.inviter_id == mine.id) & (Friendship.joiner_id == other.id))
    if (await db.execute(select(Friendship).where(pair, Friendship.status != "ended"))).scalars().first():
        raise ACIError("ALREADY_FRIENDS", "They are already friends, or waiting for approval.", 409)
    if len(await _friend_ids(db, mine.id)) >= MAX_FRIENDS:
        raise ACIError("TOO_MANY_FRIENDS", f"{_first(mine.name)} already has {MAX_FRIENDS} friends.", 400)
    f = Friendship(inviter_id=other.id, joiner_id=mine.id, status="pending")
    db.add(f)
    await db.delete(fc)  # one use
    await db.commit()
    return {"id": str(f.id), "status": "pending", "message": "Sent. The other family needs to approve before they can meet."}


async def _mine(db, fid: uuid.UUID, tid: uuid.UUID) -> tuple[Friendship, Child, Child]:
    f = await db.get(Friendship, fid)
    a = await db.get(Child, f.inviter_id) if f else None
    b = await db.get(Child, f.joiner_id) if f else None
    if not f or not a or not b or tid not in (a.parent_id, b.parent_id):
        raise ACIError("NOT_FOUND", "Friendship not found", 404)
    return f, a, b


@router.post("/town/friendships/{friendship_id}/approve")
async def approve(friendship_id: uuid.UUID, db: DB, tid: CurrentGuardian):
    """Code route: the family that made the code approves. Street route: the asking child's family first, then the other family."""
    f, inviter, joiner = await _mine(db, friendship_id, tid)
    if f.status == "asked":
        if joiner.parent_id != tid:
            raise ACIError("FORBIDDEN", "The family of the child who asked says yes first.", 403)
        f.status = "pending"
        await db.commit()
        return {"status": "pending"}
    if inviter.parent_id != tid:
        raise ACIError("FORBIDDEN", "The family that was asked approves.", 403)
    if f.status != "pending":
        raise ACIError("NOT_PENDING", "Nothing to approve.", 409)
    f.status, f.approved_at = "active", datetime.now(timezone.utc)
    await db.commit()
    return {"status": "active"}


@router.delete("/town/friendships/{friendship_id}", status_code=204)
async def end(friendship_id: uuid.UUID, db: DB, tid: CurrentGuardian):
    """Either parent can end it, or turn down a request. The children stop seeing each other at once."""
    f, a, b = await _mine(db, friendship_id, tid)
    f.status, f.ended_by = "ended", tid
    for cid in (a.id, b.id):
        _MET.difference_update({pair for pair in _MET if cid in pair})
    await db.commit()


@router.get("/town/friends")
async def friends(db: DB, p: AnyPrincipal, tid: CurrentGuardian):
    """For each of my children: is the neighbourhood on, and who are their friends and pending requests."""
    kids = (await db.execute(select(Child).where(Child.parent_id == tid).order_by(Child.created_at))).scalars().all()
    out = []
    for k in kids:
        rows = (await db.execute(select(Friendship).where(Friendship.status != "ended", or_(Friendship.inviter_id == k.id, Friendship.joiner_id == k.id)))).scalars().all()
        items = []
        for f in rows:
            mine_is_inviter = f.inviter_id == k.id
            other = await db.get(Child, f.joiner_id if mine_is_inviter else f.inviter_id)
            if other is None:
                continue
            if f.status == "active":
                state = "active"
            elif f.status == "asked":   # the street route, first half: only the asking child's family sees it yet
                if mine_is_inviter:
                    continue
                state = "approve_ask"
            else:
                state = "needs_you" if mine_is_inviter else "waiting_for_them"
            items.append({"id": str(f.id), "state": state, "name": _first(other.name), "avatar": other.avatar})
        out.append({"child_id": str(k.id), "name": k.name, "avatar": k.avatar, "enabled": k.town_enabled, "friends": items})
    return {"children": out}


@router.get("/town/log")
async def log(db: DB, p: AnyPrincipal, tid: CurrentGuardian, child_id: uuid.UUID = Query(...)):
    c = await _child_for(db, child_id, p)
    rows = (await db.execute(select(TownLog).where(TownLog.child_id == c.id).order_by(TownLog.at.desc()).limit(60))).scalars().all()
    names = {r.other_child_id: _first((await db.get(Child, r.other_child_id)).name) for r in rows if r.other_child_id and await db.get(Child, r.other_child_id)}
    return {"entries": [{"kind": r.kind, "with": names.get(r.other_child_id), "detail": r.detail, "at": r.at.isoformat() if r.at else None} for r in rows]}
