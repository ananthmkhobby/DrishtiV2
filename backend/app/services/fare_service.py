"""
Ride fares: a short maths question before a metro or auto ride, built from the same engine as Market Day (no AI, exact answers).

The child is the one paying: "Your ticket to Lake Road costs ₹15. You pay with ₹20. How much change?" Each question is a normal order
(MarketOrder with fare_kind set), so it is answered, hinted and skipped through the Market Day endpoints, feeds the same mastery numbers,
and gets the same help: a hint is always one tap away, three wrong tries show the way through, and a ride never waits on an answer. The
ride goes ahead whatever the child does; the question is a chance to learn, not a gate. Nothing real is charged and no score is shown.

Fares do not count towards the stall's day, its cap, its streak or the street fair's progress (market_service filters on fare_kind).
"""
from __future__ import annotations

import random
import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import ACIError
from app.learner import model as lmodel
from app.learner import store as lstore
from app.models.child import Child
from app.models.market import MarketOrder
from app.services import adventure_service as adv
from app.services import market_service as market
from app.services import skills
from app.services.market_service import Gen
from app.services.misconception_library import parse_grade

KINDS = ("metro", "auto")
STOPS = ("Market Street", "Lake Road", "School Lane")  # the only places a question may name: nothing a child types reaches a question
MAX_FARES_PER_DAY = 12
REUSE_FOR = timedelta(minutes=30)  # a question left open this recently is shown again (a refresh), not replaced

_WORDS = {
    "metro": {"one": "ticket", "many": "tickets", "stall": "Metro ticket counter", "who": ("The ticket counter", "\U0001f3ab"), "unit": "stops"},
    "auto": {"one": "ride", "many": "rides", "stall": "Auto stand", "who": ("The auto driver", "\U0001f6fa"), "unit": "km"},
}


def _lead(kind: str, dest: str) -> str:
    return f"You are riding the metro to {dest}. " if kind == "metro" else f"You are taking an auto to {dest}. "


def _cost(kind: str, p: int) -> str:
    return f"Your ticket costs ₹{p}." if kind == "metro" else f"The auto ride costs ₹{p}."


# ─── the questions, by skill ────────────────────────────────────────────────

def f_count(rng, level, kind, dest) -> Gen:
    tens, ones = rng.randint(1, (2, 5, 9)[level - 1]), rng.randint(1, 9)
    n = tens * 10 + ones
    notes = "ten-rupee note" if tens == 1 else "ten-rupee notes"
    coins = "one-rupee coin" if ones == 1 else "one-rupee coins"
    return Gen(text=f"{_lead(kind, dest)}You pay with {tens} {notes} and {ones} {coins}. How many rupees is that in all?", answer=n, unit="₹",
               hint1=f"Each note is ₹10. How much is {tens} {'note' if tens == 1 else 'notes'} of ₹10?",
               hint2=f"{tens} {'ten' if tens == 1 else 'tens'} is {tens * 10}. Now count on the {ones} one-rupee {'coin' if ones == 1 else 'coins'}.",
               explain=f"{tens} tens is {tens * 10}. Then {ones} more makes ₹{n}.")


def f_addsub(rng, level, kind, dest) -> Gen:
    if level == 3 or (level == 2 and rng.random() < 0.4):
        t = rng.randint(9, 20)
        s = rng.randint(2, t - 2)
        return Gen(text=f"{_lead(kind, dest)}You have ₹{t}. Your fare is ₹{s}. How many rupees are left after you pay?", answer=t - s, unit="₹",
                   hint1="Paying takes some away. Is that adding or taking away?", hint2=f"Start at {t} and count back {s}.", explain=f"{t} - {s} = ₹{t - s}.")
    hi = 10 if level == 1 else 20
    a = rng.randint(2, hi - 3)
    b = rng.randint(2, hi - a)
    return Gen(text=f"{_lead(kind, dest)}The fare there is ₹{a}. The fare back is ₹{b}. How many rupees for both rides?", answer=a + b, unit="₹",
               hint1="We are putting them together. Is that adding or taking away?", hint2=f"Start at {max(a, b)} and count on {min(a, b)} more.", explain=f"{a} + {b} = ₹{a + b}.")


def f_share(rng, level, kind, dest) -> Gen:
    k = (2, 3)[level - 1] if level < 3 else rng.choice((4, 5))
    e = rng.randint(2, (4, 5, 6)[level - 1])
    n = k * e
    return Gen(text=f"{_lead(kind, dest)}{k} friends share the ₹{n} fare equally. How many rupees does each friend pay?", answer=e, unit="₹",
               hint1="Equally means everyone pays the same. Try dealing the rupees out one at a time, round and round.",
               hint2=f"Make {k} piles. Keep putting one rupee in each pile until the {n} are gone. How many are in one pile?", explain=f"{n} shared between {k} is {n} ÷ {k} = ₹{e}.")


def f_measure(rng, level, kind, dest) -> Gen:
    a = rng.randint(10, (20, 40, 60)[level - 1])
    b = rng.randint(3, a - 3)
    unit = "km" if kind == "auto" else "stops"
    if level == 3:
        return Gen(text=f"{_lead(kind, dest)}Ride A is {a} {unit} long. Ride B is {b} {unit} long. How many {unit} longer is ride A?", answer=a - b, unit=None,
                   hint1="'How much longer' asks for the difference. Is that adding or taking away?", hint2=f"Start at {b} and count up to {a}. How far did you go?", explain=f"{a} - {b} = {a - b} {unit}.")
    return Gen(text=f"{_lead(kind, dest)}The ride is {a} {unit} long and you have gone {b} {unit}. How many {unit} are left?", answer=a - b, unit=None,
               hint1="What is left is the part you have not travelled yet. Is that adding or taking away?", hint2=f"Start at {a} and count back {b}.", explain=f"{a} - {b} = {a - b} {unit}.")


def f_place(rng, level, kind, dest) -> Gen:
    if level == 1:
        n = rng.choice([x for x in range(12, 98) if x % 10 != 5])
        base, name, where = 10, "ten", "ones"
    elif level == 2:
        n = rng.choice([x for x in range(120, 980) if x % 100 not in range(45, 56)])
        base, name, where = 100, "hundred", "tens"
    else:
        n = rng.randint(1100, 9899)
        base, name, where = 100, "hundred", "tens"
    d = (n // (base // 10)) % 10
    ans = (n + base // 2) // base * base
    what = "The auto meter shows" if kind == "auto" else "Your travel card shows a balance of"
    return Gen(text=f"{_lead(kind, dest)}{what} ₹{n:,}. The screen shows it to the nearest {name}. What does it show?", answer=ans, unit="₹",
               hint1=f"Look at the {where} digit, just to the right of the place you are rounding to. Is it 5 or more?",
               hint2=f"That digit is {d}. " + (f"5 or more means go up to the next {name}." if d >= 5 else f"Less than 5 means stay on the lower {name}."),
               explain=f"The digit to look at is {d}, so we round {'up' if d >= 5 else 'down'}. The nearest {name} is {ans:,}.")


def f_times(rng, level, kind, dest) -> Gen:
    if level == 1:
        a, b = rng.randint(2, 5), rng.randint(2, 9)
    elif level == 2:
        a, b = rng.randint(3, 9), rng.randint(6, 10)
    else:
        a, b = rng.randint(12, 19), rng.randint(3, 9)
    n = a * b
    tens, ones = a // 10 * 10, a % 10
    who = "children" if level == 3 else "friends"
    h2 = f"Count in {min(a, b)}s, {max(a, b)} times." if level < 3 else f"Split {a} into {tens} and {ones}. Do {tens} × {b}, then {ones} × {b}, and add."
    ex = f"{a} × {b} = ₹{n}." if level < 3 else f"{tens} × {b} = {tens * b} and {ones} × {b} = {ones * b}. {tens * b} + {ones * b} = ₹{n}."
    return Gen(text=f"{_lead(kind, dest)}{a} {who} each pay ₹{b}. How many rupees do they pay in all?", answer=n, unit="₹",
               hint1="Everyone pays the same. Which operation is that?", hint2=h2, explain=ex)


def f_fractions(rng, level, kind, dest) -> Gen:
    num, den = rng.choice(((1, 2), (1, 4)) if level == 1 else ((1, 3), (2, 3), (1, 5), (2, 5)) if level == 2 else ((3, 4), (3, 5), (4, 5), (5, 6)))
    n = den * rng.randint(2, (5, 8, 10)[level - 1])
    part = n // den
    return Gen(text=f"{_lead(kind, dest)}The full fare is ₹{n}. A child pays {num}/{den} of it. How many rupees does a child pay?", answer=part * num, unit="₹",
               hint1=f"The bottom number, {den}, says to split the fare into {den} equal parts.", hint2=f"One part is {n} ÷ {den} = {part}. How many parts does a child pay?",
               explain=f"{n} ÷ {den} = {part} for each part. {num} {'part' if num == 1 else 'parts'} is {part} × {num} = ₹{part * num}.")


def f_words(rng, level, kind, dest) -> Gen:
    w = _WORDS[kind]
    p = rng.choice((6, 8, 9, 12, 15, 18, 20, 25))
    n = rng.randint(2, 6 if level < 3 else 5)
    if level == 1:
        return Gen(text=f"{_lead(kind, dest)}One {w['one']} costs ₹{p}. You buy {n}. How much do you pay in all (in ₹)?", answer=p * n, unit="₹",
                   hint1="Same price, many of them. Which operation finds the total?", hint2=f"Try {p} × {n}, or add {p} again and again, {n} times.", explain=f"{n} × ₹{p} = ₹{p * n}.")
    if level == 2:
        total = p * n
        pay = (total // 50 + 1) * 50
        return Gen(text=f"{_lead(kind, dest)}One {w['one']} costs ₹{p}. You buy {n} and pay with ₹{pay}. How much change do you get back (in ₹)?", answer=pay - total, unit="₹",
                   hint1="First find the total cost. Then see how much more than that you gave.", hint2=f"The total is {n} × {p} = {total}. Now {pay} - {total}.",
                   explain=f"Total: {n} × {p} = {total}. Change: {pay} - {total} = ₹{pay - total}.")
    p2 = rng.choice((5, 10, 14, 16, 30))
    m = rng.randint(1, 4)
    total = p * n + p2 * m
    pay = (total // 100 + 1) * 100
    return Gen(text=f"{_lead(kind, dest)}You buy {n} full {w['many']} at ₹{p} each and {m} for children at ₹{p2} each. You pay with ₹{pay}. How much change (in ₹)?", answer=pay - total, unit="₹",
               hint1="Find the cost of each kind first, add them up, and then find the change.", hint2=f"{n} × {p} = {p * n} and {m} × {p2} = {p2 * m}. Add those, then take that from {pay}.",
               explain=f"{n} × {p} = {p * n}. {m} × {p2} = {p2 * m}. Total {total}. Change: {pay} - {total} = ₹{pay - total}.")


def f_ratio(rng, level, kind, dest) -> Gen:
    u = _WORDS[kind]["unit"]
    if level < 3:
        per = rng.randint(2, 5)
        y = rng.choice((2, 3, 4)) if level == 1 else rng.choice((3, 4, 5, 6))
        z = y * rng.randint(2, 4) if level == 1 else rng.choice([v for v in range(y + 1, 13) if v % y])
        x = per * y
        return Gen(text=f"{_lead(kind, dest)}The fare is ₹{x} for every {y} {u}, always at the same rate. How many rupees for {z} {u}?", answer=per * z, unit="₹",
                   hint1=f"Find the fare for ONE {u[:-1] if u.endswith('s') else u} first.", hint2=f"₹{x} ÷ {y} = ₹{per} for one. Now think about {z}.",
                   explain=f"One costs {x} ÷ {y} = ₹{per}. {z} cost {per} × {z} = ₹{per * z}.")
    a, b = rng.choice(((2, 3), (3, 5), (1, 4), (3, 4), (2, 5)))
    k = rng.randint(3, 9)
    total = (a + b) * k
    big = max(a, b) * k
    return Gen(text=f"{_lead(kind, dest)}Two friends share the ₹{total} fare in the ratio {a}:{b}. How many rupees does the friend with the bigger share pay?", answer=big, unit="₹",
               hint1=f"The ratio {a}:{b} makes {a + b} equal parts altogether. How much is one part?", hint2=f"One part is {total} ÷ {a + b} = {k}. The bigger share has {max(a, b)} parts.",
               explain=f"{total} ÷ {a + b} = {k} for one part. {max(a, b)} parts is {max(a, b)} × {k} = ₹{big}.")


def f_percent(rng, level, kind, dest) -> Gen:
    if level == 1:
        pct, n = rng.choice((10, 50)), rng.choice(range(20, 201, 10))
    else:
        pct = rng.choice((5, 15, 20, 25) if level == 2 else (15, 20, 25, 30))
        need = {5: 20, 15: 20, 20: 5, 25: 4, 30: 10}[pct]
        n = need * rng.randint(2, 20 if level == 2 else 30)
    disc = n * pct // 100
    h1 = f"{pct}% means {pct} out of every 100. Try finding 10% first by dividing by 10." if pct != 50 else "50% is one half. Split the fare into 2 equal parts."
    h2 = f"10% of {n} is {n // 10}. Build up to {pct}% from that." if pct != 50 else f"Half of {n} is...?"
    if level == 3:
        return Gen(text=f"{_lead(kind, dest)}The fare is ₹{n}, and students get {pct}% off. What does a student pay (in ₹)?", answer=n - disc, unit="₹",
                   hint1=h1, hint2=f"The discount is ₹{disc}. A student pays the fare take away the discount.", explain=f"{pct}% of {n} = {disc}. {n} - {disc} = ₹{n - disc}.")
    return Gen(text=f"{_lead(kind, dest)}The fare is ₹{n}, and students get {pct}% off. How many rupees is the discount?", answer=disc, unit="₹",
               hint1=h1, hint2=h2, explain=f"{pct}% of {n} = {n} × {pct} ÷ 100 = ₹{disc}.")


def f_algebra(rng, level, kind, dest) -> Gen:
    u = _WORDS[kind]["unit"]
    x = rng.randint(2, 12 if level < 3 else 15)
    m = rng.randint(2, 6)
    if level == 1:
        return Gen(text=f"{_lead(kind, dest)}It costs ₹{m} for every {u[:-1] if u.endswith('s') else u}. Your ride cost ₹{m * x}. How many {u} was it?", answer=x, unit=None,
                   hint1="Work backwards: undo the multiplying.", hint2=f"Divide {m * x} by {m}.", explain=f"{m * x} ÷ {m} = {x}.")
    a = rng.randint(2, 9) if level == 2 else rng.randint(2, min(9, m * x - 1))
    if level == 2:
        return Gen(text=f"{_lead(kind, dest)}There is a ₹{a} starting charge, then ₹{m} for every {u[:-1] if u.endswith('s') else u}. Your ride cost ₹{m * x + a}. How many {u} was it?", answer=x, unit=None,
                   hint1="Work backwards, last step first. What was the last charge added?", hint2=f"Undo the starting charge: {m * x + a} - {a} = {m * x}. Now undo the multiplying.",
                   explain=f"{m * x + a} - {a} = {m * x}. {m * x} ÷ {m} = {x}.")
    return Gen(text=f"{_lead(kind, dest)}It costs ₹{m} for every {u[:-1] if u.endswith('s') else u}, and a ₹{a} coupon is taken off. You paid ₹{m * x - a}. How many {u} was it?", answer=x, unit=None,
               hint1="Work backwards, last step first. What was done last?", hint2=f"Undo the coupon: {m * x - a} + {a} = {m * x}. Now undo the multiplying.",
               explain=f"{m * x - a} + {a} = {m * x}. {m * x} ÷ {m} = {x}.")


FARES = {
    "maths.young.count": f_count, "maths.young.addsub": f_addsub, "maths.young.share": f_share, "maths.young.measure": f_measure,
    "maths.middle.place": f_place, "maths.middle.times": f_times, "maths.middle.fractions": f_fractions, "maths.middle.words": f_words,
    "maths.upper.ratio": f_ratio, "maths.upper.percent": f_percent, "maths.upper.algebra": f_algebra,
}
assert set(FARES) == set(market.GENERATORS)  # a fare for every skill the stall can ask about


# ─── the service ────────────────────────────────────────────────────────────

def _check(kind: str, dest: str) -> None:
    if kind not in KINDS or dest not in STOPS:
        raise ACIError("BAD_FARE", "That ride isn't on the map.", 400)


def _view(o: MarketOrder, left: int) -> dict:
    return {"label": market.LABEL, "kind": o.fare_kind, "order": market.order_view(o), "fares_left": left}


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


async def fare(db: AsyncSession, child: Child, kind: str, dest: str, on: date | None = None) -> dict:
    """The fare question for a ride: the one already open for this ride, or a new one. `order` is null when today's fares are used up: the ride goes ahead."""
    _check(kind, dest)
    on = on or adv.today()
    for _ in range(3):  # a second screen may ask at the same moment: look again from the start each time, and reuse what it made
        every = await market._rows_today(db, child.id, on)
        fares = [o for o in every if o.fare_kind is not None]
        left = max(0, MAX_FARES_PER_DAY - len(fares))
        open_one = next((o for o in fares if o.status == "open"), None)
        if open_one is not None:
            if open_one.fare_kind == kind and f" to {dest}." in open_one.text and datetime.now(timezone.utc) - _aware(open_one.created_at) < REUSE_FOR:
                return _view(open_one, left)
            open_one.status, open_one.resolved_at = "skipped", datetime.now(timezone.utc)  # a different ride: the old question is let go, with no mark against the child
            await db.commit()
        if left == 0:
            return {"label": market.LABEL, "kind": kind, "order": None, "fares_left": 0}
        skill_rows = await adv.skill_rows(db, child.id)
        learner = await lstore.load(db, child.id)
        band = skills.band_for(parse_grade(child.grade))
        last = next((o for o in reversed(fares) if o.status != "open"), None)
        seq = len(every)
        rng = market._rng(child.id, on, seq)
        key, level = market.pick(learner, band, skill_rows, rng, last)
        g = FARES[key](rng, level, kind, dest)
        for attempt in range(1, 4):  # not the same question the child met in the last fortnight
            if learner is None or lstore.item_key(g["text"]) not in learner.seen:
                break
            g = FARES[key](random.Random(f"{child.id}:{on}:{seq}:{attempt}"), level, kind, dest)
        w = _WORDS[kind]
        order = MarketOrder(id=uuid.uuid4(), child_id=child.id, day=on, seq=seq, skill_key=key, level=level, stall=w["stall"], customer=w["who"][0], customer_emoji=w["who"][1],
                            text=g["text"], unit=g["unit"], answer=str(g["answer"]), hint1=g["hint1"], hint2=g["hint2"], explain=g["explain"],
                            bloom=lmodel.MATHS_BLOOM.get(key), item_key=lstore.item_key(g["text"]), fare_kind=kind)
        db.add(order)
        try:
            await db.commit()
            return _view(order, left - 1)
        except IntegrityError:  # the stall (or another screen) made an order at the same moment: start again from the new numbering
            await db.rollback()
            await db.refresh(child)
    return {"label": market.LABEL, "kind": kind, "order": None, "fares_left": 0}
