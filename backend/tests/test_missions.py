"""Missions: knowledge quests built on the job engine. The content is checked as hard as the code: every puzzle has exactly one right answer."""
import json
import random
import re
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs import challenges as ch
from app.jobs import engine, missions
from app.models.learner import LearningEvent
from app.models.market import DeliveryJob, MarketOrder
from app.services import friends_cast, skills, town
from tests.test_family import V1
from tests.test_market import _stall, _truth, _u as market_u
from tests.test_neighbourhood import _env  # noqa: F401  (an autouse fixture: real auth)

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _only_missions(monkeypatch):
    monkeypatch.setattr(engine, "MISSION_CHANCE", (1.0, 1.0))


def _j(kid, path=""):
    return f"{V1}/kid/children/{kid['id']}/jobs{path}"


# ─── the content, checked (no database) ─────────────────────────────────────

def _numbers(text):
    return [int(x) for x in re.findall(r"-?\d+", text.replace(",", ""))]


@pytest.mark.parametrize("m", missions.MISSIONS, ids=lambda m: m.key)
def test_every_mission_plans_well_for_every_age_it_is_meant_for(m):
    for band in m.bands:
        for seed in range(60):
            for level in (1, 2, 3):
                stages = missions.plan(m, random.Random(seed * 7 + level), band, level)
                assert len(stages) == len(m.stops) and [s["i"] for s in stages] == list(range(len(m.stops)))
                for stop, s in zip(m.stops, stages):
                    assert s["label"] and "{" not in s["label"] and len(s["label"]) <= 80
                    if s["type"] == "visit":
                        kind = "friend" if s["place"].startswith("friend:") else town.BY_ID[s["place"]].kind
                        assert kind in stop.kinds or stop.same_as is not None
                        if stop.same_as is not None:
                            assert s["place"] == stages[stop.same_as]["place"]  # an errand pair stays at one shop
                    else:
                        assert s["type"] == "spot" and {"x", "z", "name"} <= set(s["at"])
                    c = s["ch"]
                    assert c["text"] and len(c["text"]) <= 600 and "{" not in c["text"] and "None" not in c["text"]
                    assert c["hint1"] and len(c["hint1"]) <= 300 and c["hint2"] and len(c["hint2"]) <= 300 and c["explain"] and len(c["explain"]) <= 400
                    assert c["subject"] in ("maths", "science", "life") and c["level"] in (1, 2, 3)
                    if c["options"]:
                        assert 3 <= len(c["options"]) <= 5 and len(set(c["options"])) == len(c["options"]) and 0 <= int(c["answer"]) < len(c["options"])
                    else:
                        assert int(c["answer"]) == float(c["answer"]) and "none" not in c["text"].lower()


def test_missions_ask_for_a_real_use_not_just_a_fact():
    """The lemon mission is the model: the science is why you went to that shop and asked for that thing."""
    m = missions.BY_KEY["lemon-pot"]
    stages = missions.plan(m, random.Random(1), "middle", 2)
    first = stages[0]["ch"]
    assert "lemon" in first["options"][int(first["answer"])].lower() and "acid" in first["hint2"].lower() and "acid" in first["explain"].lower()
    assert "lemon" in stages[1]["ch"]["text"].lower()  # the bill is for the lemons
    assert "apple" in stages[-1]["ch"]["text"].lower() and "acid" in stages[-1]["ch"]["explain"].lower()  # and the same idea comes back in another everyday use
    assert [s["type"] for s in stages] == ["visit", "visit", "spot", "visit"] and stages[0]["place"] == stages[1]["place"]


def test_every_age_has_missions_and_the_youngest_get_gentler_ones():
    for band in skills.BANDS:
        assert len(missions.eligible(band)) >= 3, band
    assert "lemon-pot" not in {m.key for m in missions.eligible("young")} and "plant-thirst" in {m.key for m in missions.eligible("young")}


@pytest.mark.parametrize("level", [1, 2, 3])
def test_a_number_pattern_has_one_rule_and_the_answer_follows_it(level):
    for seed in range(300):
        c = ch.sequence(random.Random(seed), level)
        terms = _numbers(c.text.split("go:")[1])
        assert len(terms) == 4
        diffs = [b - a for a, b in zip(terms, terms[1:])]
        guesses = set()
        if len(set(diffs)) == 1:
            guesses.add(terms[-1] + diffs[0])  # the same step
        if all(a and b % a == 0 for a, b in zip(terms, terms[1:])) and len({b // a for a, b in zip(terms, terms[1:])}) == 1:
            guesses.add(terms[-1] * (terms[1] // terms[0]))  # the same multiplier
        if diffs[0] == diffs[2] and diffs[0] != diffs[1]:
            guesses.add(terms[-1] + diffs[1])  # two steps taking turns
        if diffs[2] - diffs[1] == diffs[1] - diffs[0]:
            guesses.add(terms[-1] + diffs[2] + (diffs[1] - diffs[0]))  # steps that grow by the same amount
        assert guesses == {int(c.answer)}, (c.text, guesses, c.answer)  # exactly one reading of the pattern, and it is the answer


@pytest.mark.parametrize("level", [1, 2, 3])
def test_a_weight_puzzle_adds_up(level):
    for seed in range(200):
        c = ch.balance(random.Random(seed), level)
        n = _numbers(c.text)
        if level == 1:
            k, total = n[0], n[1]
            assert int(c.answer) * k == total
        elif level == 2:
            a, b, orange = n[0], n[1], n[2]
            assert int(c.answer) * a == b * orange and int(c.answer) > 0
        else:
            m, w, orange = n[1], n[3], n[4]
            assert int(c.answer) == orange * m * w


def _phrases(option: str) -> set[str]:
    shirt, holding, cap, glasses = (x.strip() for x in option.split(" ", 1)[1].split(","))
    return {shirt, holding, "wearing a cap" if cap == "with cap" else "not wearing a cap", "wearing glasses" if glasses == "with glasses" else "not wearing glasses"}


@pytest.mark.parametrize("level", [1, 2, 3])
def test_exactly_one_person_fits_every_clue_so_the_puzzle_has_one_answer(level):
    for seed in range(300):
        c = ch.identify(random.Random(seed), level)
        clues = re.search(r"customer who is (.*?)\. (?:Three|Four|Five)", c.text).group(1).split(" and ")
        fits = [i for i, o in enumerate(c.options) if all(cl in _phrases(o) for cl in clues)]
        assert fits == [int(c.answer)], (c.text, c.options, fits)
        assert len(c.options) == {1: 3, 2: 4, 3: 5}[level] and len(set(c.options)) == len(c.options)


def test_harder_identification_needs_more_clues_and_more_people():
    sizes = {lv: (len(ch.identify(random.Random(2), lv).options), len(re.search(r"customer who is (.*?)\. ", ch.identify(random.Random(2), lv).text).group(1).split(" and "))) for lv in (1, 2, 3)}
    assert sizes[1][0] < sizes[2][0] < sizes[3][0] and sizes[1][1] < sizes[2][1] < sizes[3][1]


def test_reading_a_street_sign_has_one_right_option():
    for st in town.CROSS_STREETS:
        for seed in range(40):
            c = ch.street_name(random.Random(seed), st)
            assert len(set(c.options)) == 3 and c.options[int(c.answer)] == st.name


def test_counting_side_streets_matches_the_town():
    pairs = 0
    for a in town.PLACES:
        for b in town.PLACES:
            c = ch.count_streets(a.id, b.id)
            if c is None:
                continue
            lo, hi = sorted((town.CROSS_BY_ID[a.street].x, town.CROSS_BY_ID[b.street].x))
            assert int(c.answer) == len([s for s in town.CROSS_STREETS if lo + 0.5 < s.x < hi - 0.5]) >= 1
            pairs += 1
    assert pairs > 100


def test_a_bill_has_the_right_change_and_feeds_the_maths_ladder():
    for seed in range(100):
        c1, c2 = ch.buy(random.Random(seed), 1, "lemons", "lemon", "Granny"), ch.buy(random.Random(seed), 2, "lemons", "lemon", "Granny")
        p, n = _numbers(c1.text)[:2]
        assert int(c1.answer) == p * n and c1.skill == "maths.middle.words"
        p, n, pay = _numbers(c2.text)[:3]
        assert int(c2.answer) == pay - p * n > 0


# ─── a mission through the API ──────────────────────────────────────────────

async def _offer(client, D, kid):
    return (await client.post(_j(kid, "/offer"), headers=D)).json()["offer"]


async def _job_row(db, job_id):
    db.expire_all()
    j = await db.get(DeliveryJob, uuid.UUID(job_id))
    db.expunge(j)
    return j


async def test_a_mission_arrives_with_a_story_and_the_places_but_none_of_the_answers(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    o = await _offer(client, D, kid)
    assert o["mission"] is True and o["story"] and o["template"] in {m.key for m in missions.MISSIONS}
    m = missions.BY_KEY[o["template"]]
    assert [s["type"] for s in o["stages"]] == [("spot" if st.role in ("spot", "event") else "visit") for st in m.stops]
    assert all(s["label"] for s in o["stages"]) and o["tips_up_to"] >= 1 + 3 * len(o["stages"])
    row = await _job_row(db, o["id"])
    blob = json.dumps(o)
    for s in row.stages:
        assert s["ch"]["answer"] is not None and all("ch" not in st for st in o["stages"])  # the plan holds the answers, the view never shows them
        assert s["ch"]["explain"] not in blob and s["ch"]["hint2"] not in blob
    assert o["challenge"] is None and o["situation"] is None


async def test_a_whole_mission_from_the_first_shop_to_the_last_door(client: AsyncClient, db: AsyncSession, monkeypatch):
    monkeypatch.setattr(missions, "eligible", lambda band: [missions.BY_KEY["lemon-pot"]])  # one that mixes kinds of thinking (a random one may be all maths)
    mum, P, D, kid = await _stall(client, db)
    o = await _offer(client, D, kid)
    job = (await client.post(_j(kid, f"/{o['id']}/accept"), headers=D)).json()["active"]
    row = await _job_row(db, job["id"])
    assert all("ch" not in s and s["order_id"] for s in row.stages)  # the questions now live with their stage
    seen = []
    for stage in job["stages"]:
        i = stage["i"]
        s = (await client.post(_j(kid, f"/{job['id']}/reach"), headers=D, json={"stage": i})).json()["active"]
        assert s["current"] == i and s["challenge"] is not None  # at this stop, and its question is the one being asked
        order_id = (await _job_row(db, job["id"])).stages[i]["order_id"]
        truth = await _truth(db, order_id)
        seen.append((truth.subject, truth.skill_key, truth.bloom))
        r = (await client.post(market_u(kid, f"/order/{order_id}/answer"), headers=D, json={"answer": truth.answer})).json()
        assert r["correct"] and r["done"]
    done = (await client.get(_j(kid), headers=D)).json()
    assert done["active"] is None and done["today"]["delivered"] == 1 and done["today"]["tips"] >= 1 + 3 * len(job["stages"])
    assert {s[0] for s in seen} >= {"science", "maths"}  # more than one kind of thinking in one job


async def test_the_two_questions_at_the_same_shop_come_one_after_the_other(client: AsyncClient, db: AsyncSession, monkeypatch):
    monkeypatch.setattr(missions, "eligible", lambda band: [missions.BY_KEY["lemon-pot"]])
    mum, P, D, kid = await _stall(client, db)
    o = await _offer(client, D, kid)
    job = (await client.post(_j(kid, f"/{o['id']}/accept"), headers=D)).json()["active"]
    places = [s.get("place", {}).get("id") for s in job["stages"]]
    assert places[0] == places[1] and places[0] in town.BY_ID  # the same shop: ask for the lemon, then pay for it
    for i in (0, 1):
        s = (await client.post(_j(kid, f"/{job['id']}/reach"), headers=D, json={"stage": i})).json()["active"]
        order_id = (await _job_row(db, job["id"])).stages[i]["order_id"]
        await client.post(market_u(kid, f"/order/{order_id}/answer"), headers=D, json={"answer": (await _truth(db, order_id)).answer})
    assert (await client.get(_j(kid), headers=D)).json()["active"]["current"] == 2  # now the street sign at the corner


async def test_a_mission_cannot_be_answered_before_the_child_is_there(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    o = await _offer(client, D, kid)
    job = (await client.post(_j(kid, f"/{o['id']}/accept"), headers=D)).json()["active"]
    row = await _job_row(db, job["id"])
    last = row.stages[-1]["order_id"]
    r = await client.post(market_u(kid, f"/order/{last}/answer"), headers=D, json={"answer": "1"})
    assert r.status_code == 409 and r.json()["error"] == "NOT_THERE_YET"
    skipped = await _job_row(db, job["id"])
    assert skipped.status == "active"


async def test_getting_a_mission_question_wrong_or_skipping_it_never_ends_the_mission(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    o = await _offer(client, D, kid)
    job = (await client.post(_j(kid, f"/{o['id']}/accept"), headers=D)).json()["active"]
    await client.post(_j(kid, f"/{job['id']}/reach"), headers=D, json={"stage": 0})
    order_id = (await _job_row(db, job["id"])).stages[0]["order_id"]
    truth = await _truth(db, order_id)
    wrong = str((int(truth.answer) + 1) % len(truth.options)) if truth.options else str(int(truth.answer) + 1)
    for _ in range(3):
        r = (await client.post(market_u(kid, f"/order/{order_id}/answer"), headers=D, json={"answer": wrong})).json()
        if r.get("done"):
            break
    assert r["done"] and r["revealed"] and r["explain"]  # the way through is shown, kindly
    assert not re.search(r"grown|parent|adult|mum|dad|teacher", json.dumps(r).lower())
    s = (await client.get(_j(kid), headers=D)).json()["active"]
    assert s["current"] == 1  # and the mission goes on


async def test_mission_answers_teach_the_learner_model_which_idea_was_met_and_how_it_went(client: AsyncClient, db: AsyncSession, monkeypatch):
    monkeypatch.setattr(missions, "eligible", lambda band: [missions.BY_KEY["lemon-pot"]])
    mum, P, D, kid = await _stall(client, db)
    o = await _offer(client, D, kid)
    job = (await client.post(_j(kid, f"/{o['id']}/accept"), headers=D)).json()["active"]
    await client.post(_j(kid, f"/{job['id']}/reach"), headers=D, json={"stage": 0})
    order_id = (await _job_row(db, job["id"])).stages[0]["order_id"]
    await client.post(market_u(kid, f"/order/{order_id}/shown"), headers=D)
    await client.post(market_u(kid, f"/order/{order_id}/answer"), headers=D, json={"answer": (await _truth(db, order_id)).answer})
    db.expire_all()
    ev = (await db.execute(select(LearningEvent).where(LearningEvent.child_id == uuid.UUID(kid["id"])))).scalars().all()
    assert len(ev) == 1 and (ev[0].subject, ev[0].topic, ev[0].bloom, ev[0].source, ev[0].correct) == ("science", "science.acids", "apply", "job", True)


async def test_a_young_child_is_only_offered_missions_made_for_their_age(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    P_ = {"Authorization": f"Bearer {__import__('app.security', fromlist=['x']).create_teacher_token(mum.id)}"}
    await client.patch(f"{V1}/children/{kid['id']}", headers=P_, json={"grade": "1"})
    allowed = {m.key for m in missions.eligible("young")}
    seen = set()
    for _ in range(14):
        o = await _offer(client, D, kid)
        seen.add(o["template"])
        await client.post(_j(kid, f"/{o['id']}/decline"), headers=D)
    assert seen <= allowed and len(seen) >= 2


def test_what_a_child_likes_and_has_not_met_makes_a_mission_likelier_and_one_just_done_less_likely():
    from app.learner import store as lstore

    cook = sum(1 for s in range(600) if engine.pick_mission(None, "middle", ["cooking"], random.Random(s), []).key in {"lemon-pot", "turmeric-soap", "paneer"})
    plain = sum(1 for s in range(600) if engine.pick_mission(None, "middle", [], random.Random(s), []).key in {"lemon-pot", "turmeric-soap", "paneer"})
    assert cook > plain * 1.2
    just = sum(1 for s in range(600) if engine.pick_mission(None, "middle", [], random.Random(s), ["m:lemon-pot"]).key == "lemon-pot")
    fresh = sum(1 for s in range(600) if engine.pick_mission(None, "middle", [], random.Random(s), []).key == "lemon-pot")
    assert just < fresh * 0.7 and lstore is not None


async def test_deliveries_and_missions_are_both_offered_in_a_normal_mix(client: AsyncClient, db: AsyncSession, monkeypatch):
    monkeypatch.setattr(engine, "MISSION_CHANCE", (0.55, 0.35))
    mum, P, D, kid = await _stall(client, db)
    kinds = []
    for _ in range(24):
        o = await _offer(client, D, kid)
        kinds.append(o["mission"])
        await client.post(_j(kid, f"/{o['id']}/decline"), headers=D)
    assert 4 <= sum(kinds) <= 20  # both kinds turn up


def test_a_stage_never_names_the_answer_to_its_own_question():
    """The street-sign question asks for the street's name; the header and directions for that stop must not already say it."""
    seen = 0
    for m in missions.MISSIONS:
        for seed in range(40):
            for s in missions.plan(m, random.Random(seed), "middle" if "middle" in m.bands else m.bands[0], 2):
                c = s["ch"]
                if c["options"] and s["type"] == "spot":
                    answer = c["options"][int(c["answer"])]
                    assert answer.lower() not in json.dumps(s["at"]).lower() and answer.lower() not in s["label"].lower()
                    seen += 1
    assert seen > 50
