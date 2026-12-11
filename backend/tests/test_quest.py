"""The Daily Street Quest: a story mystery over four places, built on the job engine. The story never holds a number or an answer; the server checks every question."""
import json
import random
import re
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs import engine, quests
from app.models.market import DeliveryJob
from app.services import friends_service, skills, town
from tests.test_family import V1
from tests.test_market import _stall, _truth, _u as market_u
from tests.test_neighbourhood import _env  # noqa: F401  (an autouse fixture: real auth)

pytestmark = pytest.mark.asyncio


def _j(kid, path=""):
    return f"{V1}/kid/children/{kid['id']}/jobs{path}"


def _len(a, b):
    return 10.0


# ─── the content (no database) ──────────────────────────────────────────────

@pytest.mark.parametrize("theme", quests.THEMES, ids=lambda t: t.key)
def test_every_written_story_is_whole_gentle_and_has_no_numbers(theme):
    story = quests.story_for(theme, ["Sweet Corner", "Reading Room", "Green Nursery", "Hari's Home"])
    assert len(story["chapters"]) == quests.STOPS
    assert quests.clean_story({**story, "title": theme.title}, theme) is not None  # it would pass the same check an AI's story must
    text = " ".join([story["intro"], story["outro"], *story["chapters"]])
    assert "{" not in text and not re.search(r"\d", text)
    assert not re.search(r"villain|steal|stole|thief|hurt|scared|afraid|danger|kidnap|stranger|secret", text.lower())  # nobody is a villain, nobody is frightened
    assert "Sweet Corner" in story["chapters"][0] and "Hari's Home" in story["chapters"][3]


@pytest.mark.parametrize("band", skills.BANDS)
def test_a_quest_plans_well_for_every_age(band):
    for seed in range(40):
        rng = random.Random(seed)
        theme = quests.pick_theme(rng, None, [])
        places, challenges = quests.draft(theme, rng, band, 2, None, {}, _len, None, None, seed)
        stages = quests.assemble(theme, places, challenges)
        assert [s["i"] for s in stages] == [0, 1, 2, 3] and len(set(places)) == 4
        assert [town.BY_ID[places[3]].kind in quests._FINAL_KINDS] == [True]
        assert stages[0]["quest"]["title"] and stages[0]["quest"]["intro"] and stages[0]["quest"]["outro"]
        for s in stages:
            c = s["ch"]
            assert s["label"] and "{" not in s["label"] and c["text"] and "{" not in c["text"] and "None" not in c["text"]
            assert c["hint1"] and c["hint2"] and c["explain"] and c["subject"] in ("maths", "science", "life")
            if c["options"]:
                assert len(set(c["options"])) == len(c["options"]) and 0 <= int(c["answer"]) < len(c["options"])
            else:
                assert int(c["answer"]) == float(c["answer"])
        assert stages[0]["ch"]["subject"] == "maths" and stages[3]["ch"]["subject"] == "maths"  # the first shop is about the goods, the last clue is a pattern


def test_the_places_stay_close_so_the_quest_is_a_walk_not_a_trek():
    from app.jobs.engine import _length

    for seed in range(30):
        places = quests._places(random.Random(seed), _length, ())
        for a, b in zip(places, places[1:]):
            others = sorted(_length(a, p.id) for p in town.PLACES if p.id != a)
            assert _length(a, b) <= others[int(len(others) * 0.75)]  # each leg is within the nearer three quarters of the town


def test_an_ai_story_is_used_only_when_it_is_plain_short_and_number_free():
    t = quests.THEMES[0]
    good = {"title": "The Bell Mystery", "intro": "A bell is missing.", "chapters": ["One.", "Two.", "Three.", "Four."], "outro": "Found it."}
    assert quests.clean_story(good, t) is not None
    assert quests.clean_story({**good, "chapters": ["One."] * 3}, t) is None  # not four
    assert quests.clean_story({**good, "chapters": ["The answer is 24.", "Two.", "Three.", "Four."]}, t) is None  # numbers belong to the questions
    assert quests.clean_story({**good, "intro": "See https://example.com"}, t) is None
    assert quests.clean_story({**good, "outro": "x" * 400}, t) is None
    assert quests.clean_story(None, t) is None and quests.clean_story({"chapters": "no"}, t) is None


def test_a_question_about_todays_page_needs_three_distinct_short_options():
    rng = random.Random(1)
    ok = {"question": "What do plants need to make food?", "right": "Sunlight", "wrong": ["Sand", "Plastic"], "explain": "The page says plants use sunlight to make food."}
    c = quests.clean_lesson_question(ok, rng, "lesson")
    assert c is not None and c.options[int(c.answer)] == "Sunlight" and c.subject == "life"
    for bad in ({**ok, "wrong": ["Sunlight", "Sand"]}, {**ok, "wrong": ["Sand"]}, {**ok, "question": ""}, {**ok, "right": "x" * 200}, {**ok, "explain": "see www.example.com"}):
        assert quests.clean_lesson_question(bad, rng, "lesson") is None


# ─── through the API ────────────────────────────────────────────────────────

async def _start(client, D, kid):
    r = await client.post(_j(kid, "/quest"), headers=D)
    assert r.status_code == 200, r.text
    return r.json()


async def _row(db, job_id):
    db.expire_all()
    j = await db.get(DeliveryJob, uuid.UUID(job_id))
    db.expunge(j)
    return j


async def _play(client, db, D, kid, job):
    for stage in job["stages"]:
        i = stage["i"]
        s = (await client.post(_j(kid, f"/{job['id']}/reach"), headers=D, json={"stage": i})).json()["active"]
        assert s["current"] == i and s["challenge"] is not None and s["stages"][i]["story"]  # the chapter is told on arriving, with the question
        order_id = (await _row(db, job["id"])).stages[i]["order_id"]
        r = (await client.post(market_u(kid, f"/order/{order_id}/answer"), headers=D, json={"answer": (await _truth(db, order_id)).answer})).json()
        assert r["correct"] and r["done"]


async def test_the_quest_arrives_with_a_title_an_intro_and_four_places_but_no_chapters_or_answers(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    st = await _start(client, D, kid)
    assert st["quest"]["status"] == "offered" and st["quest"]["stamps"] == 0 and st["quest"]["done"] is None
    o = st["offer"]
    assert o["quest"] is True and o["mission"] is True and o["story"] and o["title"] and len(o["stages"]) == 4 and o["template"].startswith("q:")
    assert all(s["label"] and s["place"] and s["story"] is None for s in o["stages"])  # a chapter is told only on arriving
    row = await _row(db, o["id"])
    blob = json.dumps(o)
    for s in row.stages:
        assert s["story"] not in blob and s["ch"]["explain"] not in blob and s["ch"]["hint2"] not in blob
    assert st["quest"]["next"]["name"] == quests.LANDMARKS[0][0] and st["quest"]["next"]["need"] == quests.PER_LANDMARK


async def test_starting_the_quest_twice_gives_the_same_one(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    a, b = await _start(client, D, kid), await _start(client, D, kid)
    assert a["offer"]["id"] == b["offer"]["id"]


async def test_a_whole_quest_earns_a_stamp_and_the_ending_once(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    o = (await _start(client, D, kid))["offer"]
    job = (await client.post(_j(kid, f"/{o['id']}/accept"), headers=D)).json()["active"]
    assert job["quest"] and job["current"] == 0
    await _play(client, db, D, kid, job)
    done = (await client.get(_j(kid), headers=D)).json()
    assert done["active"] is None and done["today"]["delivered"] == 1 and done["today"]["tips"] >= 1 + 3 * 4
    q = done["quest"]
    assert q["status"] == "done" and q["stamps"] == 1 and q["done"]["outro"] and q["done"]["title"]
    again = await client.post(_j(kid, "/quest"), headers=D)  # one a day
    assert again.status_code == 409 and again.json()["error"] == "QUEST_DONE"


async def test_a_quest_cannot_be_skipped_ahead_or_answered_before_arriving(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    o = (await _start(client, D, kid))["offer"]
    job = (await client.post(_j(kid, f"/{o['id']}/accept"), headers=D)).json()["active"]
    last = (await _row(db, job["id"])).stages[3]["order_id"]
    r = await client.post(market_u(kid, f"/order/{last}/answer"), headers=D, json={"answer": "1"})
    assert r.status_code == 409 and r.json()["error"] == "NOT_THERE_YET"
    assert (await client.post(_j(kid, f"/{job['id']}/reach"), headers=D, json={"stage": 3})).json()["active"]["current"] == 0  # not the stage they are on: nothing unlocks


async def test_giving_up_the_quest_costs_nothing_and_it_can_be_started_again(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    o = (await _start(client, D, kid))["offer"]
    job = (await client.post(_j(kid, f"/{o['id']}/accept"), headers=D)).json()["active"]
    st = (await client.post(_j(kid, f"/{job['id']}/abandon"), headers=D)).json()
    assert st["quest"]["status"] == "available" and st["quest"]["stamps"] == 0
    assert (await _start(client, D, kid))["quest"]["status"] == "offered"


async def test_an_order_that_was_only_offered_makes_way_but_one_in_progress_does_not(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    assert (await client.post(_j(kid, "/offer"), headers=D)).json()["offer"]
    st = await _start(client, D, kid)
    assert st["quest"]["status"] == "offered" and st["offer"]["quest"]
    # an ordinary delivery that is under way is not interrupted
    mum2, P2, D2, kid2 = await _stall(client, db)
    other = (await client.post(_j(kid2, "/offer"), headers=D2)).json()["offer"]
    await client.post(_j(kid2, f"/{other['id']}/accept"), headers=D2)
    r = await client.post(_j(kid2, "/quest"), headers=D2)
    assert r.status_code == 409 and r.json()["error"] == "JOB_IN_PROGRESS"


async def test_stamps_count_days_and_every_seventh_opens_a_landmark(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    from datetime import date, timedelta

    from app.models.child import Child

    child = await db.get(Child, uuid.UUID(kid["id"]))
    today = date.today()
    for n in range(1, quests.PER_LANDMARK + 1):
        db.add(DeliveryJob(child_id=child.id, day=today - timedelta(days=n), template="q:bell", status="delivered", item="x", seed=n, stages=[{"i": 0, "quest": {"title": "T", "emoji": "E", "outro": "O"}}], tip=5))
    await db.commit()
    q = (await client.get(_j(kid), headers=D)).json()["quest"]
    assert q["stamps"] == quests.PER_LANDMARK and [l["name"] for l in q["landmarks"]] == [quests.LANDMARKS[0][0]]
    assert q["next"]["name"] == quests.LANDMARKS[1][0] and q["next"]["need"] == quests.PER_LANDMARK
    assert q["status"] == "available"  # none today yet


async def test_an_ai_story_replaces_the_written_one_only_when_it_passes(client: AsyncClient, db: AsyncSession, monkeypatch):
    from app.config import get_settings
    from app.services import child_safety, study_service

    monkeypatch.setattr(get_settings(), "openai_api_key", "sk-test", raising=False)
    mum, P, D, kid = await _stall(client, db)

    async def safe(texts, key):
        return True

    monkeypatch.setattr(child_safety, "is_safe", safe)
    told = {"title": "The Brave Little Bell", "intro": "A bell is missing from the temple.", "chapters": ["First clue.", "Second clue.", "Third clue.", "A kind surprise."], "outro": "All is well."}

    async def chat(*a, **k):
        return json.dumps(told)

    monkeypatch.setattr(study_service, "_chat", chat)
    o = (await _start(client, D, kid))["offer"]
    assert o["title"] == "The Brave Little Bell" and o["story"] == "A bell is missing from the temple."
    row = await _row(db, o["id"])
    assert [s["story"] for s in row.stages] == told["chapters"]
    # and a story with numbers in it is thrown away for the written one
    mum2, P2, D2, kid2 = await _stall(client, db)
    told["chapters"][1] = "The answer is 24."
    o2 = (await _start(client, D2, kid2))["offer"]
    assert o2["title"] in {t.title for t in quests.THEMES}


async def test_a_question_about_todays_page_is_used_when_the_child_read_one(client: AsyncClient, db: AsyncSession, monkeypatch):
    from app.config import get_settings
    from app.services import child_safety, study_service

    monkeypatch.setattr(get_settings(), "openai_api_key", "sk-test", raising=False)
    mum, P, D, kid = await _stall(client, db)

    async def safe(texts, key):
        return True

    async def page(db_, child, on=None):
        return {"title": "Plants", "subject": "science", "content": "Plants make their food from sunlight, water and air. " * 3}

    asked = {"n": 0}

    async def chat(api_key, system, messages, *a, **k):
        asked["n"] += 1
        if "multiple-choice" in system:
            return json.dumps({"question": "What do plants use to make food?", "right": "Sunlight", "wrong": ["Sand", "Plastic"], "explain": "The page says plants make food from sunlight."})
        return "not json"  # the story fails: the written one is used

    monkeypatch.setattr(child_safety, "is_safe", safe)
    monkeypatch.setattr(friends_service, "lesson_today", page)
    monkeypatch.setattr(study_service, "_chat", chat)
    o = (await _start(client, D, kid))["offer"]
    row = await _row(db, o["id"])
    c = row.stages[2]["ch"]
    assert c["text"] == "What do plants use to make food?" and c["options"][int(c["answer"])] == "Sunlight"
    assert o["title"] in {t.title for t in quests.THEMES}
