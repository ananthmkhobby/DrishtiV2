"""Delivery jobs: an order arrives, is collected at one place and handed over at another, with something real-life on the way."""
import json
import random
import re
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs import content, engine, templates
from app.models.child import Child
from app.models.market import DeliveryJob, MarketOrder
from app.services import friends_cast, town
from tests.test_family import V1
from tests.test_market import _stall, _truth, _u as market_u
from tests.test_neighbourhood import _env  # noqa: F401  (an autouse fixture: real auth)

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _deliveries_only(monkeypatch):
    """These tests are about deliveries: offers are not missions here (test_missions.py covers those)."""
    monkeypatch.setattr(engine, "MISSION_CHANCE", (0.0, 0.0))


def _j(kid, path=""):
    return f"{V1}/kid/children/{kid['id']}/jobs{path}"


async def _offer(client, D, kid):
    return (await client.post(_j(kid, "/offer"), headers=D)).json()


async def _accept(client, D, kid):
    s = await _offer(client, D, kid)
    return (await client.post(_j(kid, f"/{s['offer']['id']}/accept"), headers=D)).json()["active"]


async def _reach(client, D, kid, job, i):
    return (await client.post(_j(kid, f"/{job['id']}/reach"), headers=D, json={"stage": i})).json()


async def _job_row(db, job_id) -> DeliveryJob:
    db.expire_all()
    j = await db.get(DeliveryJob, uuid.UUID(job_id))
    db.expunge(j)
    return j


async def _right_answer(db, job_id, stage) -> str:
    j = await _job_row(db, job_id)
    return (await _truth(db, j.stages[stage]["order_id"])).answer


async def _best_choice(db, job_id) -> int:
    j = await _job_row(db, job_id)
    sit = content.SITUATION_BY_ID[j.stages[1]["situation"]]
    return next(i for i, o in enumerate(engine._shuffled(sit, j.seed)) if o.score == 2)


async def _play_through(client, db, D, kid, *, event_choice=None):
    job = await _accept(client, D, kid)
    await _reach(client, D, kid, job, 0)
    await client.post(market_u(kid, f"/order/{(await _job_row(db, job['id'])).stages[0]['order_id']}/answer"), headers=D, json={"answer": await _right_answer(db, job["id"], 0)})
    await _reach(client, D, kid, job, 1)
    pick = await _best_choice(db, job["id"]) if event_choice is None else event_choice
    await client.post(_j(kid, f"/{job['id']}/event"), headers=D, json={"stage": 1, "choice": pick})
    await _reach(client, D, kid, job, 2)
    await client.post(market_u(kid, f"/order/{(await _job_row(db, job['id'])).stages[2]['order_id']}/answer"), headers=D, json={"answer": await _right_answer(db, job["id"], 2)})
    return job


# ─── planning (no database) ─────────────────────────────────────────────────

def test_a_higher_level_means_a_longer_walk():
    t = templates.BY_KEY["sweets"]
    mean = {lvl: sum(engine._length(*engine.pick_places(t, 5, random.Random(s), lvl)) for s in range(300)) / 300 for lvl in (1, 2, 3)}
    assert mean[1] < mean[2] < mean[3]


def test_the_same_kind_of_job_never_comes_twice_in_a_row_and_what_a_child_likes_is_more_likely():
    assert all(engine.pick_template([], random.Random(s), "sports").key != "sports" for s in range(100))
    counts = {"sports": 0, "other": 0}
    for s in range(600):
        counts["sports" if engine.pick_template(["cricket"], random.Random(s), None).key == "sports" else "other"] += 1
    base = sum(1 for s in range(600) if engine.pick_template([], random.Random(s), None).key == "sports")
    assert counts["sports"] > base * 1.5 and counts["sports"] < 600  # likelier, never certain


def test_every_kind_of_job_makes_well_formed_questions_for_every_age_and_seed():
    """Fuzz: nine kinds of job, every grade, hundreds of seeds. No crash, answers that can be checked, choices with exactly one right answer."""
    from app.jobs.engine import build_orders, plan_stages

    for grade in ("1", "3", "5", "8"):
        child = Child(id=uuid.uuid4(), parent_id=uuid.uuid4(), name="A", grade=grade, avatar="fox", interests=["cricket"])
        for s in range(60):
            for t in templates.TEMPLATES:
                rng = random.Random(s * 7 + 1)
                pickup, drop = engine.pick_places(t, int(grade), rng, 1 + s % 3)
                job = DeliveryJob(id=uuid.uuid4(), child_id=child.id, day=engine.adv.today(), template=t.key, status="active", item=rng.choice(t.items)[0], seed=s, stages=plan_stages(pickup, drop, "rain"))
                maths, door = build_orders(child, job, {}, 0)
                assert maths.subject == "maths" and maths.options is None and Decimal(maths.answer) == Decimal(maths.answer).to_integral_value()
                assert door.subject in ("science", "life") and door.options and len(set(door.options)) == 3 and 0 <= int(door.answer) < 3
                for o in (maths, door):
                    assert o.text and o.hint1 and o.hint2 and o.explain and len(o.text) <= 600 and len(o.stall) <= 40 and len(o.customer) <= 40
    assert all(t.topics for t in templates.TEMPLATES)


def test_questions_and_situations_are_complete_and_kind():
    for q in content.QUESTIONS:
        assert len({q.right, *q.wrong}) == 3 and q.hint1 and q.hint2 and q.explain and q.bands
    used = {topic for t in templates.TEMPLATES for topic in t.topics}
    assert {q.topic for q in content.QUESTIONS} <= used  # every question can actually be asked by some kind of job
    for s in content.SITUATIONS:
        assert sorted(o.score for o in s.options) == [0, 1, 2] and s.lesson and all(o.feedback for o in s.options)
        assert not re.search(r"stupid|silly|dumb|idiot|bad child", " ".join(o.feedback for o in s.options).lower())


def test_the_order_of_choices_is_the_same_whichever_server_asks():
    sit = content.SITUATION_BY_ID["red_signal"]
    assert [o.text for o in engine._shuffled(sit, 12345)] == [o.text for o in engine._shuffled(sit, 12345)]
    assert len({tuple(o.text for o in engine._shuffled(sit, s)) for s in range(30)}) > 1  # but it does vary between jobs


# ─── a job through the API ──────────────────────────────────────────────────

async def test_an_order_arrives_as_a_notification_and_says_where_but_asks_nothing_yet(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    s = (await client.get(_j(kid), headers=D)).json()
    assert s["offer"] is None and s["active"] is None and s["can_offer"] and s["today"] == {"delivered": 0, "tips": 0, "cap": engine.DAILY_CAP}
    s = await _offer(client, D, kid)
    o = s["offer"]
    assert o["status"] == "offered" and o["title"] and o["item"] and len(o["stages"]) == 3 and o["steps"] > 0 and o["tips_up_to"] >= 8
    pick, drop = o["stages"][0]["place"], o["stages"][2]["place"]
    assert pick["id"] in town.BY_ID and pick["id"] != drop["id"] and pick["street_name"] and drop["street_name"]
    assert o["challenge"] is None and o["situation"] is None and s["active"] is None and s["can_offer"] is False
    assert (await _offer(client, D, kid))["offer"]["id"] == o["id"]  # asking again returns the same notification
    assert o["route"][0] == [pytest.approx(town.door(pick["id"])[0], abs=0.01), pytest.approx(town.door(pick["id"])[1], abs=0.01)]


async def test_an_offer_can_be_declined_for_free_and_a_new_one_comes(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    o = (await _offer(client, D, kid))["offer"]
    s = (await client.post(_j(kid, f"/{o['id']}/decline"), headers=D)).json()
    assert s["offer"] is None and s["can_offer"] and s["today"]["delivered"] == 0
    assert (await _offer(client, D, kid))["offer"]["id"] != o["id"]
    assert (await client.post(_j(kid, f"/{o['id']}/accept"), headers=D)).status_code == 409  # the declined one is gone


async def test_nothing_is_asked_until_the_child_is_at_the_place(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    job = await _accept(client, D, kid)
    assert job["status"] == "active" and job["current"] == 0 and job["challenge"] is None
    order_id = (await _job_row(db, job["id"])).stages[0]["order_id"]
    truth = await _truth(db, order_id)
    for call in (client.post(market_u(kid, f"/order/{order_id}/answer"), headers=D, json={"answer": truth.answer}), client.post(market_u(kid, f"/order/{order_id}/hint"), headers=D)):
        r = await call
        assert r.status_code == 409 and r.json()["error"] == "NOT_THERE_YET" and job["stages"][0]["place"]["name"] in r.json()["message"]
    assert truth.text not in json.dumps((await client.get(_j(kid), headers=D)).json())
    early = await _reach(client, D, kid, job, 2)  # reaching a stage that is not next unlocks nothing
    assert early["active"]["challenge"] is None and early["active"]["current"] == 0


async def test_the_whole_job_collect_then_something_on_the_way_then_hand_over(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    job = await _accept(client, D, kid)
    # 1. at the shop: maths about the order, at the child's own level
    s = await _reach(client, D, kid, job, 0)
    c = s["active"]["challenge"]
    assert c["subject"] == "maths" and c["options"] is None and "Check the order" in c["text"] and s["active"]["stages"][0]["reached"]
    order0 = (await _job_row(db, job["id"])).stages[0]["order_id"]
    r = (await client.post(market_u(kid, f"/order/{order0}/answer"), headers=D, json={"answer": await _right_answer(db, job["id"], 0)})).json()
    assert r["correct"] and r["done"]
    s = (await client.get(_j(kid), headers=D)).json()
    assert s["active"]["current"] == 1 and s["active"]["stages"][0]["done"] and s["active"]["challenge"] is None
    # 2. on the way: a real-life moment, never a dead end
    assert s["active"]["situation"] is None
    s = await _reach(client, D, kid, job, 1)
    sit = s["active"]["situation"]
    assert sit["title"] and sit["scene"] and len(sit["options"]) == 3
    best = await _best_choice(db, job["id"])
    fb = (await client.post(_j(kid, f"/{job['id']}/event"), headers=D, json={"stage": 1, "choice": best})).json()
    assert fb["score"] == 2 and fb["message"] and fb["lesson"] and fb["best"] == sit["options"][best] and fb["state"]["active"]["current"] == 2
    # 3. at the door: science or a life skill about what is being carried
    s = await _reach(client, D, kid, job, 2)
    d = s["active"]["challenge"]
    assert d["subject"] in ("science", "life") and len(d["options"]) == 3 and d["unit"] is None
    order2 = (await _job_row(db, job["id"])).stages[2]["order_id"]
    r = (await client.post(market_u(kid, f"/order/{order2}/answer"), headers=D, json={"answer": await _right_answer(db, job["id"], 2)})).json()
    assert r["correct"] and r["done"] and r["tip"] == 3
    done = (await client.get(_j(kid), headers=D)).json()
    assert done["active"] is None and done["today"]["delivered"] == 1 and done["today"]["tips"] >= 3 + 3 + 2 + 1  # both answers right first time, the best choice, and the job itself
    j = await _job_row(db, job["id"])
    assert j.status == "delivered" and j.tip == done["today"]["tips"] and j.finished_at is not None


async def test_the_choices_at_the_door_are_answered_by_position_and_wrong_ones_get_a_hint(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    job = await _accept(client, D, kid)
    await _reach(client, D, kid, job, 0)
    o0 = (await _job_row(db, job["id"])).stages[0]["order_id"]
    await client.post(market_u(kid, f"/order/{o0}/skip"), headers=D)  # skipping the maths costs nothing and the job goes on
    await _reach(client, D, kid, job, 1)
    await client.post(_j(kid, f"/{job['id']}/event"), headers=D, json={"stage": 1, "choice": 0})
    await _reach(client, D, kid, job, 2)
    o2 = (await _job_row(db, job["id"])).stages[2]["order_id"]
    truth = await _truth(db, o2)
    wrong = str((int(truth.answer) + 1) % 3)
    r = (await client.post(market_u(kid, f"/order/{o2}/answer"), headers=D, json={"answer": wrong})).json()
    assert r["correct"] is False and r["done"] is False and r["hint"] == truth.hint1
    assert not re.search(r"grown|parent|adult|mum|dad|teacher", json.dumps(r).lower())
    ok = (await client.post(market_u(kid, f"/order/{o2}/answer"), headers=D, json={"answer": truth.answer})).json()
    assert ok["correct"] and ok["tip"] == 2  # one wrong first


async def test_every_choice_in_a_situation_gets_kind_feedback_and_none_ends_the_job(client: AsyncClient, db: AsyncSession):
    for choice in (0, 1, 2):
        mum, P, D, kid = await _stall(client, db)
        job = await _accept(client, D, kid)
        await _reach(client, D, kid, job, 0)
        await client.post(market_u(kid, f"/order/{(await _job_row(db, job['id'])).stages[0]['order_id']}/skip"), headers=D)
        await _reach(client, D, kid, job, 1)
        fb = (await client.post(_j(kid, f"/{job['id']}/event"), headers=D, json={"stage": 1, "choice": choice})).json()
        assert fb["message"] and fb["lesson"] and fb["best"] and fb["score"] in (0, 1, 2)
        assert fb["state"]["active"]["status"] == "active" and fb["state"]["active"]["current"] == 2  # the job carries on
        assert (await client.post(_j(kid, f"/{job['id']}/event"), headers=D, json={"stage": 1, "choice": 0})).status_code == 409  # once only


async def test_a_situation_cannot_be_answered_early_or_with_a_choice_that_does_not_exist(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    job = await _accept(client, D, kid)
    early = await client.post(_j(kid, f"/{job['id']}/event"), headers=D, json={"stage": 1, "choice": 0})
    assert early.status_code == 409 and early.json()["error"] == "NOT_NOW"
    await _reach(client, D, kid, job, 0)
    await client.post(market_u(kid, f"/order/{(await _job_row(db, job['id'])).stages[0]['order_id']}/skip"), headers=D)
    await _reach(client, D, kid, job, 1)
    assert (await client.post(_j(kid, f"/{job['id']}/event"), headers=D, json={"stage": 1, "choice": 7})).json()["error"] == "BAD_CHOICE"
    assert (await client.post(_j(kid, f"/{job['id']}/event"), headers=D, json={"stage": 0, "choice": 0})).status_code == 409  # stage 0 is not an event


async def test_a_better_choice_on_the_way_earns_more_for_the_job(client: AsyncClient, db: AsyncSession):
    earned = []
    for choice in ("best", "worst"):
        mum, P, D, kid = await _stall(client, db)
        job = await _accept(client, D, kid)
        j = await _job_row(db, job["id"])
        sit = content.SITUATION_BY_ID[j.stages[1]["situation"]]
        opts = engine._shuffled(sit, j.seed)
        pick = next(i for i, o in enumerate(opts) if o.score == (2 if choice == "best" else 0))
        await _reach(client, D, kid, job, 0)
        await client.post(market_u(kid, f"/order/{j.stages[0]['order_id']}/answer"), headers=D, json={"answer": await _right_answer(db, job["id"], 0)})
        await _reach(client, D, kid, job, 1)
        await client.post(_j(kid, f"/{job['id']}/event"), headers=D, json={"stage": 1, "choice": pick})
        await _reach(client, D, kid, job, 2)
        await client.post(market_u(kid, f"/order/{j.stages[2]['order_id']}/answer"), headers=D, json={"answer": await _right_answer(db, job["id"], 2)})
        total = (await client.get(_j(kid), headers=D)).json()["today"]["tips"]
        pickup, drop = town.BY_ID.get(j.stages[0]["place"]), town.BY_ID.get(j.stages[2]["place"])
        far = 0 if pickup and drop and pickup.street == drop.street else 1
        earned.append(total - far)  # the street-crossing bonus depends on which shops were drawn, not on the child's choice
    assert earned[0] - earned[1] == 2  # the best choice earns 2 and the worst earns 0: nothing else differs


async def test_a_job_can_be_given_up_for_free(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    job = await _accept(client, D, kid)
    s = (await client.post(_j(kid, f"/{job['id']}/abandon"), headers=D)).json()
    assert s["active"] is None and s["can_offer"] and s["today"]["delivered"] == 0
    assert (await db.execute(select(func.count()).select_from(MarketOrder).where(MarketOrder.job_id == uuid.UUID(job["id"]), MarketOrder.status == "open"))).scalar_one() == 0
    assert (await _job_row(db, job["id"])).status == "abandoned"
    assert (await client.post(_j(kid, f"/{job['id']}/abandon"), headers=D)).status_code == 409


async def test_an_offer_nobody_answers_expires(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    o = (await _offer(client, D, kid))["offer"]
    await db.execute(update(DeliveryJob).where(DeliveryJob.id == uuid.UUID(o["id"])).values(created_at=engine._now() - timedelta(seconds=engine.OFFER_TTL_SEC + 30)))
    await db.commit()
    r = await client.post(_j(kid, f"/{o['id']}/accept"), headers=D)
    assert r.status_code == 409 and r.json()["error"] == "OFFER_EXPIRED"
    s = (await client.get(_j(kid), headers=D)).json()
    assert s["offer"] is None and s["can_offer"]


async def test_a_day_has_a_limited_number_of_jobs_and_the_message_is_kind(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    for _ in range(engine.DAILY_CAP):
        job = await _accept(client, D, kid)
        await client.post(_j(kid, f"/{job['id']}/abandon"), headers=D)
    s = (await client.get(_j(kid), headers=D)).json()
    assert s["can_offer"] is False
    r = await client.post(_j(kid, "/offer"), headers=D)
    assert r.status_code == 409 and r.json()["error"] == "JOBS_DONE" and "tomorrow" in r.json()["message"].lower()


async def test_declined_offers_do_not_use_up_the_day(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    for _ in range(engine.DAILY_CAP + 3):
        o = (await _offer(client, D, kid))["offer"]
        await client.post(_j(kid, f"/{o['id']}/decline"), headers=D)
    assert (await client.get(_j(kid), headers=D)).json()["can_offer"] is True


async def test_a_double_tap_makes_one_offer_not_two(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _stall(client, db)
    first = (await _offer(client, D, kid))["offer"]
    real, calls = engine._open_job, {"n": 0}

    async def blind_once(db_, child_id):  # the second tap reads a moment too early and does not see the first
        calls["n"] += 1
        return None if calls["n"] == 1 else await real(db_, child_id)

    monkeypatch.setattr(engine, "_open_job", blind_once)
    r = await client.post(_j(kid, "/offer"), headers=D)
    monkeypatch.undo()
    assert r.status_code == 200 and r.json()["offer"]["id"] == first["id"]
    assert (await db.execute(select(func.count()).select_from(DeliveryJob).where(DeliveryJob.child_id == uuid.UUID(kid["id"]), DeliveryJob.status == "offered"))).scalar_one() == 1


async def test_another_childs_job_cannot_be_touched_and_the_stall_and_showdown_are_not_disturbed(client: AsyncClient, db: AsyncSession):
    from tests.test_family import H

    mum, P, D, kid = await _stall(client, db)
    ben = (await client.post(f"{V1}/children", headers=P, json={"name": "Ben", "grade": "3"})).json()
    await client.post(f"{V1}/children/{ben['id']}/consent", headers=P, json={"agree": True})
    ben_offer = (await _offer(client, D, ben))["offer"]["id"]
    for path in ("accept", "decline"):
        assert (await client.post(_j(kid, f"/{ben_offer}/{path}"), headers=D)).status_code == 404  # Asha's door, Ben's job
    solo = (await client.get(market_u(kid), headers=D)).json()
    job = await _accept(client, D, kid)
    await _reach(client, D, kid, job, 0)
    await client.post(market_u(kid, f"/order/{(await _job_row(db, job['id'])).stages[0]['order_id']}/answer"), headers=D, json={"answer": await _right_answer(db, job["id"], 0)})
    after = (await client.get(market_u(kid), headers=D)).json()
    assert after["order"]["id"] == solo["order"]["id"] and after["today"]["done"] == 0 and after["today"]["served"] == 0  # the stall's own customer is still waiting


async def test_jobs_need_the_parents_yes_like_the_rest_of_the_street(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db, consent=False)
    for method, path in (("get", ""), ("post", "/offer")):
        r = await getattr(client, method)(_j(kid, path), headers=D)
        assert r.status_code in (403, 409) and r.json()["error"] == "CONSENT_REQUIRED"
    assert (await db.execute(select(func.count()).select_from(DeliveryJob).where(DeliveryJob.child_id == uuid.UUID(kid["id"])))).scalar_one() == 0


async def test_a_delivery_feeds_the_same_maths_mastery_as_the_stall_and_science_does_not_disturb_it(client: AsyncClient, db: AsyncSession):
    from app.models.adventure import ChildSkill

    mum, P, D, kid = await _stall(client, db)
    await _play_through(client, db, D, kid)
    rows = (await db.execute(select(ChildSkill).where(ChildSkill.child_id == uuid.UUID(kid["id"])))).scalars().all()
    assert len(rows) == 1 and rows[0].strand == "maths" and rows[0].observations == 1  # the pickup's maths counted; the door's science is not a maths skill


async def test_the_street_fair_meter_counts_job_answers_too(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    school = f"JOB-{uuid.uuid4().hex[:6]}".upper()
    await client.patch(f"{V1}/children/{kid['id']}", headers=P, json={"school_code": school, "multiplayer_ok": True})
    await _play_through(client, db, D, kid)
    assert (await client.get(market_u(kid), headers=D)).json()["team"]["served"] == 2


async def test_the_world_carries_the_town_so_the_street_is_drawn_from_one_definition(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    w = (await client.get(f"{V1}/kid/children/{kid['id']}/neighbourhood", headers=D)).json()
    assert w["town"] == town.payload() and len(w["town"]["streets"]) == 6 and len(w["town"]["places"]) == len(town.PLACES)


def test_a_question_at_the_door_is_about_what_is_actually_being_carried():
    """Found by reading a real job: the item was 'vadas' and the question asked about samosas. No placeholder is left over, and no other goods are named."""
    from app.jobs.engine import build_orders, plan_stages

    generic = {"of", "bags", "packets", "strips", "bottles", "trays", "cups", "sacks", "boxes", "bunches", "fruit", "juices", "ice", "creams", "flower", "milk", "fish", "books", "picture", "comic"}
    words = {w for t in templates.TEMPLATES for plural, _ in t.items for w in plural.lower().split()} - generic
    child = Child(id=uuid.uuid4(), parent_id=uuid.uuid4(), name="A", grade="5", avatar="fox", interests=[])
    for t in templates.TEMPLATES:
        for plural, _ in t.items:
            for seed in range(25):
                rng = random.Random(seed)
                pickup, drop = engine.pick_places(t, 5, rng, 2)
                job = DeliveryJob(id=uuid.uuid4(), child_id=child.id, day=engine.adv.today(), template=t.key, status="active", item=plural, seed=seed, stages=plan_stages(pickup, drop, "rain"))
                maths, door = build_orders(child, job, {}, 0)
                for o in (maths, door):
                    assert "{" not in o.text and "}" not in o.text, o.text
                    for w in words:
                        if re.search(rf"\b{re.escape(w)}\b", o.text.lower()):
                            assert re.search(rf"\b{re.escape(w)}\b", plural.lower()), (t.key, plural, w, o.text)
                assert not (t.key == "groceries" and door.subject == "science" and "egg" in door.text.lower())


def test_eggs_only_come_up_when_eggs_are_carried():
    t = templates.BY_KEY["dairy"]
    for seed in range(200):
        assert templates.topic_for(t, "packets of milk", random.Random(seed)) != "fragile"
    assert any(templates.topic_for(t, "trays of eggs", random.Random(s)) == "fragile" for s in range(200))
