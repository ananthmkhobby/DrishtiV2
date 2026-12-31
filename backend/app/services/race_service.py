"""
Buddy Race: two children whose parents paired them drive one car (see buddy_service for the pairing).

  * The track has CHECKPOINTS checkpoints. At each one BOTH children get their own customer at their own level (the same orders as Market
    Day: a MarketOrder with this race's id), and answer, hint and skip through the usual Market Day endpoints.
  * The car moves to the next checkpoint only when both children have finished theirs. A child who is ahead waits, and can send their
    buddy a fixed signal ("your turn", "nice one") while they do.
  * There is no loser. If the clock runs out the screen says how far the car got. A finished race gives the pair's car a new part and
    puts one win towards the street's bunting (at most one per pair per day).
  * A child sees their buddy's avatar and made-up nickname, and how many checkpoints each has finished. Never a name, a score or a rank,
    and never whether the buddy was right.

Everything lives in the database and is read by polling (like Street Showdown), so it works across server instances and survives a
restart. The race settles lazily, whenever either child looks at it.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import ACIError
from app.models.buddy import Buddy, Race
from app.models.child import Child
from app.models.market import MarketOrder
from app.services import adventure_service as adv
from app.services import buddy_service, presence
from app.services import market_service as market
from app.ttl import cache

CHECKPOINTS = 6
RACE_SEC = 240
LOBBY_SEC = 300  # an invitation waits this long for the buddy
GRACE_SEC = 3  # an answer sent just as the clock ends still counts
RESULT_WINDOW_SEC = 120  # a finished race's result is shown for this long, then the street is quiet again
MAX_PER_PAIR_PER_DAY = 6
CARS = ("Red racer", "Blue stripes", "Gold wheels", "Flame decals", "Rainbow spoiler")  # what the pair's car has after 0, 1, 2 ... finished races


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _require(child: Child) -> str:
    if not (child.multiplayer_ok and child.school_code):
        raise ACIError("CLASSMATES_OFF", "Races are played with a buddy. A grown-up can switch classmates on and pair you in the Parent page.", 403)
    return child.school_code


def _other(b: Buddy, me: uuid.UUID) -> uuid.UUID:
    return b.child_b_id if b.child_a_id == me else b.child_a_id


async def _pair(db: AsyncSession, child: Child, buddy_id: uuid.UUID) -> tuple[Buddy, Child]:
    """The pair, and the other child, if this child really is in it and they can still be on the street together."""
    b = await db.get(Buddy, buddy_id)
    if b is None or b.status != "active" or child.id not in (b.child_a_id, b.child_b_id):
        raise ACIError("BUDDY_NOT_FOUND", "I couldn't find that buddy.", 404)
    other = await db.get(Child, _other(b, child.id))
    if other is None or other.id not in await buddy_service.buddy_ids(db, child.id):
        raise ACIError("BUDDY_NOT_FOUND", "I couldn't find that buddy.", 404)
    return b, other


async def _open_race(db: AsyncSession, child_id: uuid.UUID) -> Race | None:
    """The lobby or running race this child is in, with any of their buddies."""
    return (await db.execute(
        select(Race).join(Buddy, Buddy.id == Race.buddy_id).where(
            Race.status.in_(("lobby", "running")), or_(Buddy.child_a_id == child_id, Buddy.child_b_id == child_id)).order_by(Race.created_at.desc()).limit(1))).scalars().first()


async def _recent(db: AsyncSession, child_id: uuid.UUID, now: datetime) -> Race | None:
    """A race that just ended, so the result can be shown for a little while."""
    r = (await db.execute(
        select(Race).join(Buddy, Buddy.id == Race.buddy_id).where(
            Race.status.in_(("finished", "timeup")), or_(Buddy.child_a_id == child_id, Buddy.child_b_id == child_id)).order_by(Race.ends_at.desc()).limit(1))).scalars().first()
    if r is None or r.ends_at is None:
        return None
    return r if (now - _aware(r.ends_at)).total_seconds() <= RESULT_WINDOW_SEC else None


async def _done_counts(db: AsyncSession, race: Race, cutoff: datetime | None = None) -> dict[uuid.UUID, int]:
    """How many checkpoints each child has finished (served, learned or skipped). Only counts: nothing here says how they did."""
    q = select(MarketOrder.child_id, func.count()).where(MarketOrder.race_id == race.id, MarketOrder.status != "open")
    if cutoff is not None:
        q = q.where(MarketOrder.resolved_at <= cutoff)
    return {cid: int(n) for cid, n in (await db.execute(q.group_by(MarketOrder.child_id))).all()}


async def _settle(db: AsyncSession, race: Race, now: datetime) -> Race:
    """A waiting invitation that nobody took is over; a running race that reached the last checkpoint is won and one whose time is up is over."""
    if race.status in ("lobby", "running"):
        b = await db.get(Buddy, race.buddy_id)
        a_child = await db.get(Child, b.child_a_id)
        if b.status != "active" or b.child_b_id not in await buddy_service.buddy_ids(db, a_child.id):  # the parents ended the pair, or classmates were switched off
            race.status = "cancelled"
            await db.commit()
            return race
    if race.status == "lobby" and (now - _aware(race.created_at)).total_seconds() > LOBBY_SEC:
        race.status = "expired"
        await db.commit()
    elif race.status == "running":
        counts = await _done_counts(db, race, _aware(race.ends_at) + timedelta(seconds=GRACE_SEC))
        progress = min(counts.get(b.child_a_id, 0), counts.get(b.child_b_id, 0), race.checkpoints)
        finished = progress >= race.checkpoints
        if finished or now >= _aware(race.ends_at):
            race.status, race.progress = ("finished" if finished else "timeup"), progress
            if finished:
                race.ends_at = min(_aware(race.ends_at), now)  # the clock stops when the car arrives
            await db.commit()
            cache.invalidate(f"festival:{race.school_code}")  # a finished race changes how dressed up the street is, now
    return race


async def _finished_count(db: AsyncSession, buddy_id: uuid.UUID) -> int:
    return int((await db.execute(select(func.count()).select_from(Race).where(Race.buddy_id == buddy_id, Race.status == "finished"))).scalar_one())


def car_view(finished: int) -> dict:
    level = min(finished, len(CARS) - 1)
    return {"level": level, "name": CARS[level], "races": finished}


async def _next_order(db: AsyncSession, child: Child, race: Race, cp: int, on: date) -> MarketOrder | None:
    every = await market._rows_today(db, child.id, on)  # solo, showdown and race orders share one numbering
    mine = [o for o in every if o.race_id == race.id]
    skill_rows = await adv.skill_rows(db, child.id)
    learner = await market.lstore.load(db, child.id)
    for bump in range(3):
        order = market.build(child, on, len(every) + bump, skill_rows, mine[-1] if mine else None, learner)
        order.race_id, order.race_cp = race.id, cp
        db.add(order)
        try:
            await db.commit()
            return order
        except IntegrityError:  # the stall made a customer at the same moment: take the next number
            await db.rollback()
            await db.refresh(child)
    return None


async def state(db: AsyncSession, child: Child, on: date | None = None) -> dict:
    _require(child)
    on, now = on or adv.today(), _now()
    race = await _open_race(db, child.id)
    if race is not None:
        await _settle(db, race, now)
    if race is None or race.status not in ("lobby", "running"):
        race = race if race is not None and race.status in ("finished", "timeup") else await _recent(db, child.id, now)  # cancelled or expired: nothing to show
    if race is None:
        return {"status": "none", "label": market.LABEL}

    b = await db.get(Buddy, race.buddy_id)
    other = await db.get(Child, _other(b, child.id))
    view = {
        "label": market.LABEL, "status": race.status, "buddy_id": str(b.id), "role": "starter" if race.created_by == child.id else "guest",
        "buddy": {"avatar": other.avatar, "nickname": presence.nickname(other.id, other.avatar)},
        "checkpoints": race.checkpoints, "progress": race.progress, "length": RACE_SEC, "ends_in": 0, "you": {"done": 0}, "buddy_done": 0,
        "waiting": False, "order": None, "car": car_view(await _finished_count(db, b.id)),
    }
    if race.status == "lobby":
        view["lobby_ends_in"] = max(0, int(LOBBY_SEC - (now - _aware(race.created_at)).total_seconds()))
        return view
    counts = await _done_counts(db, race, _aware(race.ends_at) + timedelta(seconds=GRACE_SEC))
    mine, theirs = counts.get(child.id, 0), counts.get(other.id, 0)
    view["you"], view["buddy_done"] = {"done": mine}, theirs
    view["progress"] = race.progress if race.status != "running" else min(mine, theirs, race.checkpoints)
    if race.status == "running":
        view["ends_in"] = max(0, int((_aware(race.ends_at) - now).total_seconds()))
        open_order = (await db.execute(select(MarketOrder).where(MarketOrder.race_id == race.id, MarketOrder.child_id == child.id, MarketOrder.status == "open"))).scalars().first()
        if open_order is None and mine <= theirs and mine < race.checkpoints:  # the next customer arrives once the buddy has caught up
            open_order = await _next_order(db, child, race, mine, on)
        view["order"] = market.order_view(open_order) if open_order is not None else None
        view["waiting"] = open_order is None and mine > theirs
    elif race.status == "finished":
        view["reward"] = {"car": view["car"], "street_win": True}
    return view


async def start(db: AsyncSession, child: Child, buddy_id: uuid.UUID, on: date | None = None) -> dict:
    """Invite a buddy to a race. They have a few minutes to join."""
    school = _require(child)
    on, now = on or adv.today(), _now()
    b, other = await _pair(db, child, buddy_id)
    for c in (child, other):
        busy = await _open_race(db, c.id)
        if busy is not None:
            await _settle(db, busy, now)
            if busy.status in ("lobby", "running"):
                raise ACIError("RACE_BUSY", "There's already a race on. Finish it first." if c.id == child.id else f"{presence.nickname(other.id, other.avatar)} is already in a race. Try again soon.", 409)
    today = int((await db.execute(select(func.count()).select_from(Race).where(Race.buddy_id == b.id, Race.day == on, Race.started_at.is_not(None)))).scalar_one())
    if today >= MAX_PER_PAIR_PER_DAY:
        raise ACIError("RACES_DONE", "You two have had all your races for today. Come back tomorrow!", 409)
    db.add(Race(buddy_id=b.id, school_code=school, day=on, created_by=child.id, status="lobby", checkpoints=CHECKPOINTS, created_at=now))
    try:
        await db.commit()
    except IntegrityError:  # the same pair pressed start at the same moment
        await db.rollback()
        await db.refresh(child)
        raise ACIError("RACE_BUSY", "There's already a race on. Finish it first.", 409)
    return await state(db, child, on)


async def join(db: AsyncSession, child: Child, on: date | None = None) -> dict:
    """The invited buddy joins: the clock starts for both."""
    _require(child)
    on, now = on or adv.today(), _now()
    race = await _open_race(db, child.id)
    if race is not None:
        await _settle(db, race, now)
    if race is None or race.status != "lobby":
        raise ACIError("NO_RACE", "Nobody is waiting for a race right now.", 409)
    if race.created_by == child.id:
        raise ACIError("OWN_RACE", "You started this race. Your buddy has to join it.", 409)
    race.status, race.started_at, race.ends_at = "running", now, now + timedelta(seconds=RACE_SEC)
    await db.commit()
    return await state(db, child, on)


async def cancel(db: AsyncSession, child: Child) -> dict:
    """Either child can stop a waiting or running race. Nothing is lost: the questions they answered still count for their learning."""
    _require(child)
    race = await _open_race(db, child.id)
    if race is not None and race.status in ("lobby", "running"):
        race.status = "cancelled"
        await db.commit()
    return {"status": "none", "label": market.LABEL}


async def street_wins(db: AsyncSession, school: str) -> int:
    """Finished races that count towards the street's bunting: one per pair per day, however many races they won."""
    sub = select(Race.buddy_id, Race.day).where(Race.school_code == school, Race.status == "finished").distinct().subquery()
    return int((await db.execute(select(func.count()).select_from(sub))).scalar_one())
