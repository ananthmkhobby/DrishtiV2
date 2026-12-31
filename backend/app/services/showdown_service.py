"""
Street Showdown: a live round that a whole school plays together, against one clock.

Anyone from a school whose parent switched classmates on can start a round, and any classmate can join while it runs. Everyone serves up
to 5 customers at their own Market Day stall (the orders are made in code at each child's own level, so the round is fair for a child who
is just starting and one who is racing ahead). The street wins together when enough orders are served before the clock runs out.

What children see of each other: a team bar and how many are playing. Never a name, never a score, never a ranking, and nothing to type.
What the street gets for winning: it dresses up. Bunting and lanterns appear on the lane for every child at that school, and grow as
the school wins more rounds. The reward belongs to the street, so nobody is left out and nobody is shamed.

Everything lives in the database and is read by polling, so it works across several server instances and survives a restart. The round
settles lazily, whenever anyone looks at it: no background timer is needed.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import ACIError
from app.ttl import cache
from app.models.child import Child
from app.models.market import MarketOrder, Showdown
from app.services import adventure_service as adv
from app.services import market_service as market

ROUND_SEC = 180
PER_CHILD = 5  # customers each child serves in one round
MAX_ROUNDS_PER_DAY = 4  # per school
MIN_GOAL = 4
RESULT_WINDOW_SEC = 600  # a finished round's result is shown for this long, then the street is quiet again
GRACE_SEC = 3  # an answer sent just as the clock ends still counts
FESTIVAL_AT = (1, 3, 7)  # rounds the school has won for the street to dress up: level 1, 2, 3


def goal_for(players: int) -> int:
    """About 70% of everyone's orders: a team has to work together, but one slow child never sinks it."""
    players = max(1, players)
    return min(players * PER_CHILD, max(MIN_GOAL, math.ceil(players * 3.5)))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _require(child: Child) -> str:
    if not (child.multiplayer_ok and child.school_code):
        raise ACIError("CLASSMATES_OFF", "Street Showdown is played with classmates. A grown-up can switch classmates on in the Parent page.", 403)
    return child.school_code


async def _latest(db: AsyncSession, school: str, on: date) -> Showdown | None:
    return (await db.execute(select(Showdown).where(Showdown.school_code == school, Showdown.day == on).order_by(Showdown.round_no.desc()).limit(1))).scalars().first()


async def _current(db: AsyncSession, school: str, on: date, now: datetime) -> Showdown | None:
    """The round to talk about: the one still running (even if it began before midnight), else today's latest. An expired one is settled first."""
    running = (await db.execute(select(Showdown).where(Showdown.school_code == school, Showdown.status == "running").order_by(Showdown.started_at.desc()).limit(1))).scalars().first()
    if running is not None:
        await _settle(db, running, now)
        if running.status == "running":
            return running
    return await _latest(db, school, on)


async def _rounds_today(db: AsyncSession, school: str, on: date) -> int:
    return int((await db.execute(select(func.count()).select_from(Showdown).where(Showdown.school_code == school, Showdown.day == on))).scalar_one())


async def _tally(db: AsyncSession, sd: Showdown) -> tuple[int, int]:
    """(orders served in time, children playing), shared for a second by everyone polling the same round. Only counts: nothing here says who."""
    return await cache.get(f"sd-tally:{sd.id}", 1.0, lambda: _tally_now(db, sd))


async def _tally_now(db: AsyncSession, sd: Showdown) -> tuple[int, int]:
    cutoff = _aware(sd.ends_at) + timedelta(seconds=GRACE_SEC)
    served = (await db.execute(select(func.count()).select_from(MarketOrder).where(
        MarketOrder.showdown_id == sd.id, MarketOrder.status == "served", MarketOrder.resolved_at <= cutoff))).scalar_one()
    players = (await db.execute(select(func.count(func.distinct(MarketOrder.child_id))).where(MarketOrder.showdown_id == sd.id))).scalar_one()
    return int(served), int(players)


async def _settle(db: AsyncSession, sd: Showdown, now: datetime) -> tuple[int, int, int]:
    """(served, players, goal) right now. A running round that has reached its goal is won, and one whose time is up is over: both are final."""
    if sd.status != "running":
        return sd.served, sd.players, sd.goal
    served, players = await _tally(db, sd)
    goal = goal_for(players)
    status = "won" if served >= goal else "timeup" if now >= _aware(sd.ends_at) else "running"
    if status != "running":
        sd.status, sd.served, sd.players, sd.goal = status, served, players, goal
        await db.commit()
        cache.invalidate(f"festival:{sd.school_code}")  # a win changes how dressed up the street is, now
    return served, players, goal


async def _mine(db: AsyncSession, child: Child, sd: Showdown) -> list[MarketOrder]:
    return list((await db.execute(select(MarketOrder).where(MarketOrder.showdown_id == sd.id, MarketOrder.child_id == child.id).order_by(MarketOrder.seq))).scalars().all())


async def _next_order(db: AsyncSession, child: Child, sd: Showdown, on: date) -> MarketOrder | None:
    every = await market._rows_today(db, child.id, on)  # solo and showdown orders share one numbering
    mine = [o for o in every if o.showdown_id == sd.id]
    skill_rows = await adv.skill_rows(db, child.id)
    learner = await market.lstore.load(db, child.id)
    for bump in range(3):
        order = market.build(child, on, len(every) + bump, skill_rows, mine[-1] if mine else None, learner)
        order.showdown_id = sd.id
        db.add(order)
        try:
            await db.commit()
            return order
        except IntegrityError:  # the stall made a customer at the same moment: take the next number
            await db.rollback()
            await db.refresh(child)  # a rollback expires everything the session holds, and the next line needs the child
    return None


async def festival(db: AsyncSession, school: str | None) -> dict:
    """How dressed up this school's street is: the rounds it has won, as 0 to 3."""
    if not school:
        return {"level": 0, "wins": 0, "next_at": FESTIVAL_AT[0]}
    return await cache.get(f"festival:{school}", 20.0, lambda: _festival_now(db, school))


async def _festival_now(db: AsyncSession, school: str) -> dict:
    wins = int((await db.execute(select(func.count()).select_from(Showdown).where(Showdown.school_code == school, Showdown.status == "won"))).scalar_one())
    from app.services import race_service  # here, not at the top: the race service builds on the market, as this module does

    wins += await race_service.street_wins(db, school)  # a buddy race finished counts too (one per pair per day)
    level = sum(wins >= t for t in FESTIVAL_AT)
    return {"level": level, "wins": wins, "next_at": FESTIVAL_AT[level] if level < len(FESTIVAL_AT) else None}


async def state(db: AsyncSession, child: Child, on: date | None = None) -> dict:
    school = _require(child)
    on, now = on or adv.today(), _now()
    sd = await _current(db, school, on, now)
    served = players = goal = 0
    if sd is not None:
        served, players, goal = await _settle(db, sd, now)
        if sd.status != "running" and (now - _aware(sd.ends_at)).total_seconds() > RESULT_WINDOW_SEC:
            sd = None  # an old result: the street is quiet again
    rounds = await _rounds_today(db, school, on)
    mine = await _mine(db, child, sd) if sd is not None else []
    order = None
    if sd is not None and sd.status == "running" and mine:  # joined: the next customer arrives as soon as the last one is served
        order = next((o for o in mine if o.status == "open"), None)
        if order is None and len(mine) < PER_CHILD:
            order = await _next_order(db, child, sd, on)
            if order is not None:
                mine.append(order)
    done = [o for o in mine if o.status != "open"]
    running = sd is not None and sd.status == "running"
    return {
        "label": market.LABEL, "status": sd.status if sd else "none",
        "showdown": None if sd is None else {
            "round": sd.round_no, "length": ROUND_SEC, "goal": goal, "served": served, "players": players,
            "ends_in": max(0, int((_aware(sd.ends_at) - now).total_seconds())) if running else 0,
        },
        "rounds_left": max(0, MAX_ROUNDS_PER_DAY - rounds), "can_start": not running and rounds < MAX_ROUNDS_PER_DAY,
        "you": {"joined": bool(mine), "done": len(done), "of": PER_CHILD, "served": sum(o.status == "served" for o in mine)},
        "order": market.order_view(order) if order is not None and running else None,
        "festival": await festival(db, school),
    }


async def join(db: AsyncSession, child: Child, on: date | None = None) -> dict:
    school = _require(child)
    on, now = on or adv.today(), _now()
    sd = await _current(db, school, on, now)
    if sd is None or sd.status != "running":
        raise ACIError("NO_SHOWDOWN", "There isn't a showdown on right now. Start one!", 409)
    if not await _mine(db, child, sd):
        await _next_order(db, child, sd, on)
    return await state(db, child, on)


async def start(db: AsyncSession, child: Child, on: date | None = None) -> dict:
    """Start a round for the school, or join the one already running."""
    school = _require(child)
    on, now = on or adv.today(), _now()
    sd = await _current(db, school, on, now)
    if sd is None or sd.status != "running":
        rounds = await _rounds_today(db, school, on)
        if rounds >= MAX_ROUNDS_PER_DAY:
            raise ACIError("SHOWDOWNS_DONE", "Your street has had all its showdowns for today. Come back tomorrow!", 409)
        db.add(Showdown(school_code=school, day=on, round_no=rounds + 1, status="running", started_at=now, ends_at=now + timedelta(seconds=ROUND_SEC)))
        try:
            await db.commit()
        except IntegrityError:  # a classmate started the same round at the same moment: join theirs
            await db.rollback()
            await db.refresh(child)
    return await join(db, child, on)
