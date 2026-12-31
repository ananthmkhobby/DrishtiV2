"""
The neighbourhood of pretend friends: ask a senior, help a junior, listen in first. The AI is mocked.
"""
import json
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.main import app
from app.models.adventure import ChildSkill, FriendChat
from app.security import create_device_token
from app.services import adventure_service as adv
from app.services import child_safety, friends_cast, friends_service, skills, study_service
from tests.test_family import V1, H, _parent, _setup

SCENE = {"title": "Why is half bigger?", "topic": "comparing fractions", "takeaway": "A bigger bottom number means smaller pieces.",
         "lines": [{"who": "junior", "text": "Four is bigger than two, so one quarter must be bigger than one half!"},
                   {"who": "senior", "text": "Hmm, what do you think happens when you cut a roti into four pieces instead of two?"},
                   {"who": "junior", "text": "The pieces get... smaller?"},
                   {"who": "senior", "text": "Right! More pieces means each piece is smaller. So which is bigger, a half or a quarter?"},
                   {"who": "junior", "text": "Ohh! A half is bigger. The bottom number counts the pieces!"}]}
SEED = {"question": "Why is one half bigger than one quarter if four is bigger than two?", "ambiguous": False,
        "clarified": "Why is one half bigger than one quarter if four is bigger than two?", "misconception": "thinks a bigger bottom number means a bigger fraction",
        "target_idea": "a bigger bottom number means more, smaller pieces", "good_points": ["pieces get smaller"]}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    fake = lambda: Settings(_env_file=None, skip_auth=False, openai_api_key="test-key")  # noqa: E731
    app.dependency_overrides[get_settings] = fake
    monkeypatch.setattr("app.routers.adventure.get_settings", fake)
    monkeypatch.setattr("app.routers.neighbourhood.get_settings", fake)
    yield
    app.dependency_overrides.pop(get_settings, None)


def _ai(monkeypatch, *, calls=None, seen=None, reply="Ohh, so a half is bigger?", gets_it=False, met=None, review=None, safe=True, seed=None, on_topic=True, lesson_seed=None):
    review_iter = iter(review or [{"ok": True, "problems": []}])
    topics = iter(on_topic if isinstance(on_topic, (list, tuple)) else [])
    last = {"v": {"ok": True, "problems": []}}

    async def chat(api_key, system, messages, model, temperature, timeout=40, purpose="study", max_tokens=400):
        if calls is not None:
            calls.append(purpose)
        if seen is not None:
            seen.append({"purpose": purpose, "system": system, "messages": messages, "model": model})
        if purpose == "fact_check":
            try:
                last["v"] = next(review_iter)
            except StopIteration:
                pass
            return json.dumps(last["v"])
        if purpose == "make_scene":
            return json.dumps(SCENE)
        if purpose == "make_question":
            return json.dumps(seed or SEED)
        if purpose == "make_lesson_question":
            return json.dumps(lesson_seed or SEED)
        if purpose == "friend_reply":
            ot = next(topics, True) if isinstance(on_topic, (list, tuple)) else on_topic
            return json.dumps({"reply": reply, "gets_it": gets_it, "on_topic": ot})
        if purpose == "judge_explanation":
            return json.dumps({"met": met if met is not None else [True, True, True, True, True]})
        return "{}"

    async def is_safe(texts, key):
        return safe

    monkeypatch.setattr(study_service, "_chat", chat)
    monkeypatch.setattr(child_safety, "is_safe", is_safe)


async def _world(client, db, consent=True):
    mum, P, kid, hw = await _setup(client, db)
    D = H(create_device_token(mum.id))
    if consent:
        await client.post(f"{V1}/children/{kid['id']}/consent", headers=P, json={"agree": True})
    return mum, P, D, kid


def _u(kid, path=""):
    return f"{V1}/kid/children/{kid['id']}/neighbourhood{path}"


async def _start(client, D, kid, friend, mode):
    return await client.post(_u(kid, f"/{friend}/start"), headers=D, json={"mode": mode})


async def _say(client, D, kid, chat_id, text):
    return await client.post(_u(kid, f"/chat/{chat_id}/say"), headers=D, data={"text": text})


# ─── the cast ────────────────────────────────────────────────────────────────

def test_the_cast_is_well_formed_and_invented():
    cast = friends_cast.CAST
    assert len({f.id for f in cast}) == len(cast) and len({f.x for f in cast}) == len(cast)
    xs = sorted(f.x for f in cast)
    assert all(b - a >= 6 for a, b in zip(xs, xs[1:])) and 0 <= xs[0] and xs[-1] <= friends_cast.STREET_X_MAX  # spread along the street, none on top of another
    assert {f.role for f in cast} == {"senior", "junior"}
    for f in cast:
        assert f.story and len(f.story.split()) >= 15 and f.voice and f.loves and f.place and f.home
        assert f.role == ("senior" if f.grade >= 7 else "junior")
        if f.role == "senior":
            assert f.knows
        else:
            assert f.asks_about and all(k in skills.BY_KEY for k in f.asks_about)
    assert "pretend friend" in friends_service.LABEL and "AI" in friends_service.LABEL and "Not a real child" in friends_service.LABEL


@pytest.mark.parametrize("grade", [None, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12])
def test_nobody_is_shown_out_of_role(grade):
    g = 4 if grade is None else grade
    for f in friends_cast.visible_for(grade):
        assert (f.role == "senior" and f.grade > g) or (f.role == "junior" and f.grade < g), (grade, f.id)


@pytest.mark.parametrize("text,expected", [
    ("call me on 9876543210", "contact"), ("my number is 98765 43210", "contact"), ("mail me a@b.com", "contact"), ("I live at 12 MG road", "contact"),
    ("my insta is x", "contact"), ("can we meet at the park?", "meet"), ("where do you live?", "meet"), ("come to my house", "meet"),
    ("1234567 is a seven digit number", None), ("The answer is 9876543", None), ("I like numbers like 100000 and 250000", None), ("I go to a big school", None),
])
def test_private_details_are_caught_and_big_numbers_are_not(text, expected):
    assert child_safety.private_details(text) == expected


# ─── the street ──────────────────────────────────────────────────────────────

async def test_the_street_needs_a_parents_yes(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db, consent=False)
    r = await client.get(_u(kid), headers=D)
    assert r.status_code == 403 and r.json()["error"] == "CONSENT_REQUIRED"


async def test_the_street_lists_friends_who_fit_the_child_and_says_they_are_pretend(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _world(client, db)  # a grade 5 child
    w = (await client.get(_u(kid), headers=D)).json()
    assert w["city"] == "Bengaluru" and w["note"] == "A made-up street" and w["chats_left"] == friends_service.MAX_CHATS_PER_DAY
    ids = {f["id"] for f in w["friends"]}
    assert {"kavya", "rohan", "farhan", "anjali", "ishaan", "zoya", "dev", "lakshmi"} <= ids  # the first eight are still there
    assert ids == {f.id for f in friends_cast.visible_for(5)} and len(ids) >= 18  # and the street has grown to three streets
    assert [s["name"] for s in w["streets"]] == ["Market Street", "Lake Road", "School Lane"]
    assert all(0 <= f["x"] <= friends_cast.STREET_X_MAX for f in w["friends"])
    assert all("pretend friend" in f["label"].lower() and "AI" in f["label"] for f in w["friends"])
    assert {f["can"] for f in w["friends"] if f["role"] == "senior"} == {"ask"} and {f["can"] for f in w["friends"] if f["role"] == "junior"} == {"help"}
    assert [f["x"] for f in w["friends"]] == sorted(f["x"] for f in w["friends"])


async def test_another_family_cannot_walk_this_childs_street(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _world(client, db)
    other = H(create_device_token((await _parent(db)).id))
    assert (await client.get(_u(kid), headers=other)).status_code == 404


# ─── listen in ───────────────────────────────────────────────────────────────

async def test_a_scene_is_made_once_checked_and_shared(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    calls = []
    _ai(monkeypatch, calls=calls)
    one = (await client.get(_u(kid, "/kavya/scene"), headers=D)).json()
    n = calls.count("make_scene")
    two = (await client.get(_u(kid, "/kavya/scene"), headers=D)).json()
    assert one == two and calls.count("make_scene") == n and n <= 1  # shared (the test database may already hold today's)
    assert one["lines"][0]["name"] in {f.name for f in friends_cast.CAST} and one["lines"][0]["emoji"] and "pretend friend" in one["label"].lower()
    assert {l["name"] for l in one["lines"]} >= {"Kavya"} and len({l["who"] for l in one["lines"]}) == 2  # a senior and a junior


async def test_a_scene_with_a_wrong_fact_is_remade_and_one_that_cannot_be_verified_is_not_shown(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    monkeypatch.setattr(friends_service, "_pair", lambda friend, on: (friends_cast.BY_ID["rohan"], friends_cast.BY_ID["lakshmi"]))
    seen = []
    _ai(monkeypatch, seen=seen, review=[{"ok": False, "problems": ["a wrong fact"]}] * 99)
    # a date no other test uses, so the shared cache starts empty for this pair
    import datetime as dt

    monkeypatch.setattr(adv, "today", lambda now=None: dt.date(2031, 3, 3))
    r = await client.get(_u(kid, "/rohan/scene"), headers=D)
    assert r.status_code == 503 and r.json()["error"] == "CONTENT_UNAVAILABLE"
    made = [s for s in seen if s["purpose"] == "make_scene"]
    assert len(made) == 2 and "reviewer found these problems" in made[1]["messages"][0]["content"]  # told what to fix, then gave up


async def test_unsafe_scene_content_is_never_shown(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    import datetime as dt

    monkeypatch.setattr(adv, "today", lambda now=None: dt.date(2031, 4, 4))
    _ai(monkeypatch, safe=False)
    r = await client.get(_u(kid, "/anjali/scene"), headers=D)
    assert r.status_code == 503


# ─── starting a chat ─────────────────────────────────────────────────────────

async def test_you_ask_a_senior_and_help_a_junior_and_nothing_else(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    _ai(monkeypatch)
    ask = (await _start(client, D, kid, "kavya", "ask")).json()
    assert ask["mode"] == "ask" and ask["turns"][0]["role"] == "friend" and "Kavya" in ask["turns"][0]["text"] and "homework" in ask["turns"][0]["text"]
    assert ask["turns_left"] == friends_service.MAX_CHILD_TURNS["ask"] and ask["can_finish"] is False
    assert (await _start(client, D, kid, "kavya", "help")).status_code == 422
    assert (await _start(client, D, kid, "ishaan", "ask")).status_code == 422
    assert (await _start(client, D, kid, "nobody", "ask")).status_code == 404


async def test_a_child_is_not_shown_friends_who_are_not_older_or_younger(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    _ai(monkeypatch)
    from app.models.child import Child

    child = await db.get(Child, uuid.UUID(kid["id"]))
    child.grade = "1"
    await db.commit()
    assert (await _start(client, D, kid, "dev", "help")).status_code == 404  # a grade-3 'junior' is older than a grade-1 child


async def test_a_juniors_question_is_made_once_and_the_answer_is_never_sent_to_the_child(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    calls = []
    _ai(monkeypatch, calls=calls)
    r = (await _start(client, D, kid, "dev", "help")).json()
    assert r["turns"][0]["text"] == SEED["question"] and r["mode"] == "help"
    blob = json.dumps(r)
    assert SEED["target_idea"] not in blob and SEED["misconception"] not in blob and "clarified" not in blob
    # a second child on the same day gets the same question without another AI call
    kid2 = (await client.post(f"{V1}/children", headers=P, json={"name": "Ben", "grade": "5"})).json()
    await client.post(f"{V1}/children/{kid2['id']}/consent", headers=P, json={"agree": True})
    before = calls.count("make_question")
    assert (await _start(client, D, kid2, "dev", "help")).status_code == 200 and calls.count("make_question") == before


async def test_starting_again_returns_the_same_chat_and_three_chats_is_the_daily_limit(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    _ai(monkeypatch)
    a = (await _start(client, D, kid, "kavya", "ask")).json()
    again = (await _start(client, D, kid, "kavya", "ask")).json()
    assert a["id"] == again["id"]  # not a second chat, and not counted twice
    await _start(client, D, kid, "rohan", "ask")
    await _start(client, D, kid, "ishaan", "help")
    r = await _start(client, D, kid, "farhan", "ask")
    assert r.status_code == 409 and r.json()["error"] == "ENOUGH_FOR_TODAY"
    assert (await client.get(_u(kid), headers=D)).json()["chats_left"] == 0


# ─── talking ─────────────────────────────────────────────────────────────────

async def test_the_senior_answers_in_character_with_the_rules_first_and_no_childs_name(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    seen = []
    _ai(monkeypatch, seen=seen, reply="Okay so here's my trick: think of garlands. How many are in two bunches of five?")
    chat = (await _start(client, D, kid, "kavya", "ask")).json()
    r = (await _say(client, D, kid, chat["id"], "How do I multiply 6 by 7?")).json()
    assert r["reply"].startswith("Okay so here's my trick") and r["friend_name"] == "Kavya" and r["turns_left"] == friends_service.MAX_CHILD_TURNS["ask"] - 1
    call = next(s for s in seen if s["purpose"] == "friend_reply")
    sys = call["system"]
    assert sys.index("HARD RULES") < sys.index("YOUR NAME: Kavya")  # the fixed rules come before the persona
    assert "pretend friend" in sys and "Never use their name" in sys and "Asha" not in sys
    assert call["messages"][-1] == {"role": "user", "content": "How do I multiply 6 by 7?"} and call["model"] == "gpt-4o-mini"


async def test_the_whole_conversation_is_remembered_between_turns(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    seen = []
    _ai(monkeypatch, seen=seen)
    chat = (await _start(client, D, kid, "rohan", "ask")).json()
    await _say(client, D, kid, chat["id"], "why do bikes have gears?")
    await _say(client, D, kid, chat["id"], "so low gear is for hills?")
    calls = [s for s in seen if s["purpose"] == "friend_reply"]
    roles = [m["role"] for m in calls[1]["messages"]]
    assert roles == ["assistant", "user", "assistant", "user"] and calls[1]["messages"][1]["content"] == "why do bikes have gears?"


async def test_a_junior_only_gets_it_when_the_ai_says_the_child_explained_it(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    seen = []
    _ai(monkeypatch, seen=seen, reply="Ohh! More pieces means smaller pieces!", gets_it=True)
    chat = (await _start(client, D, kid, "dev", "help")).json()
    r = (await _say(client, D, kid, chat["id"], "If you cut it into more pieces, each piece is smaller")).json()
    assert r["gets_it"] is True
    persona = next(s for s in seen if s["purpose"] == "friend_reply")["system"]
    assert SEED["target_idea"] in persona and "never say it first" in persona  # the model knows it, the child never sees it
    # a senior can never "get it": that flag only exists for the HELP role
    chat2 = (await _start(client, D, kid, "kavya", "ask")).json()
    assert (await _say(client, D, kid, chat2["id"], "hello")).json()["gets_it"] is False


async def test_the_turn_limit_ends_a_chat_politely(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    _ai(monkeypatch)
    chat = (await _start(client, D, kid, "ishaan", "help")).json()
    for i in range(friends_service.MAX_CHILD_TURNS["help"]):
        assert (await _say(client, D, kid, chat["id"], f"turn {i}")).status_code == 200
    r = await _say(client, D, kid, chat["id"], "one more")
    assert r.status_code == 409 and r.json()["error"] == "CHAT_FULL"
    assert (await client.post(_u(kid, f"/chat/{chat['id']}/finish"), headers=D)).status_code == 200  # but they can still finish and get their stars


async def test_an_empty_message_and_an_unknown_chat_are_gentle_errors(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    _ai(monkeypatch)
    chat = (await _start(client, D, kid, "kavya", "ask")).json()
    assert (await _say(client, D, kid, chat["id"], "   ")).status_code == 422
    assert (await _say(client, D, kid, uuid.uuid4(), "hi")).status_code == 404


async def test_an_unsafe_reply_is_replaced_by_a_safe_line(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    _ai(monkeypatch, reply="something unsuitable", safe=False)
    chat = (await _start(client, D, kid, "kavya", "ask")).json()
    r = (await _say(client, D, kid, chat["id"], "tell me about fractions")).json()
    assert r["reply"] == friends_service._FALLBACK_LINE and "unsuitable" not in json.dumps(r)


# ─── safety ──────────────────────────────────────────────────────────────────

async def test_private_details_never_reach_the_ai_or_the_transcript(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    calls = []
    _ai(monkeypatch, calls=calls)
    chat = (await _start(client, D, kid, "kavya", "ask")).json()
    before = calls.count("friend_reply")
    r = (await _say(client, D, kid, chat["id"], "my number is 9876543210, call me")).json()
    assert r["private"] is True and r["reply"] == child_safety.PRIVACY_REPLY and calls.count("friend_reply") == before  # no AI call
    row = (await db.execute(select(FriendChat).where(FriendChat.id == uuid.UUID(chat["id"])))).scalars().first()
    assert "9876543210" not in json.dumps(row.turns) and child_safety.PRIVATE_PLACEHOLDER in json.dumps(row.turns)
    assert row.flags == []  # sharing a number is a safety lesson, not an alarm


async def test_asking_a_pretend_friend_to_meet_leaves_a_calm_note_for_the_parent(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    _ai(monkeypatch)
    chat = (await _start(client, D, kid, "kavya", "ask")).json()
    await _say(client, D, kid, chat["id"], "can we meet at the park tomorrow?")
    g = (await client.get(f"{V1}/children/{kid['id']}/growth", headers=P)).json()
    assert g["flags"] and "pretend" in g["flags"][0]["text"] and "cannot meet" in g["flags"][0]["text"] and g["flags"][0]["level"] == "note"


async def test_worrying_words_get_a_fixed_kind_reply_and_a_note(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    calls = []
    _ai(monkeypatch, calls=calls)
    chat = (await _start(client, D, kid, "anjali", "ask")).json()
    before = calls.count("friend_reply")
    r = (await _say(client, D, kid, chat["id"], "he hits me every day")).json()
    assert r["concern"] is True and r["reply"] == child_safety.CHILD_REPLY and calls.count("friend_reply") == before
    g = (await client.get(f"{V1}/children/{kid['id']}/growth", headers=P)).json()
    assert g["flags"][0]["level"] == "high" and "CHILDLINE 1098" in g["flags"][0]["text"]


# ─── finishing, and what helping a junior earns ──────────────────────────────

async def test_finishing_a_chat_with_a_senior_is_friendly_and_unscored(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    _ai(monkeypatch)
    chat = (await _start(client, D, kid, "kavya", "ask")).json()
    assert (await client.post(_u(kid, f"/chat/{chat['id']}/finish"), headers=D)).status_code == 409  # say something first
    await _say(client, D, kid, chat["id"], "what is a fraction?")
    r = (await client.post(_u(kid, f"/chat/{chat['id']}/finish"), headers=D)).json()
    assert r["mode"] == "ask" and r["stars"] == 0 and r["score"] is None and "Kavya" in r["praise"]
    assert (await _say(client, D, kid, chat["id"], "more?")).status_code == 409  # finished
    assert (await client.post(_u(kid, f"/chat/{chat['id']}/finish"), headers=D)).json()["already"] is True


async def test_helping_a_junior_is_scored_against_a_rubric_and_moves_the_explaining_skill(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    _ai(monkeypatch, gets_it=True, met=[True, True, False, True])
    chat = (await _start(client, D, kid, "dev", "help")).json()
    await _say(client, D, kid, chat["id"], "More pieces means each piece is smaller, like cutting a roti")
    r = (await client.post(_u(kid, f"/chat/{chat['id']}/finish"), headers=D)).json()
    assert r["mode"] == "help" and r["gets_it"] is True and r["stars"] == 2 and r["score"] == 0.75
    assert [c["met"] for c in r["criteria"]] == [True, True, False, True] and len(r["criteria"]) == 4  # not ambiguous: no 'asked what you meant' item
    assert "helped Dev" in r["praise"] and r["skill"]["label"] == "Explaining your thinking"
    row = (await db.execute(select(ChildSkill).where(ChildSkill.child_id == uuid.UUID(kid["id"]), ChildSkill.skill_key == "communication.middle.explain"))).scalars().first()
    assert row is not None and row.observations == 1 and row.mastery > 0


async def test_a_friend_who_really_understood_is_never_scored_below_a_fair_floor(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    _ai(monkeypatch, gets_it=True, met=[False, False, False, False])
    chat = (await _start(client, D, kid, "zoya", "help")).json()
    await _say(client, D, kid, chat["id"], "just think about it")
    r = (await client.post(_u(kid, f"/chat/{chat['id']}/finish"), headers=D)).json()
    assert r["score"] == 0.6 and r["stars"] == 2  # the friend got it, and that was the whole point


async def test_a_vague_question_adds_a_clarifying_criterion_and_credits_asking_what_they_meant(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    vague = {**SEED, "question": "Which one is more?", "ambiguous": True}
    _ai(monkeypatch, seed=vague, met=[True, True, True, True, True])
    # a seed that no other test used, so the shared cache does not hide it
    import datetime as dt

    monkeypatch.setattr(adv, "today", lambda now=None: dt.date(2031, 5, 5))
    chat = (await _start(client, D, kid, "lakshmi", "help")).json()
    assert chat["ambiguous"] is True and chat["turns"][0]["text"] == "Which one is more?"
    await _say(client, D, kid, chat["id"], "What do you mean? More of what?")
    r = (await client.post(_u(kid, f"/chat/{chat['id']}/finish"), headers=D)).json()
    assert len(r["criteria"]) == 5 and r["criteria"][-1]["text"].startswith("asked what the friend meant") and r["criteria"][-1]["met"] is True
    ask_row = (await db.execute(select(ChildSkill).where(ChildSkill.child_id == uuid.UUID(kid["id"]), ChildSkill.skill_key == "communication.middle.question"))).scalars().first()
    assert ask_row is not None and ask_row.observations == 1  # asking a good question is a skill of its own


# ─── the parent ──────────────────────────────────────────────────────────────

async def test_the_parent_can_read_every_chat_and_the_child_cannot(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    _ai(monkeypatch, reply="Here's my trick, think about garlands.")
    chat = (await _start(client, D, kid, "kavya", "ask")).json()
    await _say(client, D, kid, chat["id"], "how do I multiply 6 by 7?")
    g = (await client.get(f"{V1}/children/{kid['id']}/growth", headers=P)).json()
    t = g["friend_chats"][0]
    assert t["friend"] == "Kavya" and t["mode"] == "ask" and [x["role"] for x in t["turns"]] == ["friend", "child", "friend"]
    assert t["turns"][1]["text"] == "how do I multiply 6 by 7?"
    assert (await client.get(f"{V1}/children/{kid['id']}/growth", headers=D)).status_code in (401, 403)


async def test_chats_are_in_the_export_and_removed_by_erase(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _world(client, db)
    _ai(monkeypatch)
    chat = (await _start(client, D, kid, "kavya", "ask")).json()
    await _say(client, D, kid, chat["id"], "what is a fraction?")
    data = (await client.get(f"{V1}/children/{kid['id']}/export", headers=P)).json()
    assert data["friend_chats"] and data["friend_chats"][0]["turns"][1]["text"] == "what is a fraction?"
    counts = (await client.delete(f"{V1}/children/{kid['id']}/data", headers=P)).json()
    assert counts["friend_chats"] == 1
    assert (await client.get(f"{V1}/children/{kid['id']}/export", headers=P)).json()["friend_chats"] == []
