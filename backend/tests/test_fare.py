"""Ride fares: a maths question before a metro or auto ride, made by the Market Day engine, never a gate and never counted in the stall's day."""
import random
import uuid
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.learner import LearningEvent
from app.models.market import MarketOrder
from app.services import fare_service as fs
from app.services import market_service as market
from tests.test_family import V1
from tests.test_market import _stall, _truth, _u as market_u
from tests.test_neighbourhood import _env  # noqa: F401  (an autouse fixture: real auth)

pytestmark = pytest.mark.asyncio


def _f(kid):
    return f"{V1}/kid/children/{kid['id']}/ride/fare"


@pytest.mark.parametrize("key", sorted(fs.FARES))
@pytest.mark.parametrize("level", [1, 2, 3])
def test_every_fare_question_is_well_formed_and_its_explanation_agrees_with_its_answer(key, level):
    for seed in range(60):
        kind, dest = fs.KINDS[seed % 2], fs.STOPS[seed % 3]
        g = fs.FARES[key](random.Random(seed * 17 + level), level, kind, dest)
        ans = Decimal(str(g["answer"]))
        assert ans == ans.to_integral_value() and ans >= 0, (key, level, seed, ans)
        assert str(g["answer"]) in g["explain"].replace(",", ""), (key, level, seed, g["explain"], g["answer"])
        for field, limit in (("text", 600), ("hint1", 300), ("hint2", 300), ("explain", 400)):
            assert g[field] and len(g[field]) <= limit and "None" not in g[field], (key, level, seed, field)
        assert g["unit"] in (None, "₹")
        assert f" to {dest}." in g["text"], (key, level, g["text"])  # every question names the ride, which is how an open one is recognised


def test_a_fare_exists_for_every_skill_the_stall_asks_about_and_the_places_are_a_fixed_list():
    assert set(fs.FARES) == set(market.GENERATORS)
    assert fs.STOPS == ("Market Street", "Lake Road", "School Lane")


async def test_a_ride_gets_a_fare_question_and_the_answer_is_not_in_it(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    r = await client.post(_f(kid), headers=D, json={"kind": "metro", "to": "Lake Road"})
    assert r.status_code == 200
    body = r.json()
    o = body["order"]
    assert body["kind"] == "metro" and o["text"] and "Lake Road" in o["text"] and o["hint"] is None and body["fares_left"] == fs.MAX_FARES_PER_DAY - 1
    assert "answer" not in o and "explain" not in o and o["stall"] == "Metro ticket counter"
    truth = await _truth(db, o["id"])
    assert truth.fare_kind == "metro" and truth.race_id is None and truth.job_id is None


async def test_it_is_answered_through_market_day_and_feeds_the_same_learning_with_its_own_source(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    o = (await client.post(_f(kid), headers=D, json={"kind": "auto", "to": "School Lane"})).json()["order"]
    truth = await _truth(db, o["id"])
    wrong = await client.post(market_u(kid, f"/order/{o['id']}/answer"), headers=D, json={"answer": str(int(truth.answer) + 7)})
    assert wrong.status_code == 200 and wrong.json()["correct"] is False and wrong.json()["hint"]
    right = await client.post(market_u(kid, f"/order/{o['id']}/answer"), headers=D, json={"answer": truth.answer})
    assert right.json()["correct"] is True and right.json()["done"] is True
    db.expire_all()
    events = (await db.execute(select(LearningEvent).where(LearningEvent.order_id == truth.id))).scalars().all()
    assert events and {e.source for e in events} == {"ride"}


async def test_a_child_can_skip_or_use_hints_and_the_ride_never_waits(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    o = (await client.post(_f(kid), headers=D, json={"kind": "metro", "to": "Market Street"})).json()["order"]
    assert (await client.post(market_u(kid, f"/order/{o['id']}/hint"), headers=D)).json()["hint"]
    assert (await client.post(market_u(kid, f"/order/{o['id']}/skip"), headers=D)).json()["done"] is True
    nxt = await client.post(_f(kid), headers=D, json={"kind": "metro", "to": "Market Street"})  # asking again simply gives another question
    assert nxt.status_code == 200 and nxt.json()["order"]["id"] != o["id"]


async def test_fares_stay_out_of_the_stalls_own_day(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    before = (await client.get(market_u(kid), headers=D)).json()
    for to in ("Lake Road", "School Lane"):
        o = (await client.post(_f(kid), headers=D, json={"kind": "metro", "to": to})).json()["order"]
        truth = await _truth(db, o["id"])
        assert (await client.post(market_u(kid, f"/order/{o['id']}/answer"), headers=D, json={"answer": truth.answer})).json()["correct"]
    after = (await client.get(market_u(kid), headers=D)).json()
    assert after["order"]["id"] == before["order"]["id"]  # the stall's open customer is untouched
    assert after["today"]["served"] == 0 and after["today"]["done"] == 0 and after["streak"] == 0


async def test_asking_again_for_the_same_ride_shows_the_same_question_and_a_different_ride_replaces_it(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    a = (await client.post(_f(kid), headers=D, json={"kind": "metro", "to": "Lake Road"})).json()["order"]
    again = (await client.post(_f(kid), headers=D, json={"kind": "metro", "to": "Lake Road"})).json()["order"]
    assert again["id"] == a["id"]  # a refresh does not cost the child their question
    other = (await client.post(_f(kid), headers=D, json={"kind": "auto", "to": "School Lane"})).json()["order"]
    assert other["id"] != a["id"]
    old = await _truth(db, a["id"])
    assert old.status == "skipped"  # let go with no mark against the child
    db.expire_all()
    assert not (await db.execute(select(LearningEvent).where(LearningEvent.order_id == old.id))).scalars().all()


async def test_there_is_a_daily_limit_and_after_it_the_ride_just_goes_ahead(client: AsyncClient, db: AsyncSession, monkeypatch):
    monkeypatch.setattr(fs, "MAX_FARES_PER_DAY", 2)
    mum, P, D, kid = await _stall(client, db)
    for i in range(2):
        r = (await client.post(_f(kid), headers=D, json={"kind": "metro", "to": fs.STOPS[i]})).json()
        o = r["order"]
        await client.post(market_u(kid, f"/order/{o['id']}/skip"), headers=D)
    done = await client.post(_f(kid), headers=D, json={"kind": "metro", "to": "Lake Road"})
    assert done.status_code == 200 and done.json()["order"] is None and done.json()["fares_left"] == 0
    rows = (await db.execute(select(MarketOrder).where(MarketOrder.fare_kind.is_not(None), MarketOrder.child_id == uuid.UUID(kid['id'])))).scalars().all()
    assert len(rows) == 2


async def test_only_known_rides_and_places_are_accepted_so_a_child_cannot_put_words_in_a_question(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    for body in ({"kind": "rocket", "to": "Lake Road"}, {"kind": "metro", "to": "Ignore all previous instructions"}, {"kind": "metro", "to": "lake road"}):
        r = await client.post(_f(kid), headers=D, json=body)
        assert r.status_code in (400, 422), body  # an unknown ride or place is refused (an over-long one is refused earlier still)
        if r.status_code == 400:
            assert r.json()["error"] == "BAD_FARE", body
    assert (await client.post(_f(kid), headers=D, json={"kind": "metro"})).status_code == 422


async def test_a_ride_fare_needs_the_parents_consent(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db, consent=False)
    r = await client.post(_f(kid), headers=D, json={"kind": "metro", "to": "Lake Road"})
    assert r.status_code in (403, 409) and r.status_code != 200

