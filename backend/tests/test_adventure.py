"""
The daily adventure: skills and mastery, plan selection, activities, safety, and the family's privacy controls.
The AI is mocked, so these cost nothing and never touch the network.
"""
import json
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.exceptions import ACIError
from app.main import app
from app.models.adventure import ChildSkill, DailyPlan
from app.models.child import Child
from app.models.practice_attempt import PracticeAttempt
from app.models.practice_station import PracticeStation
from app.security import create_device_token, create_teacher_token
from app.services import adventure_service as adv
from app.services import child_safety, privacy_service, skills, study_service
from tests.test_family import V1, H, _parent, _setup

# ─── helpers ─────────────────────────────────────────────────────────────────

BASE_STEPS = [
    {"prompt": "What is 3 + 4?", "kind": "short", "answers": ["7"], "hint": "Count up from 3.", "teach": "3 and 4 make 7."},
    {"prompt": "Which piece is biggest?", "kind": "choice", "choices": ["1/2", "1/4", "1/8"], "answers": ["1/2"], "hint": "A smaller bottom number means a bigger piece.", "teach": "Half is the biggest piece."},
    {"prompt": "How did you work out the last one?", "kind": "reflect", "rubric": ["gives a reason"]},
]


def _activity(type_="maths"):
    return {
        "title": f"{type_} fun", "intro": "Let's play.", "closing": "You kept trying. That's what counts.",
        "passage": "A long enough passage about rivers and the people who live beside them, for the reading card." if type_ in ("reading", "explore") else "",
        "steps": json.loads(json.dumps(BASE_STEPS)),
    }


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    fake = lambda: Settings(_env_file=None, skip_auth=False, openai_api_key="test-key")  # noqa: E731
    app.dependency_overrides[get_settings] = fake
    monkeypatch.setattr("app.routers.adventure.get_settings", fake)
    yield
    app.dependency_overrides.pop(get_settings, None)


def _fake_ai(monkeypatch, *, safe=True, calls=None, reviews=None, seen=None):
    """reviews: replies for the fact-check, one per call (the last repeats). Default: everything checks out."""
    review_iter = iter(reviews or [{"ok": True, "problems": []}])
    last_review = {"v": {"ok": True, "problems": []}}

    async def chat(api_key, system, messages, model, temperature, timeout=40, purpose="study", max_tokens=400):
        if calls is not None:
            calls.append(purpose)
        if seen is not None:
            seen.append({"purpose": purpose, "user": messages[0]["content"], "system": system, "max_tokens": max_tokens})
        if purpose == "fact_check":
            try:
                last_review["v"] = next(review_iter)
            except StopIteration:
                pass
            return json.dumps(last_review["v"])
        if purpose == "make_activity":
            type_ = messages[0]["content"].split("Type: ")[1].split("\n")[0]
            return json.dumps(_activity(type_))
        if purpose == "buddy_reply":
            return json.dumps({"met": [True], "praise": "You gave a clear reason.", "question": "What made you choose that?"})
        return json.dumps({"correct": True})

    async def is_safe(texts, api_key):
        return safe

    monkeypatch.setattr(study_service, "_chat", chat)
    monkeypatch.setattr(child_safety, "is_safe", is_safe)


async def _world(client, db, consent=True):
    mum, P, kid, hw = await _setup(client, db)
    D = H(create_device_token(mum.id))
    if consent:
        assert (await client.post(f"{V1}/children/{kid['id']}/consent", headers=P, json={"agree": True})).status_code == 200
    return mum, P, D, kid


def _plan_url(kid):
    return f"{V1}/kid/children/{kid['id']}/adventure"


async def _finish_item(client, D, kid, item_id, answers):
    """Answer every step of an activity (answers: list of (text) per step) and finish it."""
    for n, a in enumerate(answers):
        r = await client.post(f"{_plan_url(kid)}/{item_id}/answer", headers=D, data={"step": n, "text": a})
        assert r.status_code == 200, r.text
        if not r.json()["done"]:  # a miss: try again
            r = await client.post(f"{_plan_url(kid)}/{item_id}/answer", headers=D, data={"step": n, "text": a})
    return await client.post(f"{_plan_url(kid)}/{item_id}/finish", headers=D)


# ─── skills and mastery ──────────────────────────────────────────────────────

def test_every_strand_has_an_ordered_ladder_for_every_age_band():
    for strand in skills.STRANDS:
        for band in skills.BANDS:
            ladder = skills.skills_for(strand, band)
            assert len(ladder) >= 3, (strand, band)
            assert len({s.key for s in ladder}) == len(ladder)
            assert all(s.strand == strand and s.band == band and s.label and s.focus for s in ladder)
    assert len(skills.BY_KEY) == sum(len(v) for v in skills.CATALOGUE.values())  # keys are globally unique


@pytest.mark.parametrize("grade,band", [(None, "middle"), (1, "young"), (2, "young"), (3, "middle"), (5, "middle"), (6, "upper"), (9, "upper")])
def test_age_bands(grade, band):
    assert skills.band_for(grade) == band


def _sk(**kw):
    return ChildSkill(child_id=uuid.uuid4(), skill_key="maths.middle.times", strand="maths", mastery=kw.pop("mastery", 0.0),
                      observations=kw.pop("observations", 0), secure=kw.pop("secure", False), review_gap_days=kw.pop("gap", 3), **kw)


def test_one_great_score_does_not_make_a_skill_secure():
    s = _sk()
    adv.update_skill(s, 1.0, date(2026, 11, 12))
    assert s.mastery == pytest.approx(0.4) and not s.secure  # seen once: not enough evidence yet


def test_a_skill_becomes_secure_only_after_enough_good_sessions():
    s, on, became = _sk(), date(2026, 11, 12), []
    for _ in range(8):
        became.append(adv.update_skill(s, 1.0, on)["became_secure"])
        if s.secure:
            break
    assert s.secure and s.observations >= adv.SECURE_MIN_SEEN and s.mastery >= adv.SECURE_MASTERY
    assert became.count(True) == 1 and s.next_review_on == on + timedelta(days=3)


def test_a_poor_score_after_a_good_run_lowers_mastery_but_is_not_secure_yet():
    s = _sk(mastery=0.8, observations=5)
    adv.update_skill(s, 0.0, date(2026, 11, 12))
    assert s.mastery < 0.65 and not s.secure


def test_spaced_reviews_widen_when_remembered_and_reset_when_forgotten():
    s = _sk(mastery=0.9, observations=6, secure=True, gap=3)
    adv.update_skill(s, 1.0, date(2026, 11, 12))
    assert s.secure and s.review_gap_days == 6
    adv.update_skill(s, 1.0, date(2026, 11, 18))
    assert s.review_gap_days == 12
    for _ in range(10):
        adv.update_skill(s, 1.0, date(2026, 12, 1))
    assert s.review_gap_days == 30  # capped
    r = adv.update_skill(s, 0.2, date(2026, 12, 31))
    assert r["slipped"] and not s.secure and s.review_gap_days == 3 and s.next_review_on is None


@pytest.mark.parametrize("m,obs,expected", [(0.0, 0, "just right"), (0.2, 2, "easier"), (0.39, 4, "easier"), (0.5, 4, "just right"), (0.79, 6, "just right"), (0.8, 6, "stretch"), (0.95, 9, "stretch")])
def test_difficulty_follows_mastery(m, obs, expected):
    assert adv.difficulty_for(m, obs) == expected


def test_the_frontier_moves_on_when_a_skill_is_secure_and_reviews_come_due():
    ladder = skills.skills_for("maths", "middle")
    rows = {ladder[0].key: _sk(secure=True)}
    rows[ladder[0].key].skill_key = ladder[0].key
    assert adv.frontier({}, "maths", "middle") == ladder[0]
    assert adv.frontier(rows, "maths", "middle") == ladder[1]  # the first is secure: the next one opens
    rows[ladder[0].key].next_review_on = date(2026, 11, 10)
    assert adv.due_review(rows, "maths", "middle", date(2026, 11, 12)) == ladder[0]
    assert adv.due_review(rows, "maths", "middle", date(2026, 11, 9)) is None
    for s in ladder:
        rows[s.key] = _sk(secure=True)
    assert adv.frontier(rows, "maths", "middle") == ladder[-1]  # everything secure: stay at the top, stretched


# ─── the plan ────────────────────────────────────────────────────────────────

async def _child(db: AsyncSession, grade="5") -> Child:
    mum = await _parent(db)
    c = Child(parent_id=mum.id, name="Asha", grade=grade, avatar="star")
    db.add(c)
    await db.commit()
    return c


async def test_a_plan_is_a_varied_short_day(db: AsyncSession):
    c = await _child(db)
    plans = [await adv.build_plan(db, c, date(2026, 11, 9) + timedelta(days=d)) for d in range(7)]  # Monday..Sunday
    for p in plans:
        types = [i["type"] for i in p.items]
        assert types[:3] == ["feeling", "reading", "maths"] and types[4] == "explore" and len(types) == 6
        assert types[3] in ("writing", "speaking") and types[5] in ("fun", "kindness")
    assert {p.items[3]["type"] for p in plans} == {"writing", "speaking"}  # communication gets its turn too
    assert {p.items[5]["type"] for p in plans} == {"fun", "kindness"}
    assert len({p.items[4]["topic"] for p in plans}) == 7  # a new place or idea each day


async def test_building_a_plan_twice_gives_the_same_plan(db: AsyncSession):
    c = await _child(db)
    a = await adv.build_plan(db, c, date(2026, 11, 12))
    b = await adv.build_plan(db, c, date(2026, 11, 12))
    assert a.id == b.id and len((await db.execute(select(DailyPlan).where(DailyPlan.child_id == c.id))).scalars().all()) == 1


async def test_the_plan_works_at_each_childs_own_frontier_and_level(db: AsyncSession):
    c = await _child(db, grade="5")
    ladder = skills.skills_for("maths", "middle")
    db.add(ChildSkill(child_id=c.id, skill_key=ladder[0].key, strand="maths", mastery=0.95, observations=5, secure=True, review_gap_days=3, next_review_on=date(2026, 12, 1)))
    db.add(ChildSkill(child_id=c.id, skill_key=ladder[1].key, strand="maths", mastery=0.2, observations=3, secure=False))
    await db.commit()
    p = await adv.build_plan(db, c, date(2026, 11, 11))  # odd day number: no review swapped in
    maths = p.items[2]
    assert maths["skill"] == ladder[1].key and maths["difficulty"] == "easier"  # the first skill is secure; the next one is shaky
    assert maths["content_key"].startswith("maths|" + ladder[1].key) and "easier" in maths["content_key"]


async def test_a_secure_skill_that_is_due_comes_back_for_review(db: AsyncSession):
    c = await _child(db, grade="5")
    ladder = skills.skills_for("reading", "middle")
    db.add(ChildSkill(child_id=c.id, skill_key=ladder[0].key, strand="reading", mastery=0.95, observations=5, secure=True, review_gap_days=3, next_review_on=date(2026, 11, 1)))
    await db.commit()
    even = next(d for d in (date(2026, 11, 10), date(2026, 11, 11)) if d.toordinal() % 2 == 0)
    p = await adv.build_plan(db, c, even)
    assert p.items[1]["skill"] == ladder[0].key and p.items[1]["review"] is True and p.items[1]["difficulty"] == "just right"


async def test_a_child_is_pitched_by_their_grade(db: AsyncSession):
    young, upper = await _child(db, "1"), await _child(db, "8")
    py, pu = await adv.build_plan(db, young, date(2026, 11, 12)), await adv.build_plan(db, upper, date(2026, 11, 12))
    assert py.items[2]["skill"].startswith("maths.young") and pu.items[2]["skill"].startswith("maths.upper")


def test_the_plan_day_changes_at_local_midnight_not_utc():
    late_utc = datetime(2026, 11, 12, 20, 0, tzinfo=timezone.utc)  # 01:30 IST on the 13th
    assert adv.today(late_utc) == date(2026, 11, 13) and adv.today(datetime(2026, 11, 12, 10, 0, tzinfo=timezone.utc)) == date(2026, 11, 12)


# ─── safety ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,level", [
    ("I want to die", "high"), ("he hits me at home", "high"), ("Nobody likes me", "note"), ("I'm scared of the dark corridor", "note"),
    ("they bully me at lunch", "note"), ("I'm so sad today", "note"),
    ("The cat hit the ball into the net", None), ("My friend is kind and funny", None), ("It was a hit song", None), ("", None),
])
def test_worrying_words_are_noticed_and_ordinary_ones_are_not(text, level):
    assert child_safety.concern(text) == level


async def test_content_that_fails_the_safety_check_is_never_served(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    _fake_ai(monkeypatch, safe=False)
    plan = (await client.get(_plan_url(kid), headers=D)).json()
    r = await client.get(f"{_plan_url(kid)}/{plan['items'][1]['id']}", headers=D)
    assert r.status_code == 503 and r.json()["error"] == "CONTENT_UNAVAILABLE"


async def test_the_moderation_check_fails_closed(monkeypatch):
    assert await child_safety.is_safe(["hello"], "") is False  # no key: not verified, so not shown
    assert await child_safety.is_safe([], "") is True and await child_safety.is_safe(["  "], "") is True

    class Boom:
        def __init__(self, **kw):
            raise RuntimeError("down")

    import openai
    monkeypatch.setattr(openai, "AsyncOpenAI", Boom)
    assert await child_safety.is_safe(["hello"], "k") is False


async def test_an_unsafe_buddy_reply_is_replaced_by_a_safe_one(monkeypatch):
    async def chat(*a, **k):
        return json.dumps({"met": [True], "praise": "something unsuitable", "question": "q"})

    async def is_safe(texts, key):
        return False

    monkeypatch.setattr(study_service, "_chat", chat)
    monkeypatch.setattr(child_safety, "is_safe", is_safe)
    fb = await adv._reflect_feedback("my answer is long enough", {"prompt": "why?", "rubric": ["gives a reason"]}, "middle", "k")
    assert fb["praise"] == "Thank you for sharing your idea. I liked reading it." and "unsuitable" not in json.dumps(fb)


# ─── the whole flow, through the API ─────────────────────────────────────────

async def test_nothing_starts_until_a_parent_says_yes(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db, consent=False)
    _fake_ai(monkeypatch)
    r = await client.get(_plan_url(kid), headers=D)
    assert r.status_code == 403 and r.json()["error"] == "CONSENT_REQUIRED"
    await client.post(f"{V1}/children/{kid['id']}/consent", headers=P, json={"agree": True})
    assert (await client.get(_plan_url(kid), headers=D)).status_code == 200
    await client.post(f"{V1}/children/{kid['id']}/consent", headers=P, json={"agree": False})  # a parent can take it back
    assert (await client.get(_plan_url(kid), headers=D)).status_code == 403


async def test_a_child_cannot_consent_for_themselves(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _world(client, db, consent=False)
    assert (await client.post(f"{V1}/children/{kid['id']}/consent", headers=D, json={"agree": True})).status_code in (401, 403)


async def test_another_family_cannot_see_this_childs_adventure(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    other = H(create_device_token((await _parent(db)).id))
    assert (await client.get(_plan_url(kid), headers=other)).status_code == 404


async def test_open_answer_finish_and_the_skill_moves(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    _fake_ai(monkeypatch)
    plan = (await client.get(_plan_url(kid), headers=D)).json()
    assert plan["total"] == 6 and plan["done"] == 0 and plan["buddy"]["name"] == "Pip" and plan["streak"] == 0
    maths = next(i for i in plan["items"] if i["type"] == "maths")

    view = (await client.get(f"{_plan_url(kid)}/{maths['id']}", headers=D)).json()
    assert [s["kind"] for s in view["steps"]] == ["short", "choice", "reflect"] and view["steps"][1]["choices"] == ["1/2", "1/4", "1/8"]
    blob = json.dumps(view)
    assert "answers" not in blob and "teach" not in blob and "rubric" not in blob and "Count up from 3" not in blob  # nothing that gives answers away

    # a wrong answer: a hint and another go; a right one: praise
    r = (await client.post(f"{_plan_url(kid)}/{maths['id']}/answer", headers=D, data={"step": 0, "text": "8"})).json()
    assert r["done"] is False and r["correct"] is False and r["hint"] == "Count up from 3."
    r = (await client.post(f"{_plan_url(kid)}/{maths['id']}/answer", headers=D, data={"step": 0, "text": "7"})).json()
    assert r["done"] is True and r["correct"] is True
    # a second miss shows the answer and explains it
    await client.post(f"{_plan_url(kid)}/{maths['id']}/answer", headers=D, data={"step": 1, "text": "1/8"})
    r = (await client.post(f"{_plan_url(kid)}/{maths['id']}/answer", headers=D, data={"step": 1, "text": "1/4"})).json()
    assert r["done"] is True and r["correct"] is False and r["answer"] == "1/2" and "biggest" in r["feedback"]
    # an open question is never "wrong": praise and one more question
    r = (await client.post(f"{_plan_url(kid)}/{maths['id']}/answer", headers=D, data={"step": 2, "text": "I counted up from three"})).json()
    assert r["done"] is True and r["kind"] == "reflect" and r["question"] and "wrong" not in r["feedback"].lower()

    fin = (await client.post(f"{_plan_url(kid)}/{maths['id']}/finish", headers=D)).json()
    assert fin["stars"] in (2, 3) and 0 < fin["score"] <= 1 and fin["skill"]["label"] and "growth" not in fin["praise"].lower()
    rows = (await db.execute(select(ChildSkill).where(ChildSkill.child_id == uuid.UUID(kid["id"])))).scalars().all()
    assert len(rows) == 1 and rows[0].observations == 1 and rows[0].mastery > 0  # the skill really moved, and was saved
    again = (await client.get(_plan_url(kid), headers=D)).json()
    assert again["done"] == 1 and again["stars"] == fin["stars"]
    assert (await client.post(f"{_plan_url(kid)}/{maths['id']}/finish", headers=D)).json()["already"] is True  # no double stars


async def test_finishing_early_is_a_gentle_409(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    _fake_ai(monkeypatch)
    plan = (await client.get(_plan_url(kid), headers=D)).json()
    item = plan["items"][1]
    await client.get(f"{_plan_url(kid)}/{item['id']}", headers=D)
    r = await client.post(f"{_plan_url(kid)}/{item['id']}/finish", headers=D)
    assert r.status_code == 409 and r.json()["error"] == "NOT_FINISHED"


async def test_a_worrying_answer_gets_a_fixed_kind_reply_and_a_note_for_the_parent(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    calls = []
    _fake_ai(monkeypatch, calls=calls)
    plan = (await client.get(_plan_url(kid), headers=D)).json()
    item = plan["items"][3]
    await client.get(f"{_plan_url(kid)}/{item['id']}", headers=D)
    before = len(calls)
    r = (await client.post(f"{_plan_url(kid)}/{item['id']}/answer", headers=D, data={"step": 2, "text": "nobody likes me at school"})).json()
    assert r["concern"] is True and r["feedback"] == child_safety.CHILD_REPLY and r["question"] is None
    assert "buddy_reply" not in calls[before:]  # the AI is not asked to improvise comfort
    growth = (await client.get(f"{V1}/children/{kid['id']}/growth", headers=P)).json()
    assert growth["flags"] and growth["flags"][0]["level"] == "note" and "nobody likes me" in growth["flags"][0]["text"]
    assert (await client.get(f"{V1}/children/{kid['id']}/growth", headers=D)).status_code in (401, 403)  # not for the child's tablet


async def test_a_serious_statement_points_the_parent_to_help(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    _fake_ai(monkeypatch)
    plan = (await client.get(_plan_url(kid), headers=D)).json()
    item = plan["items"][1]
    await client.get(f"{_plan_url(kid)}/{item['id']}", headers=D)
    await client.post(f"{_plan_url(kid)}/{item['id']}/answer", headers=D, data={"step": 2, "text": "he hits me"})
    note = (await client.get(f"{V1}/children/{kid['id']}/growth", headers=P)).json()["flags"][0]
    assert note["level"] == "high" and "CHILDLINE 1098" in note["text"]


async def test_the_feelings_check_in_scores_a_star_and_notices_a_heavy_week(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    plan = (await client.get(_plan_url(kid), headers=D)).json()
    r = await client.post(f"{_plan_url(kid)}/mood", headers=D, json={"mood": "worried"})
    assert r.status_code == 200 and "okay to feel worried" in r.json()["feedback"]
    again = (await client.get(_plan_url(kid), headers=D)).json()
    assert again["mood"] == "worried" and again["stars"] == 1 and again["items"][0]["status"] == "done"
    assert (await client.post(f"{_plan_url(kid)}/mood", headers=D, json={"mood": "jumpy"})).status_code == 422
    assert (await client.post(f"{_plan_url(kid)}/mood", headers=D, json={"mood": "happy"})).status_code == 200  # changing your mind is fine, and gives no second star
    assert (await client.get(_plan_url(kid), headers=D)).json()["stars"] == 1


async def test_three_heavy_days_in_a_row_leave_a_note(db: AsyncSession):
    c = await _child(db)
    for back in (2, 1):
        db.add(DailyPlan(child_id=c.id, day=date(2026, 11, 12) - timedelta(days=back), items=[], mood="sad", stars=0, flags=[]))
    await db.commit()
    plan = await adv.build_plan(db, c, date(2026, 11, 12))
    await adv.set_mood(db, c, plan, "worried")
    assert any(f["level"] == "mood" and "three days in a row" in f["text"] for f in plan.flags)
    plan2 = await adv.build_plan(db, c, date(2026, 11, 13))
    await adv.set_mood(db, c, plan2, "happy")
    assert plan2.flags == []


async def test_extras_are_capped_so_it_is_never_endless(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    _fake_ai(monkeypatch)
    for _ in range(adv.MAX_EXTRAS_PER_DAY):
        assert (await client.post(f"{_plan_url(kid)}/more", headers=D, json={"type": "explore"})).status_code == 200
    r = await client.post(f"{_plan_url(kid)}/more", headers=D, json={"type": "fun"})
    assert r.status_code == 409 and r.json()["error"] == "ENOUGH_FOR_TODAY"
    plan = (await client.get(_plan_url(kid), headers=D)).json()
    assert plan["can_add_more"] is False and plan["total"] == 6 + adv.MAX_EXTRAS_PER_DAY
    assert (await client.post(f"{_plan_url(kid)}/more", headers=D, json={"type": "maths"})).status_code in (409, 422)  # only the light kinds


async def test_an_activity_is_made_once_and_shared_between_children(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    other_kid = (await client.post(f"{V1}/children", headers=P, json={"name": "Ben", "grade": "5"})).json()
    await client.post(f"{V1}/children/{other_kid['id']}/consent", headers=P, json={"agree": True})
    calls = []
    _fake_ai(monkeypatch, calls=calls)
    after = []
    for k in (kid, other_kid):
        plan = (await client.get(_plan_url(k), headers=D)).json()
        assert (await client.get(f"{_plan_url(k)}/{plan['items'][2]['id']}", headers=D)).status_code == 200  # the same maths activity
        after.append(calls.count("make_activity"))
    assert after[0] <= 1 and after[1] == after[0]  # the second child reused it: no further AI call (the test database is shared, so the first may be cached too)


async def test_the_parent_sees_skills_streak_and_what_was_explored(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    _fake_ai(monkeypatch)
    plan = (await client.get(_plan_url(kid), headers=D)).json()
    for item in plan["items"][1:]:
        await client.get(f"{_plan_url(kid)}/{item['id']}", headers=D)
        r = await _finish_item(client, D, kid, item["id"], ["7", "1/2", "because it is easy"])
        assert r.status_code == 200, r.text
    g = (await client.get(f"{V1}/children/{kid['id']}/growth", headers=P)).json()
    assert g["band"] == "middle" and g["streak"] == 1 and g["stars"] >= 5
    assert [s["strand"] for s in g["strands"]] == list(skills.STRANDS)
    practised = [s for st in g["strands"] for s in st["skills"] if s["seen"]]
    assert len(practised) == 3 and all(s["mastery"] > 0 for s in practised)  # reading, maths and writing or speaking moved
    assert g["explored"] and g["consent"]["version"] == privacy_service.CONSENT_VERSION


def test_a_generated_activity_must_be_well_formed():
    good = _activity("maths")
    assert adv._clean_activity("maths", good)["steps"][0]["answers"] == ["7"]
    bad_choice = _activity("maths")
    bad_choice["steps"][1]["answers"] = ["not an option"]
    assert len(adv._clean_activity("maths", bad_choice)["steps"]) == 2  # the broken choice step is dropped, the rest kept
    assert adv._clean_activity("reading", {**_activity("reading"), "passage": "too short"}) is None  # a reading card needs a real passage
    only_open = _activity("fun")
    only_open["steps"] = [{"prompt": "a?", "kind": "reflect", "rubric": []}, {"prompt": "b?", "kind": "reflect", "rubric": []}]
    assert adv._clean_activity("fun", only_open) is None  # a quiz with nothing to check
    assert adv._clean_activity("maths", {"steps": "nope"}) is None and adv._clean_activity("maths", None) is None


# ─── privacy ─────────────────────────────────────────────────────────────────

async def test_the_family_can_see_everything_held_about_a_child(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    _fake_ai(monkeypatch)
    plan = (await client.get(_plan_url(kid), headers=D)).json()
    await client.post(f"{_plan_url(kid)}/mood", headers=D, json={"mood": "happy"})
    data = (await client.get(f"{V1}/children/{kid['id']}/export", headers=P)).json()
    assert data["child"]["name"] == "Asha" and data["consent"]["version"] == privacy_service.CONSENT_VERSION
    assert data["daily_plans"][0]["feeling"] == "happy" and "exported_at" in data
    assert (await client.get(f"{V1}/children/{kid['id']}/export", headers=D)).status_code in (401, 403)  # the child's tablet cannot export




async def test_the_parent_can_run_the_photo_sweep_now(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _world(client, db)
    r = await client.post(f"{V1}/family/privacy/purge-photos", headers=P)
    assert r.status_code == 200 and r.json()["retention_days"] == 30 and r.json()["deleted"] == 0
    assert (await client.post(f"{V1}/family/privacy/purge-photos", headers=D)).status_code in (401, 403)


# ─── the fact-check on what a child will believe ─────────────────────────────

async def _open(client, D, kid, type_, monkeypatch=None):
    plan = (await client.get(_plan_url(kid), headers=D)).json()
    item = next(i for i in plan["items"] if i["type"] == type_)
    return item, await client.get(f"{_plan_url(kid)}/{item['id']}", headers=D)


async def test_an_activity_with_a_factual_problem_is_remade_with_the_reviewers_notes(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    calls, seen = [], []
    # a fresh variant of the explore card each day is cached across the shared test database, so make this one unique
    monkeypatch.setattr(adv, "EXPLORE_TOPICS", [f"Unique topic {uuid.uuid4().hex}" for _ in range(30)])
    _fake_ai(monkeypatch, calls=calls, seen=seen, reviews=[{"ok": False, "problems": ["Many Inuit live in igloos is an overgeneralisation."]}, {"ok": True, "problems": []}])
    item, r = await _open(client, D, kid, "explore")
    assert r.status_code == 200
    assert calls.count("make_activity") == 2 and calls.count("fact_check") == 2  # remade once, then it passed
    second = [x for x in seen if x["purpose"] == "make_activity"][1]["user"]
    assert "reviewer found these problems" in second and "overgeneralisation" in second  # the model is told what to fix


async def test_an_activity_that_cannot_be_verified_is_not_served(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    tag = uuid.uuid4().hex  # unique to this test: the test database is shared, so other tests' cards must not count
    monkeypatch.setattr(adv, "EXPLORE_TOPICS", [f"Topic {tag} {i}" for i in range(30)])
    _fake_ai(monkeypatch, reviews=[{"ok": False, "problems": ["a wrong fact"]}])  # the reviewer keeps objecting
    item, r = await _open(client, D, kid, "explore")
    assert r.status_code == 503 and r.json()["error"] == "CONTENT_UNAVAILABLE"
    cached = (await db.execute(select(adv.ContentCache).where(adv.ContentCache.key.contains(tag)))).scalars().all()
    assert cached == []  # nothing unverified was kept for the next child


async def test_the_review_fails_closed_when_it_gives_no_usable_answer(monkeypatch):
    async def chat(*a, **k):
        return "not json"

    monkeypatch.setattr(study_service, "_chat", chat)
    assert await adv._review(_activity("maths"), "k")  # a non-empty list of problems

    async def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(study_service, "_chat", boom)
    assert await adv._review(_activity("maths"), "k") == ["the fact-check could not run"]


async def test_only_the_types_that_state_facts_or_answers_are_reviewed(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    calls = []
    monkeypatch.setattr(adv, "EXPLORE_TOPICS", [f"Unique topic {uuid.uuid4().hex}" for _ in range(30)])
    _fake_ai(monkeypatch, calls=calls)
    plan = (await client.get(_plan_url(kid), headers=D)).json()
    for item in plan["items"][1:]:
        before = len(calls)
        assert (await client.get(f"{_plan_url(kid)}/{item['id']}", headers=D)).status_code == 200
        reviewed = "fact_check" in calls[before:]
        generated = "make_activity" in calls[before:]
        if generated:  # a cache hit from an earlier test makes no calls at all, so only judge fresh generations
            assert reviewed == (item["type"] in adv.NEEDS_REVIEW), item["type"]


async def test_activities_get_enough_room_to_finish(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    seen = []
    monkeypatch.setattr(adv, "EXPLORE_TOPICS", [f"Unique topic {uuid.uuid4().hex}" for _ in range(30)])
    _fake_ai(monkeypatch, seen=seen)
    await _open(client, D, kid, "explore")
    made = [x for x in seen if x["purpose"] == "make_activity"]
    assert made and all(x["max_tokens"] >= 1200 for x in made)  # a 400 limit cut activities off mid-JSON in the first real run: 9 of 21 unusable


async def test_the_childs_name_never_reaches_the_ai(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    seen = []
    monkeypatch.setattr(adv, "EXPLORE_TOPICS", [f"Topic {uuid.uuid4().hex} {i}" for i in range(30)])
    _fake_ai(monkeypatch, seen=seen)
    plan = (await client.get(_plan_url(kid), headers=D)).json()
    for item in plan["items"][1:]:
        await client.get(f"{_plan_url(kid)}/{item['id']}", headers=D)
        await _finish_item(client, D, kid, item["id"], ["7", "1/2", "Asha thinks it is because it is easy"])  # even if the child types their own name
    assert seen, "the flow made no AI calls"
    # what the child TYPES is sent (that is how the buddy can reply); what the app adds on its own never includes the name
    for call in seen:
        assert "Asha" not in call["system"], call["purpose"]
        if call["purpose"] == "make_activity":
            assert "Asha" not in call["user"]
