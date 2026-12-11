"""Buddy Challenge: two paired children learn half a concept each and challenge each other. Picks only, never text; no score of a buddy is shown."""
import json
import uuid
from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.buddy import Duel
from app.models.market import MarketOrder
from app.services import duel_content, duel_service as ds
from tests.test_family import H, V1
from tests.test_market import _stall, _truth, _u as market_u
from tests.test_neighbourhood import _env  # noqa: F401  (an autouse fixture: real auth)
from tests.test_race import _buddies

pytestmark = pytest.mark.asyncio


def _d(kid, path=""):
    return f"{V1}/kid/children/{kid['id']}/duel{path}"


async def _state(client, D, kid):
    return (await client.get(_d(kid), headers=D)).json()


async def _running(client, db, concept="rectangles"):
    P, D, asha, ben, pair = await _buddies(client, db)
    assert (await client.post(_d(asha, "/start"), headers=D, json={"buddy_id": pair, "concept": concept})).status_code == 200
    r = await client.post(_d(ben, "/join"), headers=D)
    assert r.status_code == 200 and r.json()["status"] == "running"
    return P, D, asha, ben, pair


PICKS = {"level": 0, "pick": 1, "story": 0, "cheer": 1}


async def _both_sent(client, D, asha, ben):
    for kid in (asha, ben):
        assert (await client.post(_d(kid, "/ready"), headers=D)).status_code == 200
        r = await client.post(_d(kid, "/send"), headers=D, json=PICKS)
        assert r.status_code == 200, r.text


async def test_a_challenge_needs_classmates_and_a_real_buddy_of_your_own(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    for method, path in (("get", ""), ("post", "/join"), ("post", "/ready"), ("post", "/cancel")):
        r = await getattr(client, method)(_d(kid, path), headers=D)
        assert r.status_code == 403 and r.json()["error"] == "CLASSMATES_OFF"
    P2, D2, asha, ben, pair = await _buddies(client, db)
    assert (await client.post(_d(asha, "/start"), headers=D2, json={"buddy_id": str(uuid.uuid4()), "concept": "rectangles"})).status_code == 404
    assert (await client.post(_d(asha, "/start"), headers=D2, json={"buddy_id": pair, "concept": "nope"})).status_code == 422
    assert (await client.get(_d(asha), headers=D2)).json()["status"] == "none"


async def test_each_buddy_learns_a_different_half_then_challenges_the_other_on_it(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _running(client, db)
    a, b = await _state(client, D, asha), await _state(client, D, ben)
    assert a["phase"] == b["phase"] == "learn" and a["role"] == "starter" and b["role"] == "guest"
    assert a["my_half"]["title"] == "The way round" and b["my_half"]["title"] == "Covering up"  # different halves
    assert a["buddy_half"]["title"] == b["my_half"]["title"] and b["buddy_half"]["title"] == a["my_half"]["title"]
    assert (await client.post(_d(asha, "/send"), headers=D, json=PICKS)).json()["error"] == "READ_FIRST"
    await client.post(_d(asha, "/ready"), headers=D)
    a = await _state(client, D, asha)
    assert a["phase"] == "make" and a["menu"]["levels"] == ["Easy", "Medium", "Tricky"] and len(a["previews"]) == 27
    assert "fence" in a["previews"][0].lower() and "photo frame" in a["previews"][1].lower()  # the starter's menu is about the way round (index = level*9 + pick*3 + story)
    assert (await _state(client, D, ben))["buddy_step"] == "making"
    await client.post(_d(asha, "/send"), headers=D, json=PICKS)
    assert (await client.post(_d(asha, "/send"), headers=D, json=PICKS)).json()["error"] == "ALREADY_SENT"
    assert (await _state(client, D, asha))["phase"] == "waiting_challenge"  # sent: waiting for the buddy to make theirs
    await client.post(_d(ben, "/ready"), headers=D)
    b = await _state(client, D, ben)
    assert b["phase"] == "make" and "tiles" in b["previews"][0].lower() and "chocolate" in b["previews"][1].lower()  # the guest's menu is about covering up
    await client.post(_d(ben, "/send"), headers=D, json=PICKS)

    a, b = await _state(client, D, asha), await _state(client, D, ben)
    assert a["phase"] == b["phase"] == "answer"
    assert "fence" in b["order"]["text"].lower()  # the guest answers the starter's challenge (the way round)
    assert "tiles" in a["order"]["text"].lower()  # and the starter answers the guest's (covering up)
    assert b["cheer"] == "You can do it!" and a["cheer"] == "You can do it!"
    for v in (a, b):
        assert "answer" not in json.dumps(v["order"]) and v["order"]["options"] is None
    # the order is an ordinary Market Day question owned by the child who answers it, outside the stall's own day
    rows = (await db.execute(select(MarketOrder).where(MarketOrder.child_id.in_([uuid.UUID(asha["id"]), uuid.UUID(ben["id"])]), MarketOrder.duel_id.is_not(None)))).scalars().all()
    assert sorted(str(r.child_id) for r in rows) == sorted([asha["id"], ben["id"]]) and all(r.stall == "Buddy Challenge" for r in rows)
    market = (await client.get(market_u(asha, "/stall"), headers=D))
    if market.status_code == 200:
        assert all(o.get("stall") != "Buddy Challenge" for o in market.json().get("orders", []) if isinstance(o, dict))


async def test_the_pair_finish_only_when_both_have_answered_and_never_see_each_others_result(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _running(client, db)
    await _both_sent(client, D, asha, ben)
    a, b = await _state(client, D, asha), await _state(client, D, ben)
    # Ben gets his wrong three times: the way through is shown. Asha sees nothing of that.
    before = json.dumps(await _state(client, D, asha), sort_keys=True)
    for _ in range(3):
        r = await client.post(market_u(ben, f"/order/{b['order']['id']}/answer"), headers=D, json={"answer": "9999"})
    assert r.json()["done"] and r.json()["revealed"]
    after = await _state(client, D, asha)
    assert after["phase"] == "answer" and after["buddy_step"] == "done"  # Ben has finished his; that is all Asha can tell
    assert json.dumps({k: v for k, v in after.items() if k != "buddy_step"}, sort_keys=True) == json.dumps({k: v for k, v in json.loads(before).items() if k != "buddy_step"}, sort_keys=True)
    bs = await _state(client, D, ben)
    assert bs["phase"] == "waiting_buddy" and bs["status"] == "running"  # Ben waits: the pair is not done
    truth = await _truth(db, a["order"]["id"])
    r = await client.post(market_u(asha, f"/order/{a['order']['id']}/answer"), headers=D, json={"answer": truth.answer})
    assert r.json()["correct"]
    a2, b2 = await _state(client, D, asha), await _state(client, D, ben)
    assert a2["status"] == b2["status"] == "finished" and a2["phase"] == "finished"
    assert a2["stickers"] == ["rectangles"] == b2["stickers"]  # a shared sticker, whoever got what right
    for v in (a2, b2):
        blob = json.dumps(v)
        assert "Ben" not in blob and "Asha" not in blob and "score" not in blob and "correct" not in blob
    # one is not allowed to start another challenge on top of the first until it is over; once it is, a new one is fine
    assert (await client.post(_d(asha, "/start"), headers=D, json={"buddy_id": pair, "concept": "shares"})).status_code == 200


async def test_only_menu_picks_are_taken_never_text(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _running(client, db)
    await client.post(_d(asha, "/ready"), headers=D)
    for bad in ({"level": 3, "pick": 0, "story": 0}, {"level": 0, "pick": -1, "story": 0}, {"level": 0, "pick": 0, "story": 9}, {"level": 0, "pick": 0, "story": 0, "cheer": 7},
                {"level": "hard", "pick": 0, "story": 0}, {"level": 0, "pick": 0, "story": 0, "message": "hi, what is your name?"}):
        r = await client.post(_d(asha, "/send"), headers=D, json=bad)
        assert r.status_code == 422, bad
    row = (await db.execute(select(Duel).where(Duel.buddy_id == uuid.UUID(pair)))).scalars().first()
    assert row.starter_challenge is None
    assert not (await db.execute(select(MarketOrder).where(MarketOrder.duel_id == row.id))).scalars().all()
    assert duel_content.clean({"level": 1, "pick": 2, "story": 0, "cheer": 0, "x": "hello"}) == {"level": 1, "pick": 2, "story": 0, "cheer": 0}


async def test_every_template_makes_an_exact_whole_number_answer_with_hints(client: AsyncClient, db: AsyncSession):
    for c in duel_content.CONCEPTS:
        for half in (0, 1):
            for lv in range(3):
                for pk in range(3):
                    for st in range(3):
                        g = duel_content.build(c.key, half, {"level": lv, "pick": pk, "story": st})
                        assert isinstance(g["answer"], int) and g["answer"] > 0, (c.key, half, lv, pk, st)
                        assert g["hint1"] and g["hint2"] and g["explain"] and "your buddy" in g["text"].lower()
                        assert len(g["text"]) < 300 and len(g["explain"]) < 400 and len(g["hint1"]) < 300 and len(g["hint2"]) < 300
    # a sample worked by hand
    assert duel_content.build("rectangles", 0, {"level": 0, "pick": 0, "story": 0})["answer"] == 14  # 4 x 3: 2 * (4 + 3)
    assert duel_content.build("rectangles", 1, {"level": 0, "pick": 0, "story": 0})["answer"] == 12
    assert duel_content.build("shares", 1, {"level": 2, "pick": 0, "story": 0})["answer"] == 9  # 3/4 of 12
    assert duel_content.build("shop", 1, {"level": 2, "pick": 1, "story": 0})["answer"] == 53  # 200 - 147


async def test_an_invitation_nobody_takes_fades_and_either_child_can_stop_it(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _buddies(client, db)
    await client.post(_d(asha, "/start"), headers=D, json={"buddy_id": pair, "concept": "shop"})
    assert (await client.post(_d(asha, "/start"), headers=D, json={"buddy_id": pair, "concept": "shop"})).json()["error"] == "DUEL_BUSY"
    assert (await client.post(_d(asha, "/join"), headers=D)).json()["error"] == "OWN_DUEL"
    inv = await _state(client, D, ben)
    assert inv["status"] == "lobby" and inv["phase"] == "invited" and inv["concept"]["key"] == "shop"
    await db.execute(update(Duel).where(Duel.buddy_id == uuid.UUID(pair)).values(created_at=ds._now() - timedelta(seconds=ds.LOBBY_SEC + 60)))
    await db.commit()
    assert (await _state(client, D, ben))["status"] == "none"
    await client.post(_d(ben, "/start"), headers=D, json={"buddy_id": pair, "concept": "shares"})
    assert (await client.post(_d(asha, "/cancel"), headers=D)).json()["status"] == "none"
    assert (await _state(client, D, ben))["status"] == "none"


async def test_a_running_challenge_that_is_never_finished_fades_after_two_days(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _running(client, db)
    await db.execute(update(Duel).where(Duel.buddy_id == uuid.UUID(pair)).values(started_at=ds._now() - timedelta(seconds=ds.RUN_SEC + 60)))
    await db.commit()
    assert (await _state(client, D, asha))["status"] == "none"


async def test_ending_the_pair_ends_the_challenge(client: AsyncClient, db: AsyncSession):
    P, D, asha, ben, pair = await _running(client, db)
    r = await client.delete(f"{V1}/buddies/{pair}", headers=P)
    assert r.status_code in (200, 204)
    assert (await _state(client, D, asha))["status"] == "none"
    assert (await _state(client, D, ben))["status"] == "none"
