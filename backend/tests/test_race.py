"""Buddy Race: two paired children drive one car; it moves only when both have answered. Counts only, never a name or a score."""
import json
import uuid
from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.buddy import Race
from app.models.learner import LearningEvent
from app.services import race_service as rs
from app.services import showdown_service as sd
from tests.test_family import H, V1
from tests.test_market import _classmate, _stall, _truth, _u as market_u
from tests.test_neighbourhood import _env  # noqa: F401  (an autouse fixture: real auth)

pytestmark = pytest.mark.asyncio


def _r(kid, path=""):
    return f"{V1}/kid/children/{kid['id']}/race{path}"


async def _buddies(client, db):
    """Asha and Ben: one family, one school, classmates on, paired. Returns (P, D, asha, ben, pair_id)."""
    mum, P, D, asha = await _stall(client, db)
    school = f"RACE-{uuid.uuid4().hex[:6]}".upper()
    await client.patch(f"{V1}/children/{asha['id']}", headers=P, json={"school_code": school, "multiplayer_ok": True})
    ben = await _classmate(client, P, D, "Ben", school)
    code = (await client.post(f"{V1}/children/{asha['id']}/buddy-invites", headers=P)).json()["code"]
    assert (await client.post(f"{V1}/buddy-invites/accept", headers=P, json={"code": code, "child_id": ben["id"]})).status_code == 201
    pair_id = (await client.get(f"{V1}/kid/children/{asha['id']}/buddies", headers=D)).json()["buddies"][0]["id"]
    return P, D, asha, ben, pair_id


async def _running(client, db):
    P, D, asha, ben, pair = await _buddies(client, db)
    assert (await client.post(_r(asha, "/start"), headers=D, json={"buddy_id": pair})).status_code == 200
    r = await client.post(_r(ben, "/join"), headers=D)
    assert r.status_code == 200 and r.json()["status"] == "running"
    return P, D, asha, ben, pair


async def _answer(client, db, D, kid, order, right=True):
    truth = await _truth(db, order["id"])
    answer = truth.answer if right else str(int(truth.answer) + 7)
    return (await client.post(market_u(kid, f"/order/{order['id']}/answer"), headers=D, json={"answer": answer})).json()


async def _state(client, D, kid):
    return (await client.get(_r(kid), headers=D)).json()


async def _checkpoint(client, db, D, asha, ben):
    """Both children finish their customer at the current checkpoint."""
    a, b = await _state(client, D, asha), await _state(client, D, ben)
    assert a["order"] and b["order"]
    await _answer(client, db, D, asha, a["order"])
    await _answer(client, db, D, ben, b["order"])


async def test_a_race_needs_classmates_and_a_real_buddy_of_your_own(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)  # no school, no classmates
    for method, path in (("get", ""), ("post", "/join"), ("post", "/cancel")):
        r = await getattr(client, method)(_r(kid, path), headers=D)
        assert r.status_code == 403 and r.json()["error"] == "CLASSMATES_OFF"
    P2, D2, asha, ben, pair = await _buddies(client, db)
    nobody = await client.post(_r(asha, "/start"), headers=D2, json={"buddy_id": str(uuid.uuid4())})
    assert nobody.status_code == 404 and nobody.json()["error"] == "BUDDY_NOT_FOUND"
    P3, D3, cy, dee, other_pair = await _buddies(client, db)  # a pair in another family
    theirs = await client.post(_r(asha, "/start"), headers=D2, json={"buddy_id": other_pair})
    assert theirs.status_code == 404  # not Asha's pair
    classmate = await _classmate(client, P2, D2, "Cara", (await client.get(f"{V1}/children", headers=P2)).json()[0]["school_code"])
    not_buddy = await client.post(_r(classmate, "/start"), headers=D2, json={"buddy_id": pair})
    assert not_buddy.status_code == 404  # a classmate who is not in that pair


async def test_a_quiet_street_has_no_race(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _buddies(client, db)
    assert (await _state(client, D, asha))["status"] == "none"


async def test_an_invitation_waits_for_the_buddy_and_only_the_buddy_can_take_it(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _buddies(client, db)
    a = (await client.post(_r(asha, "/start"), headers=D, json={"buddy_id": pair})).json()
    assert a["status"] == "lobby" and a["role"] == "starter" and a["lobby_ends_in"] > 200 and a["order"] is None
    b = await _state(client, D, ben)
    assert b["status"] == "lobby" and b["role"] == "guest" and b["buddy"]["nickname"].endswith("Fox") is False or b["buddy"]["nickname"]
    own = await client.post(_r(asha, "/join"), headers=D)
    assert own.status_code == 409 and own.json()["error"] == "OWN_RACE"
    again = await client.post(_r(asha, "/start"), headers=D, json={"buddy_id": pair})
    assert again.status_code == 409 and again.json()["error"] == "RACE_BUSY"
    joined = (await client.post(_r(ben, "/join"), headers=D)).json()
    assert joined["status"] == "running" and 230 <= joined["ends_in"] <= 240 and joined["order"]["text"]
    assert (await client.post(_r(ben, "/join"), headers=D)).status_code == 409  # already running: nothing to join


async def test_each_child_gets_their_own_question_and_never_the_answer(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _running(client, db)
    a, b = await _state(client, D, asha), await _state(client, D, ben)
    assert a["order"]["id"] != b["order"]["id"]
    for view in (a, b):
        assert view["order"]["hint"] is None and "answer" not in view["order"] and view["checkpoints"] == 6 and view["progress"] == 0
    rows = (await db.execute(select(Race))).scalars().all()
    assert any(r.status == "running" for r in rows)


async def test_the_car_moves_only_when_both_have_answered_and_a_child_who_is_ahead_waits(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _running(client, db)
    a, b = await _state(client, D, asha), await _state(client, D, ben)
    await _answer(client, db, D, asha, a["order"])
    a2 = await _state(client, D, asha)
    assert a2["progress"] == 0 and a2["you"]["done"] == 1 and a2["waiting"] is True and a2["order"] is None  # Asha waits for Ben
    b2 = await _state(client, D, ben)
    assert b2["buddy_done"] == 1 and b2["you"]["done"] == 0 and b2["progress"] == 0  # Ben sees how far Asha is, nothing more
    await _answer(client, db, D, ben, b["order"], right=False)  # a wrong answer: no penalty to the car, Ben can try again or ask for a hint
    assert (await _state(client, D, ben))["progress"] == 0
    await _answer(client, db, D, ben, b["order"])
    a3, b3 = await _state(client, D, asha), await _state(client, D, ben)
    assert a3["progress"] == b3["progress"] == 1 and a3["waiting"] is False and a3["order"] and b3["order"]  # the car moved; both have a new customer


async def test_a_hint_always_lets_a_stuck_child_through_so_the_car_is_never_stuck(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _running(client, db)
    a, b = await _state(client, D, asha), await _state(client, D, ben)
    await _answer(client, db, D, asha, a["order"])
    for _ in range(3):  # the third hint shows the way through and finishes Ben's customer
        h = (await client.post(market_u(ben, f"/order/{b['order']['id']}/hint"), headers=D)).json()
    assert h["done"] is True and h["revealed"] is True
    assert (await _state(client, D, asha))["progress"] == 1
    s = await _state(client, D, ben)
    b2 = await client.post(market_u(ben, f"/order/{s['order']['id']}/skip"), headers=D)  # skipping costs nothing either
    assert b2.status_code == 200


async def test_finishing_all_the_checkpoints_wins_the_race_and_the_car_gets_a_part(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _running(client, db)
    for _ in range(rs.CHECKPOINTS):
        await _checkpoint(client, db, D, asha, ben)
    a, b = await _state(client, D, asha), await _state(client, D, ben)
    for v in (a, b):
        assert v["status"] == "finished" and v["progress"] == 6 and v["order"] is None
        assert v["reward"]["car"] == {"level": 1, "name": "Blue stripes", "races": 1} and v["reward"]["street_win"] is True
    school = (await client.get(f"{V1}/children", headers=P)).json()[0]["school_code"]
    assert (await db.execute(select(func.count()).select_from(Race).where(Race.school_code == school, Race.status == "finished"))).scalar_one() == 1
    assert (await client.get(f"{V1}/kid/children/{asha['id']}/showdown", headers=D)).json()["festival"]["wins"] == 1  # the street got one win


async def test_the_street_gets_one_win_per_pair_per_day_however_many_races_they_finish(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _running(client, db)
    for _ in range(rs.CHECKPOINTS):
        await _checkpoint(client, db, D, asha, ben)
    await _state(client, D, asha)
    await db.execute(update(Race).values(ends_at=rs._now() - timedelta(hours=1)))  # the result is old: the street is quiet again
    await db.commit()
    assert (await client.post(_r(asha, "/start"), headers=D, json={"buddy_id": pair})).status_code == 200
    await client.post(_r(ben, "/join"), headers=D)
    for _ in range(rs.CHECKPOINTS):
        await _checkpoint(client, db, D, asha, ben)
    a = await _state(client, D, asha)
    assert a["status"] == "finished" and a["car"]["races"] == 2 and a["car"]["name"] == "Gold wheels"  # the car keeps growing
    assert (await client.get(f"{V1}/kid/children/{asha['id']}/showdown", headers=D)).json()["festival"]["wins"] == 1  # but the street's bunting counts the pair once a day


async def test_when_the_clock_runs_out_there_is_no_loser_just_how_far_the_car_got(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _running(client, db)
    await _checkpoint(client, db, D, asha, ben)
    await _checkpoint(client, db, D, asha, ben)
    from app.models.market import MarketOrder
    await db.execute(update(MarketOrder).where(MarketOrder.race_id.is_not(None)).values(resolved_at=rs._now() - timedelta(seconds=120)))  # answered in good time
    await db.execute(update(Race).where(Race.status == "running").values(ends_at=rs._now() - timedelta(seconds=30)))
    await db.commit()
    a = await _state(client, D, asha)
    assert a["status"] == "timeup" and a["progress"] == 2 and a["order"] is None and "reward" not in a
    assert (await _state(client, D, ben))["status"] == "timeup"
    assert (await client.get(f"{V1}/kid/children/{asha['id']}/showdown", headers=D)).json()["festival"]["wins"] == 0  # no win for the street, and no harm


async def test_an_answer_sent_just_as_the_clock_ends_still_counts_but_a_late_one_does_not(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _running(client, db)
    for _ in range(2):
        a, b = await _state(client, D, asha), await _state(client, D, ben)
        await _answer(client, db, D, asha, a["order"])
        await _answer(client, db, D, ben, b["order"])
        if _ == 0:  # the first checkpoint: the clock ended one second ago (inside the grace) and then the race is looked at
            await db.execute(update(Race).where(Race.status == "running").values(ends_at=rs._now() - timedelta(seconds=1)))
            await db.commit()
            assert (await _state(client, D, asha))["progress"] == 1  # counted: it was finished within the grace
            break
    P2, D2, asha2, ben2, pair2 = await _running(client, db)
    a, b = await _state(client, D2, asha2), await _state(client, D2, ben2)
    await _answer(client, db, D2, asha2, a["order"])
    await _answer(client, db, D2, ben2, b["order"])
    await db.execute(update(Race).where(Race.status == "running").values(ends_at=rs._now() - timedelta(seconds=60)))  # both answered a minute after the end
    await db.commit()
    assert (await _state(client, D2, asha2))["progress"] == 0


async def test_an_invitation_nobody_takes_expires_and_the_pair_can_try_again(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _buddies(client, db)
    await client.post(_r(asha, "/start"), headers=D, json={"buddy_id": pair})
    await db.execute(update(Race).where(Race.status == "lobby").values(created_at=rs._now() - timedelta(seconds=rs.LOBBY_SEC + 5)))
    await db.commit()
    assert (await _state(client, D, ben))["status"] == "none"
    assert (await client.post(_r(asha, "/start"), headers=D, json={"buddy_id": pair})).json()["status"] == "lobby"


async def test_either_child_can_stop_a_race_and_questions_already_answered_still_count_for_learning(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _running(client, db)
    a = await _state(client, D, asha)
    await _answer(client, db, D, asha, a["order"])
    assert (await client.post(_r(ben, "/cancel"), headers=D)).json()["status"] == "none"
    assert (await _state(client, D, asha))["status"] == "none"
    events = (await db.execute(select(LearningEvent).where(LearningEvent.child_id == uuid.UUID(asha["id"])))).scalars().all()
    assert [e.source for e in events] == ["race"]
    assert (await client.post(_r(asha, "/start"), headers=D, json={"buddy_id": pair})).status_code == 200  # a new race can start


async def test_ending_the_pair_ends_the_race(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _running(client, db)
    await client.delete(f"{V1}/buddies/{pair}", headers=P)
    assert (await _state(client, D, asha))["status"] == "none"
    assert (await _state(client, D, ben))["status"] == "none"


async def test_a_pair_has_a_limit_of_races_a_day(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _buddies(client, db)
    for _ in range(rs.MAX_PER_PAIR_PER_DAY):
        assert (await client.post(_r(asha, "/start"), headers=D, json={"buddy_id": pair})).status_code == 200
        await client.post(_r(ben, "/join"), headers=D)
        await client.post(_r(ben, "/cancel"), headers=D)
    r = await client.post(_r(asha, "/start"), headers=D, json={"buddy_id": pair})
    assert r.status_code == 409 and r.json()["error"] == "RACES_DONE"


async def test_race_orders_stay_out_of_the_childs_own_market_day(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _running(client, db)
    before = (await client.get(market_u(asha), headers=D)).json()["today"]["done"]
    a = await _state(client, D, asha)
    await _answer(client, db, D, asha, a["order"])
    after = (await client.get(market_u(asha), headers=D)).json()
    assert after["today"]["done"] == before == 0 and after["order"]["id"] != a["order"]["id"]


async def test_what_a_child_sees_has_no_real_name_no_child_id_and_no_score(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _running(client, db)
    a = await _state(client, D, asha)
    blob = json.dumps(a)
    assert "Ben" not in blob and ben["id"] not in blob and asha["id"] not in blob
    assert set(a["buddy"]) == {"avatar", "nickname"}
    assert not any(k in a for k in ("score", "rank", "correct", "wrong"))


async def test_market_orders_of_a_race_carry_the_race_and_the_checkpoint(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _running(client, db)
    for cp in range(2):
        await _checkpoint(client, db, D, asha, ben)
    from app.models.market import MarketOrder
    rows = (await db.execute(select(MarketOrder).where(MarketOrder.race_id.is_not(None)).order_by(MarketOrder.child_id, MarketOrder.race_cp))).scalars().all()
    mine = [(o.race_cp, o.status) for o in rows if str(o.child_id) == asha["id"]]
    assert [cp for cp, _ in mine][:2] == [0, 1]
