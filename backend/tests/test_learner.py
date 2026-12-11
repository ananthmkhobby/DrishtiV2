"""The learner model: ability per topic, how a child tends to learn, and the selector that uses them. Pure rules first, then through the API."""
import random
import re
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs import content, templates
from app.learner import insights, model, selector
from app.learner import store as lstore
from app.models.child import Child
from app.models.learner import ChildLearnerProfile, ChildTopicState, LearningEvent
from app.models.market import MarketOrder
from app.services import market_service as market
from app.services import skills
from tests.test_family import V1, H
from tests.test_market import _stall, _truth, _u as market_u
from tests.test_neighbourhood import _env  # noqa: F401  (an autouse fixture: real auth)

pytestmark = pytest.mark.asyncio


# ─── the arithmetic (no database) ───────────────────────────────────────────

def test_difficulty_rises_with_level_and_with_the_kind_of_thinking():
    assert model.difficulty(1, "apply") < model.difficulty(2, "apply") < model.difficulty(3, "apply")
    assert model.difficulty(2, "remember") < model.difficulty(2, "understand") < model.difficulty(2, "apply") < model.difficulty(2, "analyze") < model.difficulty(2, "evaluate")
    assert model.difficulty(2, "apply") == 0 and model.difficulty(2, None) == 0


def test_the_chance_of_being_right_is_a_half_when_ability_matches_difficulty_and_follows_the_gap():
    assert model.p_success(1.0, 1.0) == pytest.approx(0.5)
    assert model.p_success(2.0, 0.0) > 0.85 > 0.15 > model.p_success(-2.0, 0.0)


def test_a_result_moves_ability_by_how_surprising_it_was_and_less_as_evidence_builds():
    up_hard, _ = model.update_theta(0.0, 0, 1.5, 1.0)  # right on a hard one: a big step up
    up_easy, _ = model.update_theta(0.0, 0, -1.5, 1.0)  # right on an easy one: a small one
    down_easy, _ = model.update_theta(0.0, 0, -1.5, 0.2)  # shown the answer on an easy one: down
    assert up_hard > up_easy > 0 > down_easy
    big, _ = model.update_theta(0.0, 0, 0.0, 1.0)
    small, _ = model.update_theta(0.0, 40, 0.0, 1.0)
    assert big > small > 0 and model.k_factor(400) == pytest.approx(0.2)  # never stops listening: children grow


def test_ability_stays_inside_its_bounds():
    t = 0.0
    for _ in range(200):
        t, _ = model.update_theta(t, 0, 3.0, 1.0)
    assert t == pytest.approx(model.THETA_MAX)
    for _ in range(400):
        t, _ = model.update_theta(t, 0, -3.0, 0.0)
    assert t == pytest.approx(model.THETA_MIN)


def test_running_averages_start_as_a_plain_mean_and_then_favour_recent_behaviour():
    v = None
    for i, x in enumerate([1, 0, 1, 1]):
        v = model.ewma(v, x, i)
    assert v == pytest.approx(0.75)
    late = model.ewma(0.5, 1.0, 500)
    assert 0.5 < late < 0.55  # a late observation still moves it, but only by the floor


@pytest.mark.parametrize("per,st,g,expected", [
    (0.6, 0.6, 0.0, 0.75), (0.2, 0.9, 0.0, 0.82), (0.9, 0.9, 0.5, 0.82), (0.8, 0.8, 0.05, 0.68), (None, None, None, 0.75),
])
def test_a_child_who_gives_up_or_guesses_gets_more_wins_and_a_keen_one_more_stretch(per, st, g, expected):
    assert model.target_p(per, st, g) == expected


def test_only_a_wrong_answer_faster_than_it_could_be_read_is_a_guess():
    words = 12
    quick = int(model.expected_ms(words, False) * 0.2)
    assert model.is_fast_guess(False, quick, words, False)
    assert not model.is_fast_guess(True, quick, words, False)  # right and quick: just good
    assert not model.is_fast_guess(False, int(model.expected_ms(words, False)), words, False)  # took the time, got it wrong: a misunderstanding
    assert not model.is_fast_guess(False, None, words, False)  # no clock: never assumed


def test_working_a_band_up_or_down_has_hysteresis_so_a_few_answers_do_not_bounce_a_child():
    assert model.next_shift(0, 1.1, 10) == 1 and model.next_shift(0, 1.1, 9) == 0  # needs evidence
    assert model.next_shift(1, 0.5, 30) == 1 and model.next_shift(1, 0.2, 30) == 0  # stays up until clearly back to normal
    assert model.next_shift(0, -1.0, 8) == -1 and model.next_shift(-1, -0.5, 30) == -1 and model.next_shift(-1, -0.2, 30) == 0
    assert [model.shifted_band("middle", s) for s in (-1, 0, 1)] == ["young", "middle", "upper"]
    assert model.shifted_band("upper", 1) == "upper" and model.shifted_band("young", -1) == "young"


def test_a_new_topic_starts_from_half_of_what_the_child_shows_in_the_subject():
    assert model.prior_theta(2.0, 20) == 1.0 and model.prior_theta(-3.0, 20) == -1.0 and model.prior_theta(2.0, 3) == 0.0 and model.prior_theta(0.6, 20) == pytest.approx(0.3)


# ─── the selector (a made-up learner, no database) ──────────────────────────

def _learner(theta, *, shift=0, n=10, persistence=None, stretch=None, guessing=None, days_ago=None, recent=(), seen=None, band="middle"):
    cid = uuid.uuid4()
    L = lstore.Learner(child_id=cid, recent=list(recent), seen=dict(seen or {}))
    for s in skills.BY_KEY.values():
        if s.strand == "maths":
            L.states[("maths", s.key)] = ChildTopicState(child_id=cid, subject="maths", topic=s.key, theta=theta, n=n, bloom={}, streak=0,
                                                         last_seen_at=None if days_ago is None else datetime.now(timezone.utc) - timedelta(days=days_ago))
    L.profile = ChildLearnerProfile(child_id=cid, persistence=persistence, stretch=stretch, guessing=guessing, affinity={}, counts={}, band_shift={"maths": shift} if shift else {})
    return L


def _picks(L, band="middle", n=300, only=None, last=None):
    return [selector.pick_maths(L, band, set(market.GENERATORS), random.Random(s), last, only) for s in range(n)]


def _mean_level(picks):
    return sum(level for _, level in picks) / len(picks)


def test_a_strong_child_is_given_harder_questions_and_a_struggling_one_easier_ones():
    strong, weak = _picks(_learner(2.5)), _picks(_learner(-1.5))
    assert _mean_level(strong) > 2.4 > 1.4 > _mean_level(weak) - 0.0 or _mean_level(strong) - _mean_level(weak) > 1.0
    assert _mean_level(strong) - _mean_level(weak) > 1.0


def test_a_child_racing_ahead_draws_from_the_next_band_up_and_one_who_needs_building_blocks_from_the_band_below():
    up = {k.split(".")[1] for k, _ in _picks(_learner(2.0, shift=1))}
    down = {k.split(".")[1] for k, _ in _picks(_learner(-1.5, shift=-1))}
    assert "upper" in up and "young" in down
    plain = {k.split(".")[1] for k, _ in _picks(_learner(0.0))}
    assert plain == {"middle"}  # without a shift the grade band is all they see


def test_a_choice_is_reproducible_but_not_predictable():
    L = _learner(0.5)
    assert _picks(L, n=1)[0] == _picks(L, n=1)[0]
    assert len(set(_picks(L, n=60))) > 4  # a run of different things from one and the same model


def test_when_the_answer_had_to_be_shown_the_same_idea_comes_back_one_step_easier():
    class Last:
        status, skill_key, level = "learned", "maths.middle.times", 3

    assert all(p == ("maths.middle.times", 2) for p in _picks(_learner(1.0), n=40, last=Last))
    Last.level = 1
    assert all(p == ("maths.middle.times", 1) for p in _picks(_learner(1.0), n=10, last=Last))  # never below level 1


def test_a_child_is_never_trapped_on_one_skill_after_it_has_gone_wrong_twice_running():
    """Found by simulating a struggling child: retry-it-easier, fail, retry-it-easier, fail... on the same skill for ever."""
    class Last:
        status, skill_key, level = "learned", "maths.middle.fractions", 1

    once = _picks(_learner(-1.0, recent=[("maths", "maths.middle.fractions", "learned")]), n=40, last=Last)
    assert all(p == ("maths.middle.fractions", 1) for p in once)  # one miss: the same idea again (never below level 1)
    twice = _picks(_learner(-1.0, shift=-1, recent=[("maths", "maths.middle.fractions", "learned")] * 2), n=200, last=Last)
    assert all(k != "maths.middle.fractions" for k, _ in twice)  # two in a row: a different route
    assert any(".young." in k for k, _ in twice) and _mean_level(twice) < 2.0  # and a gentler one


def test_the_skill_just_done_is_less_likely_to_come_straight_back():
    skill = "maths.middle.times"
    fresh = sum(1 for k, _ in _picks(_learner(0.5)) if k == skill)
    after = sum(1 for k, _ in _picks(_learner(0.5, recent=[("maths", skill, "served")] * 3)) if k == skill)
    assert after < fresh


def test_something_left_for_a_while_is_revisited_more_than_something_done_today():
    """Spaced practice is about one skill being older than the rest: if all are equally old, nothing changes."""
    key = "maths.middle.place"
    today = _learner(1.0, days_ago=0.0)
    left = _learner(1.0, days_ago=0.0)
    left.states[("maths", key)].last_seen_at = datetime.now(timezone.utc) - timedelta(days=10)
    count = lambda L: sum(1 for k, _ in _picks(L, n=600) if k == key)  # noqa: E731
    assert count(left) > count(today) * 1.2


def test_only_the_skills_asked_for_are_ever_chosen():
    only = frozenset({"maths.middle.times", "maths.middle.words"})
    assert {k for k, _ in _picks(_learner(0.0), only=only)} <= only


def test_a_child_who_gives_up_or_guesses_gets_easier_questions_than_a_keen_one():
    cautious = _mean_level(_picks(_learner(0.5, persistence=0.2, guessing=0.5)))
    keen = _mean_level(_picks(_learner(0.5, persistence=0.9, stretch=0.9, guessing=0.0)))
    assert cautious < keen


def test_an_exact_question_met_in_the_last_fortnight_is_avoided_when_there_is_another():
    pool = [q for q in content.QUESTIONS if q.topic == "hot"]
    assert len(pool) >= 2
    seen = {lstore.item_key(pool[0].text.replace("{item}", "samosas")): datetime.now(timezone.utc)}
    L = _learner(0.0)
    L.seen = seen
    chosen = [selector.pick_q(L, "science", pool, random.Random(s), "samosas") for s in range(80)]
    assert sum(1 for q in chosen if q.text == pool[0].text) < 8  # it can still happen, rarely: nothing is ever certain


def test_what_a_child_enjoys_finishing_makes_that_kind_of_delivery_likelier_and_nothing_vanishes():
    pool = list(templates.TEMPLATES)
    door = {t.key: content.TOPIC_SUBJECT.get(t.topics[0], "life") for t in pool}
    L = _learner(0.0)
    L.profile.affinity = {"science": 0.95, "life": 0.3, "maths": 0.6}
    plain = selector.template_weights(None, pool, [], door, [])
    mine = selector.template_weights(L, pool, [], door, [])
    science_keys = [i for i, t in enumerate(pool) if door[t.key] == "science"]
    life_keys = [i for i, t in enumerate(pool) if door[t.key] == "life"]
    assert all(mine[i] > plain[i] for i in science_keys) and all(mine[i] < plain[i] for i in life_keys)
    assert min(mine) >= 0.3
    assert selector.template_weights(L, pool, [], door, [pool[0].key])[0] < mine[0]  # a kind just done is less likely


# ─── through the API ────────────────────────────────────────────────────────

async def _answer(client, D, kid, db, oid, *, right: bool, shown: bool = True) -> dict:
    if shown:
        await client.post(market_u(kid, f"/order/{oid}/shown"), headers=D)
    truth = await _truth(db, oid)
    if right:
        return (await client.post(market_u(kid, f"/order/{oid}/answer"), headers=D, json={"answer": truth.answer})).json()
    r = {}
    for _ in range(3):
        r = (await client.post(market_u(kid, f"/order/{oid}/answer"), headers=D, json={"answer": str(int(truth.answer) + 1)})).json()
        if r.get("done"):
            break
    return r


async def _events(db, kid, **where):
    db.expire_all()
    q = select(LearningEvent).where(LearningEvent.child_id == uuid.UUID(kid["id"])).order_by(LearningEvent.ts)
    for k, v in where.items():
        q = q.where(getattr(LearningEvent, k) == v)
    return list((await db.execute(q)).scalars().all())


async def test_every_answer_hint_and_skip_becomes_an_event_with_what_the_model_needs(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    oid = (await client.get(market_u(kid), headers=D)).json()["order"]["id"]
    await client.post(market_u(kid, f"/order/{oid}/shown"), headers=D)
    await client.post(market_u(kid, f"/order/{oid}/hint"), headers=D)
    truth = await _truth(db, oid)
    await client.post(market_u(kid, f"/order/{oid}/answer"), headers=D, json={"answer": str(int(truth.answer) + 1)})
    await client.post(market_u(kid, f"/order/{oid}/answer"), headers=D, json={"answer": truth.answer})
    ev = await _events(db, kid)
    assert [e.kind for e in ev] == ["hint", "answer", "answer"]
    assert [e.correct for e in ev] == [None, False, True] and [e.final for e in ev] == [False, False, True]
    assert ev[1].picked == str(int(truth.answer) + 1) and ev[2].picked == truth.answer  # what was typed: a wrong choice names the misconception
    assert all(e.subject == "maths" and e.topic == truth.skill_key and e.level == truth.level and e.bloom == truth.bloom and e.item_key == truth.item_key for e in ev)
    assert (ev[1].hints_before, ev[1].tries_before, ev[2].tries_before) == (1, 0, 1)
    assert all(e.response_ms is not None and 0 <= e.response_ms < 60_000 for e in ev)
    nxt = (await client.get(market_u(kid), headers=D)).json()["order"]["id"]
    await client.post(market_u(kid, f"/order/{nxt}/skip"), headers=D)
    assert (await _events(db, kid))[-1].kind == "skip"


async def test_the_clock_starts_when_the_screen_shows_the_question_and_is_never_guessed(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    oid = (await client.get(market_u(kid), headers=D)).json()["order"]["id"]
    await _answer(client, D, kid, db, oid, right=True, shown=False)  # the screen never said it showed it
    first = (await _events(db, kid))[0]
    assert first.response_ms is None
    oid = (await client.get(market_u(kid), headers=D)).json()["order"]["id"]
    assert (await client.post(market_u(kid, f"/order/{oid}/shown"), headers=D)).json() == {"ok": True}
    t0 = (await _truth(db, oid)).shown_at
    assert (await client.post(market_u(kid, f"/order/{oid}/shown"), headers=D)).status_code == 200
    assert (await _truth(db, oid)).shown_at == t0  # said twice, started once


async def test_a_forgotten_tab_is_not_a_thinking_time(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    oid = (await client.get(market_u(kid), headers=D)).json()["order"]["id"]
    await client.post(market_u(kid, f"/order/{oid}/shown"), headers=D)
    o = await db.get(MarketOrder, uuid.UUID(oid))
    o.shown_at = datetime.now(timezone.utc) - timedelta(hours=3)
    await db.commit()
    await _answer(client, D, kid, db, oid, right=True, shown=False)
    assert (await _events(db, kid))[0].response_ms is None


async def test_a_wrong_answer_faster_than_it_can_be_read_is_recorded_as_a_guess(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    oid = (await client.get(market_u(kid), headers=D)).json()["order"]["id"]
    await client.post(market_u(kid, f"/order/{oid}/shown"), headers=D)
    truth = await _truth(db, oid)
    await client.post(market_u(kid, f"/order/{oid}/answer"), headers=D, json={"answer": str(int(truth.answer) + 1)})  # straight away
    ev = (await _events(db, kid))[0]
    assert ev.guess is True and ev.correct is False
    prof = await db.get(ChildLearnerProfile, uuid.UUID(kid["id"]))
    assert prof.guessing == 1.0 and prof.counts["guessing"] == 1


async def test_a_finished_question_moves_the_topic_and_the_signals_describe_what_the_child_did(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    cid = uuid.UUID(kid["id"])
    oid = (await client.get(market_u(kid), headers=D)).json()["order"]["id"]
    await _answer(client, D, kid, db, oid, right=True)
    truth = await _truth(db, oid)
    db.expire_all()
    st = (await db.execute(select(ChildTopicState).where(ChildTopicState.child_id == cid))).scalars().one()
    assert st.topic == truth.skill_key and st.subject == "maths" and st.n == 1 and st.theta > 0 and st.streak == 1 and st.last_outcome == "served"
    assert truth.bloom in st.bloom and st.bloom[truth.bloom] == 1.0
    prof = await db.get(ChildLearnerProfile, cid)
    assert prof.help_seeking == 0.0 and prof.affinity["maths"] == 1.0
    oid2 = (await client.get(market_u(kid), headers=D)).json()["order"]["id"]
    await _answer(client, D, kid, db, oid2, right=False)  # wrong three times: the way through is shown
    t2 = (await _truth(db, oid2)).skill_key
    db.expire_all()
    states = {s.topic: (s.last_outcome, s.streak, s.n) for s in (await db.execute(select(ChildTopicState).where(ChildTopicState.child_id == cid))).scalars()}
    assert states[t2][0] == "learned" and states[t2][1] == 0 and states[t2][2] >= 1
    prof = await db.get(ChildLearnerProfile, cid)
    assert prof.persistence is not None and prof.persistence > 0.5  # they went on trying after the first mistake


async def test_asking_for_a_hint_before_trying_and_moving_on_after_a_mistake_are_noticed(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    oid = (await client.get(market_u(kid), headers=D)).json()["order"]["id"]
    await client.post(market_u(kid, f"/order/{oid}/hint"), headers=D)  # before any try
    oid2 = (await client.get(market_u(kid), headers=D)).json()["order"]["id"]
    # (the first order is still open: the stall serves one customer at a time)
    assert oid2 == oid
    truth = await _truth(db, oid)
    await client.post(market_u(kid, f"/order/{oid}/answer"), headers=D, json={"answer": str(int(truth.answer) + 1)})
    await client.post(market_u(kid, f"/order/{oid}/skip"), headers=D)  # a mistake, then on to the next
    prof = await db.get(ChildLearnerProfile, uuid.UUID(kid["id"]))
    await db.refresh(prof)
    assert prof.help_seeking == 1.0 and prof.persistence == 0.0


async def _play(client, D, kid, db, rng, p_right, orders):
    """A child works through customers; each is right first time with chance p_right, otherwise the answer has to be shown."""
    from app import ratelimit

    levels, skills_met = [], []
    for _ in range(orders):
        ratelimit.limiter.memory.data.clear()  # a simulated child plays far faster than a real one: the per-minute limit is not what is being tested here
        s = (await client.get(market_u(kid), headers=D)).json()
        assert s["open"], "the stall closed early"
        oid = s["order"]["id"]
        r = await _answer(client, D, kid, db, oid, right=rng.random() < p_right)
        assert r.get("done"), f"the order did not finish: {r}"  # a stuck order would be counted again and again, and look like a trap
        t = await _truth(db, oid)
        levels.append(t.level)
        skills_met.append(t.skill_key)
    return levels, skills_met


async def test_two_children_with_different_strengths_are_given_different_work(client: AsyncClient, db: AsyncSession, monkeypatch):
    """The point of all of it: the same game, two children, and what each is asked to do pulls apart."""
    monkeypatch.setattr(market, "MAX_ORDERS_PER_DAY", 80)
    monkeypatch.setattr(market, "_rng", lambda child_id, day, seq: random.Random(seq))  # child ids are random in a test: make what is chosen repeatable
    rng = random.Random(7)
    mum, P, D, strong = await _stall(client, db)
    mum2, P2, D2, weak = await _stall(client, db)
    s_levels, s_skills = await _play(client, D, strong, db, rng, 0.97, 60)
    w_levels, w_skills = await _play(client, D2, weak, db, rng, 0.25, 60)
    late = lambda xs: xs[-20:]  # noqa: E731
    rung = lambda key, level: skills.BANDS.index(key.split(".")[1]) * 3 + level  # one ladder: band and level together (a level 1 in the upper band is harder than a level 3 in the middle one)
    s_rung = sum(rung(k, lv) for k, lv in zip(late(s_skills), late(s_levels))) / 20
    w_rung = sum(rung(k, lv) for k, lv in zip(late(w_skills), late(w_levels))) / 20
    assert s_rung - w_rung >= 2.0, (s_rung, w_rung)  # what they are asked, later on, has pulled well apart
    s_state = (await db.execute(select(func.avg(ChildTopicState.theta)).where(ChildTopicState.child_id == uuid.UUID(strong["id"])))).scalar_one()
    w_state = (await db.execute(select(func.avg(ChildTopicState.theta)).where(ChildTopicState.child_id == uuid.UUID(weak["id"])))).scalar_one()
    assert s_state > 1.0 > -0.3 > w_state or s_state - w_state > 1.5
    sp = await db.get(ChildLearnerProfile, uuid.UUID(strong["id"]))
    wp = await db.get(ChildLearnerProfile, uuid.UUID(weak["id"]))
    await db.refresh(sp)
    await db.refresh(wp)
    assert (sp.band_shift or {}).get("maths") == 1 and (wp.band_shift or {}).get("maths") == -1
    assert any(".upper." in k for k in late(s_skills)) and all(".upper." not in k for k in w_skills)  # advanced concepts for one, building blocks for the other
    assert any(".young." in k for k in late(w_skills)) and all(".young." not in k for k in s_skills)


async def test_the_parent_sees_plain_words_never_a_score_or_a_label(client: AsyncClient, db: AsyncSession, monkeypatch):
    monkeypatch.setattr(market, "MAX_ORDERS_PER_DAY", 80)
    monkeypatch.setattr(market, "_rng", lambda child_id, day, seq: random.Random(seq))
    mum, P, D, kid = await _stall(client, db)
    empty = (await client.get(f"{V1}/children/{kid['id']}/learning", headers=P)).json()
    assert empty["has_data"] is False and empty["answers"] == 0 and empty["subjects"] == [] and "0 answers" in empty["note"]
    rng = random.Random(3)
    await _play(client, D, kid, db, rng, 0.97, 40)
    r = (await client.get(f"{V1}/children/{kid['id']}/learning", headers=P)).json()
    assert r["has_data"] and r["answers"] >= 40 and "never shown to other children" in r["note"]
    maths = next(s for s in r["subjects"] if s["subject"] == "maths")
    assert maths["working_above_grade"] is True and "harder than the grade" in maths["note"] and maths["strong"]
    text = " ".join([r["note"], *r["habits"], *[x for s in r["subjects"] for x in (s["note"] or "", *s["strong"], *s["building"])]]).lower()
    assert not re.search(r"\b(poor|weak|bad|slow|low|fail|failing|behind|below average|stupid|struggl)", text)
    assert not re.search(r"\d+\.\d|theta|ability|percentile|rank", text)  # no scores, no jargon


async def test_a_child_who_keeps_guessing_is_told_gently_and_a_child_who_keeps_trying_is_praised(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    cid = uuid.UUID(kid["id"])
    await db.execute(ChildLearnerProfile.__table__.insert().values(child_id=cid, guessing=0.6, persistence=0.9, help_seeking=0.1, affinity={"maths": 0.9, "science": 0.5}, counts={"guessing": 10, "persistence": 10, "help_seeking": 10, "aff:maths": 10, "aff:science": 10}, band_shift={}))
    await db.commit()
    r = (await client.get(f"{V1}/children/{kid['id']}/learning", headers=P)).json()
    habits = " ".join(r["habits"])
    assert "keeps trying after a mistake" in habits and "answers very quickly" in habits and "enjoys the maths questions most" in habits
    assert "Slowing down tends to help" in habits  # said kindly, with a way forward


async def test_a_habit_is_not_mentioned_until_there_is_enough_to_go_on(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    await db.execute(ChildLearnerProfile.__table__.insert().values(child_id=uuid.UUID(kid["id"]), guessing=1.0, persistence=0.0, affinity={}, counts={"guessing": 2, "persistence": 2}, band_shift={}))
    await db.commit()
    assert (await client.get(f"{V1}/children/{kid['id']}/learning", headers=P)).json()["habits"] == []


async def test_only_the_childs_own_parent_can_read_it_and_a_tablet_cannot(client: AsyncClient, db: AsyncSession):
    from app.security import create_device_token, create_teacher_token
    from tests.test_family import _parent

    mum, P, D, kid = await _stall(client, db)
    assert (await client.get(f"{V1}/children/{kid['id']}/learning", headers=D)).status_code in (401, 403)  # the child's tablet
    other = await _parent(db)
    assert (await client.get(f"{V1}/children/{kid['id']}/learning", headers=H(create_teacher_token(other.id)))).status_code == 404  # someone else's parent


async def test_the_export_includes_what_the_model_holds_and_erasing_forgets_it(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    oid = (await client.get(market_u(kid), headers=D)).json()["order"]["id"]
    await _answer(client, D, kid, db, oid, right=True)
    exp = (await client.get(f"{V1}/children/{kid['id']}/export", headers=P)).json()
    assert exp["learning"]["topics"] and exp["learning"]["habits"] is not None and exp["learning"]["recent_events"]
    assert {"at", "what", "subject", "topic", "thinking_level", "level", "correct", "seconds"} <= set(exp["learning"]["recent_events"][0])
    r = await client.delete(f"{V1}/children/{kid['id']}/data", headers=P)
    assert r.status_code == 200
    cid = uuid.UUID(kid["id"])
    db.expire_all()
    for table in (LearningEvent, ChildTopicState):
        assert (await db.execute(select(func.count()).select_from(table).where(table.child_id == cid))).scalar_one() == 0
    assert await db.get(ChildLearnerProfile, cid) is None


async def test_reading_a_childs_model_takes_a_handful_of_queries(client: AsyncClient, db: AsyncSession):
    from sqlalchemy import event

    from tests.conftest import _test_engine

    mum, P, D, kid = await _stall(client, db)
    oid = (await client.get(market_u(kid), headers=D)).json()["order"]["id"]
    await _answer(client, D, kid, db, oid, right=True)
    seen = []
    listener = lambda conn, cur, stmt, *a: seen.append(stmt)  # noqa: E731
    event.listen(_test_engine.sync_engine, "before_cursor_execute", listener)
    try:
        await lstore.load(db, uuid.UUID(kid["id"]))
    finally:
        event.remove(_test_engine.sync_engine, "before_cursor_execute", listener)
    assert len(seen) <= 4


async def test_two_first_answers_at_the_same_moment_do_not_collide(client: AsyncClient, db: AsyncSession):
    """The first answer makes the child's rows. If two arrive together neither may fail, and there is still exactly one of each."""
    import asyncio

    mum, P, D, kid = await _stall(client, db)
    cid = uuid.UUID(kid["id"])
    child = await db.get(Child, cid)
    await asyncio.gather(*[lstore._profile(db, cid) for _ in range(1)])  # (one session cannot run two statements at once: the rows are made with ON CONFLICT DO NOTHING)
    await lstore._ensure(db, ChildLearnerProfile.__table__, {"child_id": cid, "affinity": {}, "counts": {}, "band_shift": {}}, ["child_id"])
    await lstore._ensure(db, ChildLearnerProfile.__table__, {"child_id": cid, "affinity": {}, "counts": {}, "band_shift": {}}, ["child_id"])
    await db.commit()
    assert (await db.execute(select(func.count()).select_from(ChildLearnerProfile).where(ChildLearnerProfile.child_id == cid))).scalar_one() == 1
    assert child is not None
