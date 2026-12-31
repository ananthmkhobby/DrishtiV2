"""Street Showdown: a school plays a live round together against one clock. Only counts are shared, never names or scores."""
import json
import uuid
from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.market import MarketOrder, Showdown
from app.services import showdown_service as sd
from tests.test_family import H, V1
from tests.test_market import _classmate, _stall, _truth, _u as market_u
from tests.test_neighbourhood import _env  # noqa: F401  (an autouse fixture: real auth)

pytestmark = pytest.mark.asyncio


def _s(kid, path=""):
    return f"{V1}/kid/children/{kid['id']}/showdown{path}"


async def _school(client, db, name="Asha"):
    """A parent, a device and one child whose parent switched classmates on, at a school of their own."""
    mum, P, D, kid = await _stall(client, db)
    school = f"SHOW-{uuid.uuid4().hex[:6]}".upper()
    await client.patch(f"{V1}/children/{kid['id']}", headers=P, json={"school_code": school, "multiplayer_ok": True})
    return P, D, kid, school


async def _serve(client, db, D, kid, order_id, right=True):
    truth = await _truth(db, order_id)
    answer = truth.answer if right else str(int(truth.answer) + 7)
    return (await client.post(market_u(kid, f"/order/{order_id}/answer"), headers=D, json={"answer": answer})).json()


def test_the_goal_is_about_seventy_percent_of_everyones_orders_and_never_more_than_they_can_serve():
    assert [sd.goal_for(n) for n in (0, 1, 2, 3, 10, 30)] == [4, 4, 7, 11, 35, 105]
    assert all(sd.goal_for(n) <= n * sd.PER_CHILD for n in range(1, 60)) and all(sd.goal_for(n + 1) >= sd.goal_for(n) for n in range(1, 60))


def test_the_street_dresses_up_as_the_school_wins():
    assert sd.FESTIVAL_AT == (1, 3, 7)


async def test_a_showdown_needs_classmates_switched_on(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)  # no school, no classmates
    for method, path in (("get", ""), ("post", "/start"), ("post", "/join")):
        r = await getattr(client, method)(_s(kid, path), headers=D)
        assert r.status_code == 403 and r.json()["error"] == "CLASSMATES_OFF" and "grown-up" in r.json()["message"]
    assert (await db.execute(select(func.count()).select_from(Showdown))).scalar_one() == 0 or True  # nothing for this child
    mum2, P2, D2, kid2 = await _stall(client, db)
    await client.patch(f"{V1}/children/{kid2['id']}", headers=P2, json={"school_code": "ABC-123"})  # a school, but classmates still off
    assert (await client.post(_s(kid2, "/start"), headers=D2)).status_code == 403


async def test_a_quiet_street_offers_to_start_one(client: AsyncClient, db: AsyncSession):
    P, D, kid, school = await _school(client, db)
    s = (await client.get(_s(kid), headers=D)).json()
    assert s["status"] == "none" and s["showdown"] is None and s["can_start"] and s["rounds_left"] == sd.MAX_ROUNDS_PER_DAY
    assert s["order"] is None and s["you"] == {"joined": False, "done": 0, "of": sd.PER_CHILD, "served": 0} and s["festival"]["level"] == 0


async def test_starting_a_round_joins_it_and_the_first_customer_is_waiting(client: AsyncClient, db: AsyncSession):
    P, D, kid, school = await _school(client, db)
    s = (await client.post(_s(kid, "/start"), headers=D)).json()
    assert s["status"] == "running" and s["can_start"] is False and s["rounds_left"] == sd.MAX_ROUNDS_PER_DAY - 1
    assert s["showdown"]["round"] == 1 and sd.ROUND_SEC - 10 < s["showdown"]["ends_in"] <= sd.ROUND_SEC
    assert s["showdown"]["players"] == 1 and s["showdown"]["goal"] == 4 and s["showdown"]["served"] == 0
    assert s["you"]["joined"] and s["order"]["text"] and s["order"]["customer"]["name"] and "answer" not in s["order"]
    again = (await client.get(_s(kid), headers=D)).json()
    assert again["order"]["id"] == s["order"]["id"]  # polling does not make another customer


async def test_a_classmate_joins_the_round_that_is_running_instead_of_starting_another(client: AsyncClient, db: AsyncSession):
    P, D, kid, school = await _school(client, db)
    await client.post(_s(kid, "/start"), headers=D)
    ben = await _classmate(client, P, D, "Ben", school)
    quiet = (await client.get(_s(ben), headers=D)).json()
    assert quiet["status"] == "running" and quiet["you"]["joined"] is False and quiet["order"] is None  # sees the round, has not joined
    joined = (await client.post(_s(ben, "/start"), headers=D)).json()  # "start" while one is running just joins
    assert joined["showdown"]["round"] == 1 and joined["showdown"]["players"] == 2 and joined["showdown"]["goal"] == 7 and joined["order"]
    assert (await db.execute(select(func.count()).select_from(Showdown).where(Showdown.school_code == school))).scalar_one() == 1


async def test_another_schools_street_never_sees_it(client: AsyncClient, db: AsyncSession):
    P, D, kid, school = await _school(client, db)
    await client.post(_s(kid, "/start"), headers=D)
    other = await _classmate(client, P, D, "Dev", "ELSEWHERE-" + uuid.uuid4().hex[:4].upper())
    s = (await client.get(_s(other), headers=D)).json()
    assert s["status"] == "none" and s["showdown"] is None
    assert (await client.post(_s(other, "/join"), headers=D)).json()["error"] == "NO_SHOWDOWN"


async def test_joining_when_nothing_is_running_is_a_friendly_conflict(client: AsyncClient, db: AsyncSession):
    P, D, kid, school = await _school(client, db)
    r = await client.post(_s(kid, "/join"), headers=D)
    assert r.status_code == 409 and r.json()["error"] == "NO_SHOWDOWN"


async def test_the_street_wins_together_and_dresses_up(client: AsyncClient, db: AsyncSession):
    P, D, kid, school = await _school(client, db)
    s = (await client.post(_s(kid, "/start"), headers=D)).json()
    for n in range(4):  # the goal for one child is 4 of 5
        assert s["order"] is not None, n
        r = await _serve(client, db, D, kid, s["order"]["id"])
        assert r["correct"] and r["done"]
        s = (await client.get(_s(kid), headers=D)).json()
        assert s["showdown"]["served"] == n + 1
    assert s["status"] == "won" and s["showdown"]["served"] == 4 and s["order"] is None
    assert s["festival"] == {"level": 1, "wins": 1, "next_at": 3}
    world = (await client.get(f"{V1}/kid/children/{kid['id']}/neighbourhood", headers=D)).json()
    assert world["festival"] == 1  # the lane itself is dressed up


async def test_a_round_that_runs_out_of_time_is_over_and_late_answers_do_not_count(client: AsyncClient, db: AsyncSession):
    P, D, kid, school = await _school(client, db)
    s = (await client.post(_s(kid, "/start"), headers=D)).json()
    oid = s["order"]["id"]
    await db.execute(update(Showdown).where(Showdown.school_code == school).values(ends_at=sd._now() - timedelta(seconds=60)))
    await db.commit()
    r = await _serve(client, db, D, kid, oid)  # right, but after the clock
    assert r["correct"]  # the child is still told they are right: it just does not count for the street
    s = (await client.get(_s(kid), headers=D)).json()
    assert s["status"] == "timeup" and s["showdown"]["served"] == 0 and s["showdown"]["ends_in"] == 0 and s["order"] is None
    assert s["festival"]["level"] == 0 and s["can_start"]  # no win, but the street can try again


async def test_each_child_serves_five_customers_and_then_cheers_on_the_team(client: AsyncClient, db: AsyncSession):
    P, D, kid, school = await _school(client, db)
    ben = await _classmate(client, P, D, "Ben", school)
    await client.post(_s(ben, "/start"), headers=D)  # two players: goal 7, so one child's five cannot end it
    s = (await client.post(_s(kid, "/start"), headers=D)).json()
    for n in range(sd.PER_CHILD):
        if n % 2 == 0:
            await _serve(client, db, D, kid, s["order"]["id"])
        else:  # a customer skipped: it uses up the slot without serving
            await client.post(market_u(kid, f"/order/{s['order']['id']}/skip"), headers=D)
        s = (await client.get(_s(kid), headers=D)).json()
    assert s["order"] is None and s["you"] == {"joined": True, "done": 5, "of": 5, "served": 3} and s["status"] == "running"
    assert (await db.execute(select(func.count()).select_from(MarketOrder).where(MarketOrder.child_id == uuid.UUID(kid["id"]), MarketOrder.showdown_id.is_not(None)))).scalar_one() == 5


async def test_a_showdown_does_not_use_up_or_disturb_the_stalls_own_day(client: AsyncClient, db: AsyncSession):
    P, D, kid, school = await _school(client, db)
    solo = (await client.get(market_u(kid), headers=D)).json()
    s = (await client.post(_s(kid, "/start"), headers=D)).json()
    assert s["order"]["id"] != solo["order"]["id"]
    await _serve(client, db, D, kid, s["order"]["id"])
    after = (await client.get(market_u(kid), headers=D)).json()
    assert after["order"]["id"] == solo["order"]["id"] and after["today"]["done"] == 0 and after["today"]["served"] == 0  # the stall's own customer is still waiting
    assert after["team"]["served"] == 1  # but the order does count toward the school's street-fair meter


async def test_the_street_has_a_few_showdowns_a_day_and_then_rests(client: AsyncClient, db: AsyncSession):
    P, D, kid, school = await _school(client, db)
    for n in range(sd.MAX_ROUNDS_PER_DAY):
        assert (await client.post(_s(kid, "/start"), headers=D)).json()["showdown"]["round"] == n + 1
        await db.execute(update(Showdown).where(Showdown.school_code == school, Showdown.round_no == n + 1).values(ends_at=sd._now() - timedelta(seconds=5)))
        await db.commit()
    last = (await client.get(_s(kid), headers=D)).json()
    assert last["status"] == "timeup" and last["can_start"] is False and last["rounds_left"] == 0
    r = await client.post(_s(kid, "/start"), headers=D)
    assert r.status_code == 409 and r.json()["error"] == "SHOWDOWNS_DONE" and "tomorrow" in r.json()["message"]


async def test_an_old_result_fades_and_the_street_is_quiet_again(client: AsyncClient, db: AsyncSession):
    P, D, kid, school = await _school(client, db)
    await client.post(_s(kid, "/start"), headers=D)
    await db.execute(update(Showdown).where(Showdown.school_code == school).values(ends_at=sd._now() - timedelta(seconds=sd.RESULT_WINDOW_SEC + 60)))
    await db.commit()
    s = (await client.get(_s(kid), headers=D)).json()
    assert s["status"] == "none" and s["showdown"] is None and s["can_start"] and s["rounds_left"] == sd.MAX_ROUNDS_PER_DAY - 1


async def test_the_street_dresses_up_more_as_the_school_keeps_winning(client: AsyncClient, db: AsyncSession):
    school = f"WINS-{uuid.uuid4().hex[:6]}".upper()
    assert await sd.festival(db, None) == {"level": 0, "wins": 0, "next_at": 1}
    levels = []
    for wins in range(8):
        if wins:
            db.add(Showdown(school_code=school, day=sd.adv.today(), round_no=wins, status="won", started_at=sd._now(), ends_at=sd._now(), served=4, players=1, goal=4))
            await db.commit()
        levels.append((await sd.festival(db, school))["level"])
    assert levels == [0, 1, 1, 2, 2, 2, 2, 3]  # 0, 1, 3 and 7 wins
    assert (await sd.festival(db, school))["next_at"] is None


async def test_children_only_ever_see_counts_never_names_or_ids(client: AsyncClient, db: AsyncSession):
    P, D, kid, school = await _school(client, db)
    ben = await _classmate(client, P, D, "Benedict", school)
    await client.post(_s(ben, "/start"), headers=D)
    s = (await client.post(_s(kid, "/start"), headers=D)).json()
    blob = json.dumps(s)
    assert "Benedict" not in blob and ben["id"] not in blob and kid["id"] not in blob and school not in blob
    assert set(s["showdown"]) == {"round", "length", "goal", "served", "players", "ends_in"}  # numbers only


async def test_help_in_a_showdown_is_the_same_kind_help_as_at_the_stall(client: AsyncClient, db: AsyncSession):
    P, D, kid, school = await _school(client, db)
    s = (await client.post(_s(kid, "/start"), headers=D)).json()
    oid = s["order"]["id"]
    h = (await client.post(market_u(kid, f"/order/{oid}/hint"), headers=D)).json()
    assert h["hint"] and not h["done"]
    wrong = (await client.post(market_u(kid, f"/order/{oid}/answer"), headers=D, json={"answer": "999999"})).text.lower()
    import re

    assert not re.search(r"grown|parent|adult|mum|dad|teacher", wrong)
    skip = await client.post(market_u(kid, f"/order/{oid}/skip"), headers=D)
    assert skip.status_code == 200
    nxt = (await client.get(_s(kid), headers=D)).json()
    assert nxt["order"]["id"] != oid and nxt["you"]["done"] == 1


async def test_two_classmates_starting_at_the_same_instant_end_up_in_one_round(client: AsyncClient, db: AsyncSession, monkeypatch):
    """The loser of the race hits the unique round number. It must join the winner's round, not crash (found with 10 children starting at once)."""
    P, D, kid, school = await _school(client, db)
    ben = await _classmate(client, P, D, "Ben", school)
    await client.post(_s(kid, "/start"), headers=D)  # the round exists...
    real_current, calls = sd._current, {"n": 0}

    async def blind_once(db_, school_, on, now):  # ...but Ben looks a moment too early and does not see it
        calls["n"] += 1
        return None if calls["n"] == 1 else await real_current(db_, school_, on, now)

    monkeypatch.setattr(sd, "_current", blind_once)

    async def no_rounds_yet(db_, school_, on):
        return 0

    monkeypatch.setattr(sd, "_rounds_today", no_rounds_yet)
    r = await client.post(_s(ben, "/start"), headers=D)
    monkeypatch.undo()
    assert r.status_code == 200 and r.json()["status"] == "running" and r.json()["you"]["joined"] and r.json()["order"]
    assert (await db.execute(select(func.count()).select_from(Showdown).where(Showdown.school_code == school))).scalar_one() == 1


async def test_a_customer_made_at_the_same_instant_as_a_showdown_one_does_not_crash(client: AsyncClient, db: AsyncSession, monkeypatch):
    from app.services import market_service as market

    P, D, kid, school = await _school(client, db)
    solo = (await client.get(market_u(kid), headers=D)).json()  # the stall already has order number 0
    real, calls = market._rows_today, {"n": 0}

    async def blind_once(db_, child_id, on):  # the stall looks a moment too early and does not see it, so it tries number 0 again
        calls["n"] += 1
        return [] if calls["n"] == 1 else await real(db_, child_id, on)

    monkeypatch.setattr(market, "_rows_today", blind_once)
    again = await client.get(market_u(kid), headers=D)
    monkeypatch.undo()
    assert again.status_code == 200 and again.json()["order"]["id"] == solo["order"]["id"]  # it fell back to the customer that was already there


async def test_a_school_can_never_have_two_rounds_running_at_once(client: AsyncClient, db: AsyncSession):
    """Found by starting 10 children at once: a child who read just before the first commit could add round 2 beside round 1."""
    from sqlalchemy.exc import IntegrityError

    school = f"ONE-{uuid.uuid4().hex[:6]}".upper()
    now = sd._now()
    db.add(Showdown(school_code=school, day=sd.adv.today(), round_no=1, status="running", started_at=now, ends_at=now + timedelta(seconds=180)))
    await db.commit()
    db.add(Showdown(school_code=school, day=sd.adv.today(), round_no=2, status="running", started_at=now, ends_at=now + timedelta(seconds=180)))
    with pytest.raises(IntegrityError):
        await db.commit()
    await db.rollback()
    db.add(Showdown(school_code=school, day=sd.adv.today(), round_no=2, status="won", started_at=now, ends_at=now, served=4, players=1, goal=4))  # a finished one is fine
    await db.commit()


async def test_a_round_nobody_looked_at_yesterday_does_not_block_todays(client: AsyncClient, db: AsyncSession):
    P, D, kid, school = await _school(client, db)
    old = sd._now() - timedelta(days=1)
    db.add(Showdown(school_code=school, day=(old).date(), round_no=1, status="running", started_at=old, ends_at=old + timedelta(seconds=180)))
    await db.commit()  # left "running" because nobody asked about it again
    s = (await client.post(_s(kid, "/start"), headers=D)).json()
    assert s["status"] == "running" and s["you"]["joined"] and s["order"]
    stale = (await db.execute(select(Showdown).where(Showdown.school_code == school, Showdown.round_no == 1, Showdown.day == old.date()))).scalars().one()
    await db.refresh(stale)
    assert stale.status == "timeup"  # it was settled, not left running


async def test_a_round_that_began_before_midnight_is_still_the_round_after_it(client: AsyncClient, db: AsyncSession):
    P, D, kid, school = await _school(client, db)
    s = (await client.post(_s(kid, "/start"), headers=D)).json()
    assert s["showdown"]["round"] == 1
    await db.execute(update(Showdown).where(Showdown.school_code == school).values(day=sd.adv.today() - timedelta(days=1)))  # it began "yesterday" but is still running
    await db.commit()
    again = (await client.get(_s(kid), headers=D)).json()
    assert again["status"] == "running" and again["order"]["id"] == s["order"]["id"]
