"""
Buddy Challenge: two children whose parents paired them learn a concept together, one half each, and challenge each other.

  1. One buddy invites the other and picks a concept (a fixed list). The starter learns half 0, the guest half 1.
  2. Each reads the teach card for their own half and taps "I'm ready".
  3. Each builds a challenge for the OTHER from fixed menus (how hard, which numbers, which story, which cheer) and sends it. No free text.
  4. Each answers the challenge they were sent. It is an ordinary Market Day question (a MarketOrder with this duel_id), so it has the same
     hints, three wrong tries show the way through, it can be skipped, and it feeds the same learning numbers. Before answering, a child
     can read the card of the half their buddy learned: that is the "teach" part.
  5. The pair finish when both have finished. They share a sticker for the concept. There is no loser.

It is send-and-reply: nobody has to be online together, and it feels live when both are (the screens poll the same database rows, like Race).
A buddy's names, scores and whether they were right are never shown: only the avatar, a made-up nickname and which step they are on.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import ACIError
from app.learner import model as lmodel
from app.learner import store as lstore
from app.models.buddy import Buddy, Duel
from app.models.child import Child
from app.models.market import MarketOrder
from app.services import adventure_service as adv
from app.services import buddy_service, duel_content, presence
from app.services import market_service as market

LOBBY_SEC = 24 * 3600  # an invitation waits a day for the buddy
RUN_SEC = 48 * 3600  # a challenge that is not finished in two days fades away
RESULT_WINDOW_SEC = 6 * 3600  # a finished challenge is shown for a while, then the street is quiet again
MAX_PER_PAIR_PER_DAY = 4


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _require(child: Child) -> str:
    if not (child.multiplayer_ok and child.school_code):
        raise ACIError("CLASSMATES_OFF", "Challenges are played with a buddy. A grown-up can switch classmates on and pair you in the Parent page.", 403)
    return child.school_code


def _other(b: Buddy, me: uuid.UUID) -> uuid.UUID:
    return b.child_b_id if b.child_a_id == me else b.child_a_id


async def _pair(db: AsyncSession, child: Child, buddy_id: uuid.UUID) -> tuple[Buddy, Child]:
    b = await db.get(Buddy, buddy_id)
    if b is None or b.status != "active" or child.id not in (b.child_a_id, b.child_b_id):
        raise ACIError("BUDDY_NOT_FOUND", "I couldn't find that buddy.", 404)
    other = await db.get(Child, _other(b, child.id))
    if other is None or other.id not in await buddy_service.buddy_ids(db, child.id):
        raise ACIError("BUDDY_NOT_FOUND", "I couldn't find that buddy.", 404)
    return b, other


async def _open(db: AsyncSession, child_id: uuid.UUID) -> Duel | None:
    return (await db.execute(
        select(Duel).join(Buddy, Buddy.id == Duel.buddy_id).where(
            Duel.status.in_(("lobby", "running")), or_(Buddy.child_a_id == child_id, Buddy.child_b_id == child_id)).order_by(Duel.created_at.desc()).limit(1))).scalars().first()


async def _recent(db: AsyncSession, child_id: uuid.UUID, now: datetime) -> Duel | None:
    d = (await db.execute(
        select(Duel).join(Buddy, Buddy.id == Duel.buddy_id).where(
            Duel.status == "finished", or_(Buddy.child_a_id == child_id, Buddy.child_b_id == child_id)).order_by(Duel.finished_at.desc()).limit(1))).scalars().first()
    return d if d is not None and d.finished_at is not None and (now - _aware(d.finished_at)).total_seconds() <= RESULT_WINDOW_SEC else None


async def _orders(db: AsyncSession, duel: Duel) -> dict[uuid.UUID, MarketOrder]:
    """The challenge each child was SENT, by the child who answers it."""
    rows = (await db.execute(select(MarketOrder).where(MarketOrder.duel_id == duel.id))).scalars().all()
    return {o.child_id: o for o in rows}


async def _settle(db: AsyncSession, duel: Duel, now: datetime) -> Duel:
    if duel.status not in ("lobby", "running"):
        return duel
    b = await db.get(Buddy, duel.buddy_id)
    a_child = await db.get(Child, b.child_a_id)
    if b.status != "active" or b.child_b_id not in await buddy_service.buddy_ids(db, a_child.id):  # the parents ended the pair, or classmates were switched off
        duel.status = "cancelled"
        await db.commit()
        return duel
    if duel.status == "lobby" and (now - _aware(duel.created_at)).total_seconds() > LOBBY_SEC:
        duel.status = "expired"
        await db.commit()
    elif duel.status == "running":
        if (now - _aware(duel.started_at)).total_seconds() > RUN_SEC:
            duel.status = "expired"
            await db.commit()
        elif duel.starter_challenge and duel.guest_challenge:
            orders = await _orders(db, duel)
            if len(orders) == 2 and all(o.status != "open" for o in orders.values()):
                duel.status, duel.finished_at = "finished", now
                await db.commit()
    return duel


async def _finished_concepts(db: AsyncSession, buddy_id: uuid.UUID) -> list[str]:
    rows = (await db.execute(select(Duel.concept).where(Duel.buddy_id == buddy_id, Duel.status == "finished").distinct())).scalars().all()
    return [k for k in (c.key for c in duel_content.CONCEPTS) if k in set(rows)]


def _catalogue() -> list[dict]:
    return [{"key": c.key, "title": c.title, "emoji": c.emoji, "tagline": c.tagline, "halves": [h.title for h in c.halves]} for c in duel_content.CONCEPTS]


def _previews(concept: str, half: int) -> list[str]:
    """The question every pick makes, indexed level * 9 + pick * 3 + story, so the sender sees what they are sending."""
    return [duel_content.build(concept, half, {"level": lv, "pick": pk, "story": st})["text"] for lv in range(3) for pk in range(3) for st in range(3)]


async def _next_order(db: AsyncSession, recipient: Child, duel: Duel, gen: dict, half: int, on: date) -> MarketOrder:
    every = await market._rows_today(db, recipient.id, on)
    skill = duel_content.skill(duel.concept, half)
    for bump in range(3):
        order = MarketOrder(id=uuid.uuid4(), child_id=recipient.id, day=on, seq=len(every) + bump, skill_key=skill, level=2, stall="Buddy Challenge", customer="Your buddy", customer_emoji="\U0001f3af",
                            text=gen["text"], unit=gen["unit"], answer=str(gen["answer"]), hint1=gen["hint1"], hint2=gen["hint2"], explain=gen["explain"],
                            bloom=lmodel.MATHS_BLOOM.get(skill), item_key=lstore.item_key(gen["text"]), duel_id=duel.id)
        db.add(order)
        try:
            await db.commit()
            return order
        except IntegrityError:  # the stall made a customer at the same moment: take the next number
            await db.rollback()
            await db.refresh(recipient)
            await db.refresh(duel)
    raise ACIError("TRY_AGAIN", "Something got in the way. Please try again.", 409)


def _role(duel: Duel, child: Child) -> str:
    return "starter" if duel.created_by == child.id else "guest"


async def state(db: AsyncSession, child: Child, on: date | None = None) -> dict:
    _require(child)
    on, now = on or adv.today(), _now()
    duel = await _open(db, child.id)
    if duel is not None:
        await _settle(db, duel, now)
    if duel is None or duel.status not in ("lobby", "running", "finished"):
        duel = await _recent(db, child.id, now)
    base = {"label": "A game with a buddy. Everyone in it is a real classmate your parents chose.", "concepts": _catalogue()}
    if duel is None:
        return {**base, "status": "none"}
    b = await db.get(Buddy, duel.buddy_id)
    other = await db.get(Child, _other(b, child.id))
    role = _role(duel, child)
    mine, theirs = (0, 1) if role == "starter" else (1, 0)  # which half each child learns
    concept = duel_content.BY_KEY[duel.concept]
    view = {
        **base, "status": duel.status, "buddy_id": str(b.id), "role": role,
        "buddy": {"avatar": other.avatar, "nickname": presence.nickname(other.id, other.avatar)},
        "concept": {"key": concept.key, "title": concept.title, "emoji": concept.emoji, "tagline": concept.tagline},
        "my_half": duel_content.card(duel.concept, mine), "buddy_half": duel_content.card(duel.concept, theirs),
        "phase": "invited" if role == "guest" else "waiting", "order": None, "menu": None, "previews": None, "cheer": None,
        "stickers": await _finished_concepts(db, b.id), "buddy_step": None,
    }
    if duel.status == "lobby":
        view["phase"] = "waiting" if role == "starter" else "invited"
        return view
    my_ready, their_ready = (duel.starter_ready_at, duel.guest_ready_at) if role == "starter" else (duel.guest_ready_at, duel.starter_ready_at)
    my_sent, their_sent = (duel.starter_challenge, duel.guest_challenge) if role == "starter" else (duel.guest_challenge, duel.starter_challenge)
    orders = await _orders(db, duel)
    sent_to_me, sent_by_me = orders.get(child.id), orders.get(other.id)
    # one word for where the buddy is, never how they did
    view["buddy_step"] = "reading" if not their_ready else "making" if not their_sent else "answering" if (orders.get(other.id) and orders[other.id].status == "open") else "done"
    if duel.status == "finished":
        view["phase"] = "finished"
        return view
    if not my_ready:
        view["phase"] = "learn"
    elif not my_sent:
        view["phase"] = "make"
        view["menu"], view["previews"] = duel_content.menu(duel.concept, mine), _previews(duel.concept, mine)
    elif sent_to_me is not None and sent_to_me.status == "open":
        view["phase"] = "answer"
        view["order"] = market.order_view(sent_to_me)
        view["cheer"] = duel_content.CHEERS[their_sent["cheer"]] if their_sent else None
    elif sent_to_me is not None:  # answered: wait for the buddy to finish mine
        view["phase"] = "waiting_buddy" if sent_by_me is not None and sent_by_me.status == "open" else "finishing"
    else:
        view["phase"] = "waiting_challenge"  # I have sent mine; the buddy has not made theirs yet
    return view


async def start(db: AsyncSession, child: Child, buddy_id: uuid.UUID, concept: str, on: date | None = None) -> dict:
    school = _require(child)
    on, now = on or adv.today(), _now()
    if not duel_content.valid(concept):
        raise ACIError("NO_CONCEPT", "Pick one of the challenges from the list.", 422)
    b, other = await _pair(db, child, buddy_id)
    for c in (child, other):
        busy = await _open(db, c.id)
        if busy is not None:
            await _settle(db, busy, now)
            if busy.status in ("lobby", "running"):
                raise ACIError("DUEL_BUSY", "You already have a challenge on. Finish it first." if c.id == child.id else f"{presence.nickname(other.id, other.avatar)} already has a challenge on. Try again soon.", 409)
    today = int((await db.execute(select(func.count()).select_from(Duel).where(Duel.buddy_id == b.id, Duel.day == on))).scalar_one())
    if today >= MAX_PER_PAIR_PER_DAY:
        raise ACIError("DUELS_DONE", "You two have done all your challenges for today. Come back tomorrow!", 409)
    db.add(Duel(buddy_id=b.id, school_code=school, day=on, created_by=child.id, concept=concept, status="lobby", created_at=now))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        await db.refresh(child)
        raise ACIError("DUEL_BUSY", "You already have a challenge on. Finish it first.", 409)
    return await state(db, child, on)


async def _mine(db: AsyncSession, child: Child, now: datetime) -> Duel:
    duel = await _open(db, child.id)
    if duel is not None:
        await _settle(db, duel, now)
    if duel is None or duel.status != "running":
        raise ACIError("NO_DUEL", "There's no challenge going on right now.", 409)
    return duel


async def join(db: AsyncSession, child: Child, on: date | None = None) -> dict:
    _require(child)
    on, now = on or adv.today(), _now()
    duel = await _open(db, child.id)
    if duel is not None:
        await _settle(db, duel, now)
    if duel is None or duel.status != "lobby":
        raise ACIError("NO_DUEL", "Nobody is waiting with a challenge right now.", 409)
    if duel.created_by == child.id:
        raise ACIError("OWN_DUEL", "You started this challenge. Your buddy has to say yes.", 409)
    duel.status, duel.started_at = "running", now
    await db.commit()
    return await state(db, child, on)


async def ready(db: AsyncSession, child: Child, on: date | None = None) -> dict:
    """The child has read their own half and is ready to make a challenge."""
    _require(child)
    on, now = on or adv.today(), _now()
    duel = await _mine(db, child, now)
    if _role(duel, child) == "starter":
        duel.starter_ready_at = duel.starter_ready_at or now
    else:
        duel.guest_ready_at = duel.guest_ready_at or now
    await db.commit()
    return await state(db, child, on)


async def send(db: AsyncSession, child: Child, picks: dict, on: date | None = None) -> dict:
    """Send the buddy a challenge built from the menus. Only the four small picks are read; anything else is ignored."""
    _require(child)
    on, now = on or adv.today(), _now()
    duel = await _mine(db, child, now)
    role = _role(duel, child)
    ready_at, sent = (duel.starter_ready_at, duel.starter_challenge) if role == "starter" else (duel.guest_ready_at, duel.guest_challenge)
    if ready_at is None:
        raise ACIError("READ_FIRST", "Read your card first, then you can make a challenge.", 409)
    if sent:
        raise ACIError("ALREADY_SENT", "You have already sent your challenge.", 409)
    p = duel_content.clean(picks)
    if p is None:
        raise ACIError("BAD_PICK", "Pick from the choices on the screen.", 422)
    b = await db.get(Buddy, duel.buddy_id)
    other = await db.get(Child, _other(b, child.id))
    half = 0 if role == "starter" else 1  # the challenge is about the half the sender learned
    gen = duel_content.build(duel.concept, half, p)
    if role == "starter":
        duel.starter_challenge = p
    else:
        duel.guest_challenge = p
    await db.commit()
    try:
        await _next_order(db, other, duel, gen, half, on)
    except Exception:
        if role == "starter":  # the question could not be made: the challenge is not sent, so it can be tried again
            duel.starter_challenge = None
        else:
            duel.guest_challenge = None
        await db.commit()
        raise
    return await state(db, child, on)


async def cancel(db: AsyncSession, child: Child) -> dict:
    """Either child can stop a challenge. Nothing is lost: answers already given still count for their learning."""
    _require(child)
    duel = await _open(db, child.id)
    if duel is not None and duel.status in ("lobby", "running"):
        duel.status = "cancelled"
        await db.commit()
    return {"status": "none", "label": "A game with a buddy.", "concepts": _catalogue()}
