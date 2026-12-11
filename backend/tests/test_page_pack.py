"""Challenges from a scanned page. The AI only proposes: a number answer is re-worked in code, a second reader must agree, the safety check must pass."""
import json
import random
import uuid
from datetime import datetime, timezone
from fractions import Fraction

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs import page_pack, quests
from app.models.market import DeliveryJob
from app.services import child_safety, friends_service, study_service
from tests.test_family import V1
from tests.test_market import _stall, _truth, _u as market_u
from tests.test_neighbourhood import _env  # noqa: F401  (an autouse fixture: real auth)
from tests.test_quest import _play, _row, _start

PAGE = {"title": "How plants make food", "subject": "science", "content": "Plants make their own food using sunlight, water and air. This is called photosynthesis. " * 3}


def _item(i=0, **kw):
    base = {"kind": "choose", "question": f"Question number {i} about plants?", "right": f"Right {i}", "wrong": [f"Wrong {i}a", f"Wrong {i}b"],
            "explain": "The page says so.", "hint1": "Look at the page again.", "hint2": "Read the first line slowly."}
    return {**base, **kw}


def _pack(n=8, **kw):
    return {"topic": "Photosynthesis", "subject": "science", "items": [_item(i) for i in range(n)], **kw}


# ─── the calculator ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("expr,value", [("2+3", 5), ("(4+6)*3", 30), ("12/4", 3), ("7.5*2", 15), ("-3+10", 7), ("6 × 7", 42), ("1/3", Fraction(1, 3))])
def test_the_calculator_works_out_plain_sums(expr, value):
    assert page_pack.calc(expr) == value


@pytest.mark.parametrize("expr", ["", "2**100", "__import__('os')", "open('x')", "a+1", "1/0", "2 +", "9" * 90, "[1]", "1+(" * 20 + "1" + ")" * 20, "True+1", "1e999*1e999", "lambda: 1"])
def test_the_calculator_refuses_anything_that_is_not_a_plain_sum(expr):
    assert page_pack.calc(expr) is None


# ─── cleaning what the AI wrote ─────────────────────────────────────────────

def test_a_sound_pack_passes_and_is_trimmed_to_the_checked_shape():
    out = page_pack.clean(_pack())
    assert out and out["topic"] == "Photosynthesis" and out["subject"] == "science" and len(out["items"]) == page_pack.ASK
    assert all(it["kind"] == "choose" and len(it["wrong"]) == 2 for it in out["items"])


def test_a_number_answer_must_match_its_own_sum():
    good = _item(0, kind="number", question="3 packets of 4 pencils. How many?", answer="12", calc="3*4", unit="pencils")
    bad = _item(1, kind="number", question="3 packets of 5 pencils. How many?", answer="14", calc="3*5")  # the key is wrong
    nosum = _item(2, kind="number", question="How many legs has a cat?", answer="4")  # no sum to check it with
    junk = _item(3, kind="number", question="Anything?", answer="5", calc="__import__('os').system('x')")
    out = page_pack.clean({"topic": "t", "subject": "maths", "items": [good, bad, nosum, junk, *[_item(i) for i in range(10, 14)]]})
    assert out and [it["kind"] for it in out["items"]] == ["number", "choose", "choose", "choose", "choose"]
    assert out["items"][0]["answer"] == "12" and out["items"][0]["unit"] == "pencils"


def test_decimals_are_kept_to_two_places():
    out = page_pack.clean({"topic": "t", "subject": "maths", "items": [_item(0, kind="number", question="Half of 3.5?", answer="1.75", calc="3.5/2"), *[_item(i) for i in range(1, 5)]]})
    assert out["items"][0]["answer"] == "1.75"


@pytest.mark.parametrize("mutate", [
    lambda it: it.update(wrong=["Wrong", "Wrong"]),  # two options the same
    lambda it: it.update(wrong=[it["right"], "Other"]),  # a wrong option equals the right one
    lambda it: it.update(wrong=["Only one"]),
    lambda it: it.update(question=""),
    lambda it: it.update(question="x" * 300),
    lambda it: it.update(right="See https://example.com"),
    lambda it: it.update(wrong=["All of the above", "Nope"]),
    lambda it: it.update(kind="essay"),
    lambda it: it.update(explain="e" * 400),
])
def test_an_unsound_question_is_dropped_but_the_rest_survive(mutate):
    items = [_item(i) for i in range(6)]
    mutate(items[0])
    out = page_pack.clean({"topic": "t", "subject": "science", "items": items})
    assert out and len(out["items"]) == 5 and all("Question number 0" not in it["q"] for it in out["items"])


def test_too_few_sound_questions_means_the_page_is_not_used():
    assert page_pack.clean(_pack(3)) is None
    assert page_pack.clean({"topic": "t"}) is None and page_pack.clean(None) is None and page_pack.clean({"items": "x"}) is None


def test_a_hint_that_gives_the_answer_away_is_replaced():
    items = [_item(i) for i in range(5)]
    items[0].update(right="Chlorophyll", hint1="It is chlorophyll!", hint2="Read the first line slowly.")
    items[1].update(kind="number", question="Add them", answer="12", calc="5+7", hint1="The total is 12.", hint2="Count on from 5.")
    out = page_pack.clean({"topic": "t", "subject": "maths", "items": items})
    assert "chlorophyll" not in out["items"][0]["hint1"].lower() and out["items"][0]["hint2"] == "Read the first line slowly."
    assert "12" not in out["items"][1]["hint1"] and out["items"][1]["hint2"] == "Count on from 5."


def test_a_hint_with_a_longer_number_does_not_count_as_a_leak():
    assert not page_pack._leaks("There are 120 of them", "12")
    assert page_pack._leaks("There are 12 of them", "12")


# ─── the second reader ──────────────────────────────────────────────────────

def _checked(pack):
    page_pack._verify_user(PAGE, pack)  # records the order the options were shown in
    return pack


def test_only_questions_the_second_reader_answers_the_same_way_survive():
    pack = _checked(page_pack.clean(_pack()))
    said = [{"i": i, "choice": pack["items"][i]["_shown"].index(pack["items"][i]["right"])} for i in range(6)]
    said[1]["choice"] = (said[1]["choice"] + 1) % 3  # disagrees
    del said[2]  # could not answer
    out = page_pack.apply_verdict(pack, {"answers": said})
    assert out and [it["q"] for it in out["items"]] == [f"Question number {i} about plants?" for i in (0, 3, 4, 5)]
    assert all(not any(k.startswith("_") for k in it) for it in out["items"])


def test_a_number_the_second_reader_gets_differently_is_dropped():
    items = [_item(0, kind="number", question="2 and 3 together?", answer="5", calc="2+3"), *[_item(i) for i in range(1, 6)]]
    pack = _checked(page_pack.clean({"topic": "t", "subject": "maths", "items": items}))
    said = [{"i": 0, "number": 6}] + [{"i": i, "choice": pack["items"][i]["_shown"].index(pack["items"][i]["right"])} for i in range(1, 6)]
    out = page_pack.apply_verdict(pack, {"answers": said})
    assert out and len(out["items"]) == 5 and all(it["kind"] == "choose" for it in out["items"])


def test_a_reader_who_agrees_with_too_few_leaves_no_pack():
    pack = _checked(page_pack.clean(_pack()))
    assert page_pack.apply_verdict(pack, {"answers": [{"i": 0, "choice": 0}]}) is None
    assert page_pack.apply_verdict(pack, None) is None and page_pack.apply_verdict(pack, {"answers": "x"}) is None


# ─── choosing today's four ──────────────────────────────────────────────────

def test_the_four_are_easiest_first_and_a_stronger_child_gets_the_harder_end():
    pack = page_pack.clean(_pack())
    easy = page_pack.challenges(pack, random.Random(1), 1)
    hard = page_pack.challenges(pack, random.Random(1), 3)
    assert [c.text for c in easy] == [f"Question number {i} about plants?" for i in range(4)]
    assert [c.text for c in hard] == [f"Question number {i} about plants?" for i in range(4, 8)]
    assert [c.level for c in easy] == sorted(c.level for c in easy)
    for c in easy:
        assert c.options[int(c.answer)].startswith("Right") and c.subject == "science" and c.topic == "page"


def test_a_maths_page_gives_number_questions_with_a_keypad_answer():
    items = [_item(i, kind="number", question=f"{i + 2} and 3 together?", answer=str(i + 5), calc=f"{i + 2}+3") for i in range(6)]
    pack = page_pack.clean({"topic": "Adding", "subject": "maths", "items": items})
    cs = page_pack.challenges(pack, random.Random(1), 2)
    assert all(c.options is None and c.subject == "maths" and c.answer.isdigit() for c in cs)


def test_a_social_studies_or_english_page_is_filed_as_life_so_it_never_touches_maths_mastery():
    for subject in ("social", "english", "other"):
        pack = page_pack.clean(_pack(subject=subject))
        assert {c.subject for c in page_pack.challenges(pack, random.Random(1), 2)} == {"life"}


def test_a_pack_too_small_gives_nothing():
    assert page_pack.challenges({"topic": "t", "subject": "science", "items": [_item(0)]}, random.Random(1), 2) == []


# ─── the whole thing through the street ─────────────────────────────────────

def _ai(monkeypatch, *, pack=None, agree=True, safe=True, down=False):
    """A pretend AI: writes `pack` for the page, then a second reader who agrees (or not), and a story that fails (so the written one is used)."""
    calls = {"pack": 0, "verify": 0}

    async def chat(api_key, system, messages, *a, **k):
        if down:
            raise RuntimeError("down")
        user = messages[0]["content"]
        if system == page_pack.SYSTEM:
            calls["pack"] += 1
            return json.dumps(pack or _pack())
        if system == page_pack._VERIFY:
            calls["verify"] += 1
            out, cur = [], None
            for line in user.split("QUESTIONS (data):\n", 1)[1].split("\n"):
                if line[:1].isdigit():
                    cur = int(line.split(".")[0]); continue
                if cur is not None and line.strip().startswith(("0)", "1)", "2)")) and "Right" in line:
                    out.append({"i": cur, "choice": int(line.strip()[0]) if agree else (int(line.strip()[0]) + 1) % 3})
            return json.dumps({"answers": out})
        return "not json"  # the story: the written one is used

    async def is_safe(texts, key):
        return safe

    monkeypatch.setattr(study_service, "_chat", chat)
    monkeypatch.setattr(child_safety, "is_safe", is_safe)
    return calls


async def _scanned(monkeypatch, page=PAGE):
    page = {**page, "content": page["content"] + f" Page {uuid.uuid4().hex}."} if page else None  # a page of its own, so no other test's cached questions are found

    async def source(db_, child):
        return {**page, "grade": "5"} if page else None

    monkeypatch.setattr(page_pack, "page_for", source)


@pytest.mark.asyncio
async def test_a_scanned_page_becomes_the_mystery_and_it_can_be_played_to_the_end(client: AsyncClient, db: AsyncSession, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "openai_api_key", "sk-test", raising=False)
    mum, P, D, kid = await _stall(client, db)
    calls = _ai(monkeypatch)
    await _scanned(monkeypatch)
    st = await client.get(f"{V1}/kid/children/{kid['id']}/jobs", headers=D)
    assert st.json()["quest"]["page"]["title"] == "How plants make food"  # the dock can say the mystery is about the page, before it is started
    o = (await _start(client, D, kid))["offer"]
    assert o["page"] == {"title": "How plants make food", "topic": "Photosynthesis", "subject": "science"}
    row = await _row(db, o["id"])
    texts = [s["ch"]["text"] for s in row.stages]
    assert all("about plants" in t for t in texts) and len(set(texts)) == 4  # every question is about the page, none repeated
    assert calls == {"pack": 1, "verify": 1}
    await client.post(f"{V1}/kid/children/{kid['id']}/jobs/{o['id']}/accept", headers=D)
    job = (await client.get(f"{V1}/kid/children/{kid['id']}/jobs", headers=D)).json()["active"]
    await _play(client, db, D, kid, job)
    done = (await client.get(f"{V1}/kid/children/{kid['id']}/jobs", headers=D)).json()["quest"]
    assert done["status"] == "done" and done["stamps"] == 1 and done["page"]["topic"] == "Photosynthesis"


@pytest.mark.asyncio
async def test_two_children_reading_the_same_page_share_one_set_of_questions(client: AsyncClient, db: AsyncSession, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "openai_api_key", "sk-test", raising=False)
    mum, P, D, kid = await _stall(client, db)
    calls = _ai(monkeypatch)
    await _scanned(monkeypatch)
    await _start(client, D, kid)
    assert calls["pack"] == 1
    lesson = {**PAGE, "content": PAGE["content"] + uuid.uuid4().hex, "grade": "5"}
    assert await page_pack.make(db, lesson, "sk-test") == await page_pack.make(db, lesson, "sk-test")
    assert calls["pack"] == 2  # the second page was written once; asking again for it came from the cache


@pytest.mark.parametrize("how", [{"agree": False}, {"safe": False}, {"down": True}, {"pack": {"topic": "t", "subject": "science", "items": [_item(0)]}}])
@pytest.mark.asyncio
async def test_when_the_pack_cannot_be_made_soundly_the_usual_mystery_is_offered(client: AsyncClient, db: AsyncSession, monkeypatch, how):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "openai_api_key", "sk-test", raising=False)
    mum, P, D, kid = await _stall(client, db)
    _ai(monkeypatch, **how)
    await _scanned(monkeypatch)
    o = (await _start(client, D, kid))["offer"]
    assert o["page"] is None and o["title"] in {t.title for t in quests.THEMES}
    row = await _row(db, o["id"])
    assert not any("about plants" in s["ch"]["text"] for s in row.stages)


@pytest.mark.asyncio
async def test_with_no_page_scanned_the_usual_mystery_is_offered_and_no_ai_is_asked(client: AsyncClient, db: AsyncSession, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "openai_api_key", "sk-test", raising=False)
    mum, P, D, kid = await _stall(client, db)
    calls = _ai(monkeypatch)
    await _scanned(monkeypatch, page=None)
    st = await client.get(f"{V1}/kid/children/{kid['id']}/jobs", headers=D)
    assert st.json()["quest"]["page"] is None
    assert (await _start(client, D, kid))["offer"]["page"] is None and calls == {"pack": 0, "verify": 0}


@pytest.mark.asyncio
async def test_a_page_that_is_too_short_is_not_sent_to_the_ai(db: AsyncSession, monkeypatch):
    calls = _ai(monkeypatch)
    assert await page_pack.make(db, {"title": "t", "content": "short"}, "sk-test") is None
    assert await page_pack.make(db, PAGE, "") is None and calls == {"pack": 0, "verify": 0}


@pytest.mark.asyncio
async def test_a_forwarded_homework_is_used_when_no_page_was_scanned(client: AsyncClient, db: AsyncSession):
    from app.models.practice_question import PracticeQuestion
    from app.models.session import Session
    from app.models.child import Child

    mum, P, D, kid = await _stall(client, db)
    child = await db.get(Child, uuid.UUID(kid["id"]))
    teacher_id = (await db.execute(select(Session.teacher_id).where(Session.child_id == child.id).limit(1))).scalar_one()
    s = Session(teacher_id=teacher_id, child_id=child.id, kind="homework", title="Fractions worksheet", subject="Maths", status="active")
    db.add(s)
    await db.flush()
    for i, t in enumerate(["Add 1/2 and 1/4 and write the answer as a fraction.", "Which is bigger, 3/4 or 2/3? Show how you know.", "Draw a circle and shade 3/8 of it."]):
        db.add(PracticeQuestion(session_id=s.id, position=i, text=t, source="parent"))
    await db.commit()
    got = await page_pack.page_for(db, child)
    assert got and got["title"] == "Fractions worksheet" and "3/4 or 2/3" in got["content"] and "write NEW questions" in got["content"]
