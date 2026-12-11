"""Market Day: maths orders made in code, answered at a stall, with help that is never a barrier."""
import json
import re
import uuid
from datetime import date
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.adventure import ChildSkill
from app.models.child import Child
from app.models.market import MarketOrder
from app.security import create_device_token
from app.services import market_service as market
from app.services import skills
from tests.test_family import H, V1, _setup
from tests.test_neighbourhood import _env  # noqa: F401  (an autouse fixture: real auth)

pytestmark = pytest.mark.asyncio

ALL_THEMES = [None, *market.THEMES, *range(len(market.BENGALURU_STALLS))]  # a number stands for one of the Bengaluru stalls


# ─── the orders themselves (no database) ────────────────────────────────────

@pytest.mark.parametrize("key", sorted(market.GENERATORS))
@pytest.mark.parametrize("level", [1, 2, 3])
def test_every_order_is_well_formed_and_its_explanation_agrees_with_its_answer(key, level):
    import random

    for seed in range(120):
        pick = ALL_THEMES[seed % len(ALL_THEMES)]
        theme = market.BENGALURU_STALLS[pick] if isinstance(pick, int) else market.theme_for([pick] if pick else None, seed)
        g = market.GENERATORS[key](random.Random(seed * 31 + level), level, theme)
        ans = Decimal(str(g["answer"]))
        assert ans == ans.to_integral_value() and ans >= 0, (key, level, seed, ans)
        assert str(g["answer"]) in g["explain"].replace(",", ""), (key, level, seed, g["explain"], g["answer"])  # the worked example reaches the answer
        for field, limit in (("text", 600), ("hint1", 300), ("hint2", 300), ("explain", 400)):
            assert g[field] and len(g[field]) <= limit and "None" not in g[field], (key, level, seed, field)
        assert g["unit"] in (None, "₹", "cm")


def _nums(text):
    return [int(x.replace(",", "")) for x in re.findall(r"\d[\d,]*", text)]


def test_answers_match_a_second_calculation_done_from_the_words_of_the_question():
    import random

    for seed in range(200):
        for level in (1, 2, 3):
            r = lambda: random.Random(seed * 7 + level)  # noqa: E731
            t = market.g_times(r(), level, market._DEFAULT_THEME)
            a, b = _nums(t["text"])[:2]
            assert t["answer"] == a * b
            f = market.g_fractions(r(), level, market._DEFAULT_THEME)
            n, num, den = re.search(r"A tray has (\d+) .*?\. (\d+)/(\d+) of", f["text"]).groups()
            assert f["answer"] == int(n) // int(den) * int(num) and int(n) % int(den) == 0
            s = market.g_share(r(), level, market._DEFAULT_THEME)
            n, k = re.search(r"Share (\d+) .*? between (\d+) children", s["text"]).groups()
            assert s["answer"] * int(k) == int(n)
            w = market.g_words(r(), 1, market._DEFAULT_THEME)
            p, n = re.search(r"costs ₹(\d+)\. A customer buys (\d+)", w["text"]).groups()
            assert w["answer"] == int(p) * int(n)
            w2 = market.g_words(r(), 2, market._DEFAULT_THEME)
            p, n, pay = re.search(r"costs ₹(\d+)\. A customer buys (\d+) and pays with ₹(\d+)", w2["text"]).groups()
            assert w2["answer"] == int(pay) - int(p) * int(n) > 0
            pc = market.g_percent(r(), 2, market._DEFAULT_THEME)
            n, pct = re.search(r"costs ₹(\d+)\. There is a (\d+)%", pc["text"]).groups()
            assert pc["answer"] * 100 == int(n) * int(pct)
            c = market.g_count(r(), level, market._DEFAULT_THEME)
            tens, ones = re.search(r"You have (\d+) bundles? and (\d+) loose", c["text"]).groups()
            assert c["answer"] == int(tens) * 10 + int(ones)


def test_rounding_questions_never_land_on_a_coin_toss():
    import random

    for seed in range(300):
        g = market.g_place(random.Random(seed), 1, market._DEFAULT_THEME)
        n = _nums(g["text"])[0]
        assert n % 10 != 5 and g["answer"] % 10 == 0 and abs(g["answer"] - n) < 5


def test_every_age_band_has_orders_and_every_generator_is_a_real_skill():
    assert set(market.GENERATORS) <= set(skills.BY_KEY)
    for band in skills.BANDS:
        assert len([s for s in skills.skills_for("maths", band) if s.key in market.GENERATORS]) >= 3


def test_a_stall_sells_what_the_child_likes_and_falls_back_to_the_market():
    assert market.theme_for(["cricket"], 0)["stall"] == "Cricket stall"
    assert market.theme_for(["cricket", "space"], 1)["stall"] == "Star shop"
    assert market.theme_for([], 0)["stall"] == "Market Day stall" and market.theme_for(["hacking"], 0)["stall"] == "Market Day stall"


def test_levels_follow_mastery_and_a_shown_answer_makes_the_next_order_easier():
    import random

    assert [market.level_for(m) for m in (None, 0.0, 0.44, 0.45, 0.74, 0.75, 1.0)] == [1, 1, 1, 2, 2, 3, 3]
    row = ChildSkill(child_id=uuid.uuid4(), skill_key="maths.middle.times", strand="maths", mastery=0.8, observations=5, secure=False, review_gap_days=3)
    last = MarketOrder(skill_key="maths.middle.times", level=3, status="learned")
    key, level = market.choose({"maths.middle.times": row}, "middle", random.Random(1), last)
    assert (key, level) == ("maths.middle.times", 2)
    last.level = 1
    assert market.choose({"maths.middle.times": row}, "middle", random.Random(1), last)[1] == 1  # never below 1


def test_a_child_works_on_the_first_skill_that_is_not_secure():
    import random

    def row(key, mastery, secure):
        return ChildSkill(child_id=uuid.uuid4(), skill_key=key, strand="maths", mastery=mastery, observations=5, secure=secure, review_gap_days=3)

    rows = {"maths.middle.place": row("maths.middle.place", 0.9, True), "maths.middle.times": row("maths.middle.times", 0.9, True)}
    seen = {market.choose(rows, "middle", random.Random(s), None)[0] for s in range(40)}
    assert "maths.middle.fractions" in seen and seen <= {"maths.middle.fractions", "maths.middle.place", "maths.middle.times"}  # mostly the frontier, sometimes a review
    assert market.choose({}, "middle", random.Random(0), None)[0] == "maths.middle.place"


@pytest.mark.parametrize("text,value", [("24", 24), (" 1,200 ", 1200), ("₹45", 45), ("45 rupees", 45), ("18cm", 18), ("Rs. 30", 30), ("12.5", Decimal("12.5")), ("-3", -3)])
def test_answers_are_read_the_way_a_child_writes_them(text, value):
    assert market.parse_answer(text) == Decimal(str(value))


@pytest.mark.parametrize("text", ["", "abc", "twenty", "1/2", "12 apples", "1e9", "1" * 12, "--4"])
def test_things_that_are_not_numbers_are_refused_kindly(text):
    from app.exceptions import ACIError

    with pytest.raises(ACIError) as e:
        market.parse_answer(text)
    assert e.value.error == "NOT_A_NUMBER" and e.value.status_code == 400


def test_the_stall_grows_with_orders_served():
    assert [market.stall_view(n)["title"] for n in (0, 9, 10, 39, 40, 99, 100, 500)] == ["Little stall", "Little stall", "Busy stall", "Busy stall", "Neighbourhood favourite", "Neighbourhood favourite", "Famous stall", "Famous stall"]
    assert market.stall_view(500)["next_at"] is None and market.stall_view(3)["next_at"] == 10


def test_the_same_child_and_day_always_get_the_same_customer_but_another_day_differs():
    c = Child(id=uuid.uuid4(), parent_id=uuid.uuid4(), name="A", grade="5", avatar="fox", interests=["cricket"])
    a, b = market.build(c, date(2026, 11, 14), 0, {}, None), market.build(c, date(2026, 11, 14), 0, {}, None)
    assert (a.text, a.answer, a.customer) == (b.text, b.answer, b.customer) and a.stall == "Cricket stall"
    assert {market.build(c, date(2026, 11, 14), n, {}, None).text for n in range(8)} != {a.text}


# ─── at the stall (through the API) ─────────────────────────────────────────

def _u(kid, path=""):
    return f"{V1}/kid/children/{kid['id']}/market{path}"


async def _stall(client, db, consent=True):
    mum, P, kid, hw = await _setup(client, db)
    D = H(create_device_token(mum.id))
    if consent:
        await client.post(f"{V1}/children/{kid['id']}/consent", headers=P, json={"agree": True})
    return mum, P, D, kid


async def _truth(db, order_id) -> MarketOrder:
    db.expire_all()
    o = await db.get(MarketOrder, uuid.UUID(order_id))
    db.expunge(o)  # a snapshot: a later expire_all() must not reach into it
    return o


async def test_the_stall_opens_with_one_customer_and_never_shows_the_answer(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    r = await client.get(_u(kid), headers=D)
    assert r.status_code == 200
    s = r.json()
    assert s["open"] and s["order"]["text"] and s["order"]["customer"]["name"] and s["order"]["hint"] is None
    assert s["today"] == {"served": 0, "done": 0, "cap": market.MAX_ORDERS_PER_DAY, "tips": 0, "shift": {"done": 0, "of": market.SHIFT}}
    assert s["stall"]["title"] == "Little stall" and s["team"] == {"enabled": False} and "not real people" in s["label"]
    truth = await _truth(db, s["order"]["id"])
    blob = json.dumps(s)
    assert "answer" not in s["order"] and truth.explain not in blob and truth.hint1 not in blob and truth.hint2 not in blob
    again = (await client.get(_u(kid), headers=D)).json()
    assert again["order"]["id"] == s["order"]["id"]  # asking twice does not make a second customer


async def test_a_right_answer_serves_the_order_earns_tips_and_moves_the_skill_on(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    s = (await client.get(_u(kid), headers=D)).json()
    truth = await _truth(db, s["order"]["id"])
    r = await client.post(_u(kid, f"/order/{s['order']['id']}/answer"), headers=D, json={"answer": truth.answer})
    body = r.json()
    assert r.status_code == 200 and body["correct"] and body["done"] and body["tip"] == 3 and body["answer"] == truth.answer
    nxt = (await client.get(_u(kid), headers=D)).json()
    assert nxt["order"]["id"] != s["order"]["id"] and nxt["today"]["served"] == 1 and nxt["today"]["tips"] == 3 and nxt["streak"] == 1
    skill = (await db.execute(select(ChildSkill).where(ChildSkill.child_id == uuid.UUID(kid["id"]), ChildSkill.skill_key == truth.skill_key))).scalar_one()
    assert skill.observations == 1 and skill.mastery > 0  # the game counts toward what the child can do


async def test_wrong_answers_get_a_gentler_hint_each_time_and_the_third_shows_the_way_through(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    s = (await client.get(_u(kid), headers=D)).json()
    oid = s["order"]["id"]
    truth = await _truth(db, oid)
    wrong = str(int(truth.answer) + 1)
    r1 = (await client.post(_u(kid, f"/order/{oid}/answer"), headers=D, json={"answer": wrong})).json()
    assert r1["correct"] is False and r1["done"] is False and r1["hint"] == truth.hint1 and r1["tries_left"] == 2
    assert (await client.get(_u(kid), headers=D)).json()["order"]["hint"] == truth.hint1  # the hint stays on screen after a refresh
    r2 = (await client.post(_u(kid, f"/order/{oid}/answer"), headers=D, json={"answer": wrong})).json()
    assert r2["hint"] == truth.hint2 and r2["tries_left"] == 1
    r3 = (await client.post(_u(kid, f"/order/{oid}/answer"), headers=D, json={"answer": wrong})).json()
    assert r3["done"] and r3["revealed"] and r3["answer"] == truth.answer and r3["explain"] == truth.explain and r3["tip"] == 0
    assert (await _truth(db, oid)).status == "learned"
    nxt = (await client.get(_u(kid), headers=D)).json()
    assert nxt["order"]["id"] != oid and nxt["today"]["served"] == 0 and nxt["today"]["done"] == 1 and nxt["streak"] == 0
    follow = await _truth(db, nxt["order"]["id"])
    assert follow.skill_key == truth.skill_key and follow.level <= truth.level  # the same idea again, no harder


async def test_help_never_sends_a_child_to_a_grown_up_or_stops_the_game(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    seen = []
    for _ in range(3):
        s = (await client.get(_u(kid), headers=D)).json()
        oid = s["order"]["id"]
        for _ in range(3):
            seen.append((await client.post(_u(kid, f"/order/{oid}/answer"), headers=D, json={"answer": "999999"})).text)
    blob = " ".join(seen).lower()
    assert not re.search(r"grown|parent|adult|mum|dad|teacher|ask someone", blob)
    assert (await client.get(_u(kid), headers=D)).json()["open"]  # three misses in a row and there is still a customer waiting


async def test_a_hint_is_always_one_tap_away_and_the_third_tap_teaches_it(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    oid = (await client.get(_u(kid), headers=D)).json()["order"]["id"]
    truth = await _truth(db, oid)
    h1 = (await client.post(_u(kid, f"/order/{oid}/hint"), headers=D)).json()
    h2 = (await client.post(_u(kid, f"/order/{oid}/hint"), headers=D)).json()
    h3 = (await client.post(_u(kid, f"/order/{oid}/hint"), headers=D)).json()
    assert (h1["hint"], h1["done"]) == (truth.hint1, False) and (h2["hint"], h2["done"]) == (truth.hint2, False)
    assert h3["done"] and h3["revealed"] and h3["answer"] == truth.answer and (await _truth(db, oid)).status == "learned"


async def test_a_hint_costs_a_little_but_a_right_answer_after_one_still_counts(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    oid = (await client.get(_u(kid), headers=D)).json()["order"]["id"]
    truth = await _truth(db, oid)
    await client.post(_u(kid, f"/order/{oid}/hint"), headers=D)
    r = (await client.post(_u(kid, f"/order/{oid}/answer"), headers=D, json={"answer": truth.answer})).json()
    assert r["correct"] and r["tip"] == 2 and r["explain"] == truth.explain
    assert (await _truth(db, oid)).status == "served"


async def test_a_customer_can_be_skipped_with_no_penalty(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    oid = (await client.get(_u(kid), headers=D)).json()["order"]["id"]
    r = await client.post(_u(kid, f"/order/{oid}/skip"), headers=D)
    assert r.status_code == 200 and r.json()["done"] and "no problem" in r.json()["message"].lower()
    assert (await db.execute(select(func.count()).select_from(ChildSkill).where(ChildSkill.child_id == uuid.UUID(kid["id"])))).scalar_one() == 0  # nothing about the skill changed
    nxt = (await client.get(_u(kid), headers=D)).json()
    assert nxt["order"]["id"] != oid and nxt["today"]["done"] == 1 and nxt["today"]["served"] == 0


async def test_something_that_is_not_a_number_is_not_a_wrong_try(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    oid = (await client.get(_u(kid), headers=D)).json()["order"]["id"]
    for bad in ("lots", "", "1/2"):
        r = await client.post(_u(kid, f"/order/{oid}/answer"), headers=D, json={"answer": bad or " "})
        assert r.status_code == 400 and r.json()["error"] == "NOT_A_NUMBER"
    assert (await _truth(db, oid)).tries == 0
    assert (await client.post(_u(kid, f"/order/{oid}/answer"), headers=D, json={"answer": "x" * 50})).status_code == 422  # too long to be an answer


async def test_a_served_order_cannot_be_answered_twice_and_another_childs_order_cannot_be_touched(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    oid = (await client.get(_u(kid), headers=D)).json()["order"]["id"]
    truth = await _truth(db, oid)
    await client.post(_u(kid, f"/order/{oid}/answer"), headers=D, json={"answer": truth.answer})
    r = await client.post(_u(kid, f"/order/{oid}/answer"), headers=D, json={"answer": truth.answer})
    assert r.status_code == 409 and r.json()["error"] == "ORDER_CLOSED"
    other = (await client.post(f"{V1}/children", headers=P, json={"name": "Ben", "grade": "3"})).json()
    await client.post(f"{V1}/children/{other['id']}/consent", headers=P, json={"agree": True})
    ben_order = (await client.get(_u(other), headers=D)).json()["order"]["id"]
    stolen = await client.post(_u(kid, f"/order/{ben_order}/answer"), headers=D, json={"answer": "1"})  # Asha's door, Ben's order
    assert stolen.status_code == 404 and (await _truth(db, ben_order)).status == "open"
    assert (await client.post(_u(kid, f"/order/{uuid.uuid4()}/hint"), headers=D)).status_code == 404


async def test_the_stall_needs_the_parents_yes_like_the_rest_of_the_street(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db, consent=False)
    r = await client.get(_u(kid), headers=D)
    assert r.status_code in (403, 409) and r.json()["error"] == "CONSENT_REQUIRED"
    assert (await db.execute(select(func.count()).select_from(MarketOrder).where(MarketOrder.child_id == uuid.UUID(kid["id"])))).scalar_one() == 0


async def test_the_market_closes_for_the_day_kindly_and_opens_again_tomorrow(client: AsyncClient, db: AsyncSession, monkeypatch):
    mum, P, D, kid = await _stall(client, db)
    for _ in range(market.MAX_ORDERS_PER_DAY):
        oid = (await client.get(_u(kid), headers=D)).json()["order"]["id"]
        assert (await client.post(_u(kid, f"/order/{oid}/skip"), headers=D)).status_code == 200
    s = (await client.get(_u(kid), headers=D)).json()
    assert s["open"] is False and s["order"] is None and s["closing"] and s["today"]["done"] == market.MAX_ORDERS_PER_DAY
    from app.services import adventure_service as adv

    monkeypatch.setattr(adv, "today", lambda now=None: date(2099, 1, 1))
    tomorrow = (await client.get(_u(kid), headers=D)).json()
    assert tomorrow["open"] and tomorrow["today"]["done"] == 0


async def _classmate(client, P, D, name, school, ok=True, grade="5"):
    c = (await client.post(f"{V1}/children", headers=P, json={"name": name, "grade": grade, "school_code": school, "multiplayer_ok": ok})).json()
    await client.post(f"{V1}/children/{c['id']}/consent", headers=P, json={"agree": True})
    return c


async def test_a_schools_stalls_add_up_to_one_street_fair_meter_with_no_names(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    school = f"FAIR-{uuid.uuid4().hex[:6]}".upper()
    await client.patch(f"{V1}/children/{kid['id']}", headers=P, json={"school_code": school, "multiplayer_ok": True})
    ben = await _classmate(client, P, D, "Ben", school)
    solo = await _classmate(client, P, D, "Cara", school, ok=False)  # opted out: not counted, sees no meter
    elsewhere = await _classmate(client, P, D, "Dev", "OTHER-" + uuid.uuid4().hex[:5].upper())
    for who, n in ((kid, 2), (ben, 3), (solo, 4), (elsewhere, 5)):
        for _ in range(n):
            oid = (await client.get(_u(who), headers=D)).json()["order"]["id"]
            await client.post(_u(who, f"/order/{oid}/answer"), headers=D, json={"answer": (await _truth(db, oid)).answer})
    team = (await client.get(_u(kid), headers=D)).json()["team"]
    assert team == {"enabled": True, "served": 5, "goal": market.TEAM_FLOOR}  # 2 + 3, and only those
    assert set(team) == {"enabled", "served", "goal"}  # numbers only: no names, no list of who
    assert (await client.get(_u(solo), headers=D)).json()["team"] == {"enabled": False}


async def test_each_order_is_checked_by_exact_arithmetic_and_decimals_are_not_a_trick(client: AsyncClient, db: AsyncSession):
    mum, P, D, kid = await _stall(client, db)
    oid = (await client.get(_u(kid), headers=D)).json()["order"]["id"]
    truth = await _truth(db, oid)
    r = await client.post(_u(kid, f"/order/{oid}/answer"), headers=D, json={"answer": f"{truth.answer}.0"})
    assert r.json()["correct"] is True  # 24.0 is 24


def test_a_child_with_no_stated_interest_runs_the_cities_own_stalls_and_interests_still_win():
    seen = {market.theme_for(None, n)["stall"] for n in range(len(market.BENGALURU_STALLS))}
    assert seen == {t["stall"] for t in market.BENGALURU_STALLS} and "Market Day stall" in seen
    assert market.theme_for(["cricket"], 5)["stall"] == "Cricket stall"  # what the child likes is never replaced
    for t in market.BENGALURU_STALLS:
        for plural, one in t["items"]:
            assert one[0].lower() not in "aeiou", one  # the questions say "A <item>", so no item may start with a vowel
            assert plural.startswith(one.split()[0]) or one.split()[0] in plural, (plural, one)
    assert any("auto driver" in n for n, _ in market.CUSTOMERS) and any("metro" in n for n, _ in market.CUSTOMERS)
