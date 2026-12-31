"""
Market Day: maths practised as a game, with no AI in the loop.

A child keeps a stall on the lane. Customers come with orders ("5 baskets with 7 mangoes each: how many mangoes?"). Every order is a
real maths question at the child's own level, so the game IS the practice. Why it is made in code and not by the AI:

  * the right answer is exact, so there is nothing to argue about and nothing to moderate;
  * it costs nothing and is instant, so a child never waits for a customer;
  * a child can never be told they are wrong when they are right.

How it adapts: the skill is the first one in the child's maths ladder that is not yet secure (skills.py), mixed with a review of an
earlier one; the level (1 to 3) comes from the child's mastery of that skill; and after an order where the answer had to be shown, the
next one is the same skill, one level easier. Every outcome feeds the same mastery numbers as the daily adventure.

Help is never a barrier: a hint is always one tap away, three wrong tries show the way through (never "ask a grown-up"), and any
order can be skipped without a penalty.

The shared part (classmates): a school's stall counts add up to one "street fair" meter. It is a number only. There are no names, no
rankings and nothing a child can type to another child.
"""
from __future__ import annotations

import hashlib
import random
import re
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import ACIError
from app.learner import model as lmodel
from app.learner import selector as lselector
from app.learner import store as lstore
from app.ttl import cache
from app.models.child import Child
from app.models.market import MarketOrder
from app.services import adventure_service as adv
from app.services import friends_service, skills
from app.services.misconception_library import parse_grade

MAX_ORDERS_PER_DAY = 20
SHIFT = 5  # orders in one "shift": the little progress bar the child sees
MAX_WRONG = 3  # wrong answers before the way through is shown
TEAM_FLOOR = 30  # the street fair's smallest goal
STALL_TITLES = ((0, "Little stall"), (10, "Busy stall"), (40, "Neighbourhood favourite"), (100, "Famous stall"))
LABEL = "The customers are made up for this game. They are not real people."

# ─── what the stall sells ───────────────────────────────────────────────────

_DEFAULT_THEME = {"stall": "Market Day stall", "emoji": "\U0001f9fa", "items": [("tender coconuts", "tender coconut"), ("jasmine garlands", "jasmine garland"), ("Mysore paks", "Mysore pak"), ("filter coffees", "filter coffee"),
                                                                              ("kodubales", "kodubale"), ("masala dosas", "masala dosa"), ("sapotas", "sapota"), ("bananas", "banana")]}
# The lane is in Bengaluru, so a child with no stated interest runs one of the city's own stalls. A child's own interests always come first.
BENGALURU_STALLS = (
    _DEFAULT_THEME,
    {"stall": "Kaapi stall", "emoji": "☕", "items": [("filter coffees", "filter coffee"), ("Mysore paks", "Mysore pak"), ("kodubales", "kodubale"), ("chakli packets", "chakli packet")]},
    {"stall": "Mallige flower stall", "emoji": "\U0001f338", "items": [("jasmine garlands", "jasmine garland"), ("marigold garlands", "marigold garland"), ("rose bunches", "rose bunch"), ("lotus buds", "lotus bud")]},
    {"stall": "Tender coconut stall", "emoji": "\U0001f965", "items": [("tender coconuts", "tender coconut"), ("sugarcane juices", "sugarcane juice"), ("sapotas", "sapota"), ("sweet limes", "sweet lime")]},
    {"stall": "Channapatna toy stall", "emoji": "\U0001fa80", "items": [("wooden tops", "wooden top"), ("wooden spinners", "wooden spinner"), ("toy bullock carts", "toy bullock cart"), ("wooden rattles", "wooden rattle")]},
    {"stall": "Darshini stall", "emoji": "\U0001f35b", "items": [("masala dosas", "masala dosa"), ("plates of idli", "plate of idli"), ("bisibele baths", "bisibele bath"), ("ragi mudde balls", "ragi mudde ball")]},
)
THEMES: dict[str, dict] = {
    "cricket": {"stall": "Cricket stall", "emoji": "\U0001f3cf", "items": [("cricket balls", "cricket ball"), ("stumps", "stump"), ("caps", "cap"), ("bat grips", "bat grip")]},
    "football": {"stall": "Football stall", "emoji": "⚽", "items": [("footballs", "football"), ("whistles", "whistle"), ("pairs of socks", "pair of socks"), ("water bottles", "water bottle")]},
    "drawing": {"stall": "Art stall", "emoji": "\U0001f58c️", "items": [("paint brushes", "paint brush"), ("crayon boxes", "crayon box"), ("sketchbooks", "sketchbook"), ("colour pencils", "colour pencil")]},
    "crafts": {"stall": "Craft stall", "emoji": "✂️", "items": [("paper kites", "paper kite"), ("beads", "bead"), ("ribbons", "ribbon"), ("glue sticks", "glue stick")]},
    "music": {"stall": "Music stall", "emoji": "\U0001f941", "items": [("bells", "bell"), ("small drums", "small drum"), ("flutes", "flute"), ("shakers", "shaker")]},
    "dance": {"stall": "Dance stall", "emoji": "\U0001fa70", "items": [("anklets", "anklet"), ("ribbons", "ribbon"), ("scarves", "scarf"), ("flower garlands", "flower garland")]},
    "space": {"stall": "Star shop", "emoji": "\U0001f680", "items": [("star stickers", "star sticker"), ("toy rockets", "toy rocket"), ("moon lamps", "moon lamp"), ("sky maps", "sky map")]},
    "animals": {"stall": "Pet stall", "emoji": "\U0001f43e", "items": [("bags of bird seed", "bag of bird seed"), ("toy animals", "toy animal"), ("fish-food packets", "fish-food packet"), ("pet bowls", "pet bowl")]},
    "nature": {"stall": "Plant stall", "emoji": "\U0001f331", "items": [("saplings", "sapling"), ("seed packets", "seed packet"), ("flower pots", "flower pot"), ("leaf prints", "leaf print")]},
    "cooking": {"stall": "Snack stall", "emoji": "\U0001f958", "items": [("samosas", "samosa"), ("laddoos", "laddoo"), ("dosas", "dosa"), ("jalebis", "jalebi")]},
    "stories": {"stall": "Book stall", "emoji": "\U0001f4da", "items": [("storybooks", "storybook"), ("bookmarks", "bookmark"), ("comics", "comic"), ("picture books", "picture book")]},
    "vehicles": {"stall": "Toy-car stall", "emoji": "\U0001f697", "items": [("toy cars", "toy car"), ("toy buses", "toy bus"), ("toy trains", "toy train"), ("bicycle bells", "bicycle bell")]},
    "robots": {"stall": "Gadget stall", "emoji": "\U0001f916", "items": [("toy robots", "toy robot"), ("batteries", "battery"), ("small motors", "small motor"), ("LED lights", "LED light")]},
    "puzzles": {"stall": "Puzzle stall", "emoji": "\U0001f9e9", "items": [("jigsaw puzzles", "jigsaw puzzle"), ("maze books", "maze book"), ("card games", "card game"), ("brain teasers", "brain teaser")]},
    "coding": {"stall": "Gadget stall", "emoji": "\U0001f4bb", "items": [("keyboards", "keyboard"), ("stickers", "sticker"), ("notebooks", "notebook"), ("cables", "cable")]},
}
CUSTOMERS = (("Mrs. Rao", "\U0001f469"), ("Mr. Das", "\U0001f468"), ("Auntie Fatima", "\U0001f9d5"), ("Uncle Joseph", "\U0001f9d4"),
             ("Ms. Iyer", "\U0001f469\u200d\U0001f3eb"), ("Mr. Gowda", "\U0001f468\u200d\U0001f33e"), ("Mrs. D'Souza", "\U0001f475"), ("The bus driver", "\U0001f468\u200d✈️"),
             ("A cyclist", "\U0001f6b4"), ("The postman", "\U0001f9d1\u200d\U0001f4bc"), ("Dr. Menon", "\U0001f469\u200d⚕️"), ("A jogger", "\U0001f3c3"),
             ("The auto driver", "\U0001f6fa"), ("A metro rider", "\U0001f687"), ("The bus conductor", "\U0001f68c"), ("Mrs. Hegde", "\U0001f469\u200d\U0001f373"),
             ("Mr. Murthy", "\U0001f474"), ("Ms. Shetty", "\U0001f469\u200d\U0001f4bc"), ("Mr. Reddy", "\U0001f468\u200d\U0001f527"), ("Uncle Prakash", "\U0001f9d3"))


class Gen(dict):
    """text, answer, unit, hint1, hint2, explain"""


def _item(rng: random.Random, theme: dict) -> tuple[str, str]:
    return rng.choice(theme["items"])


# ─── the orders, by skill ───────────────────────────────────────────────────

def g_count(rng, level, theme) -> Gen:
    plural, _ = _item(rng, theme)
    tens, ones = rng.randint(1, (2, 5, 9)[level - 1]), rng.randint(0, 9)
    n = tens * 10 + ones
    bundle = "bundle" if tens == 1 else "bundles"
    return Gen(text=f"{plural.capitalize()} come in bundles of 10. You have {tens} {bundle} and {ones} loose {'one' if ones == 1 else 'ones'}. How many {plural} is that in all?",
               answer=n, unit=None, hint1=f"Each bundle is 10. How many is {tens} {bundle} of 10?",
               hint2=f"{tens} {'ten' if tens == 1 else 'tens'} is {tens * 10}. Now count on the {ones} loose ones.",
               explain=f"{tens} {bundle} of 10 is {tens * 10}. Then {ones} more makes {n}.")


def g_addsub(rng, level, theme) -> Gen:
    plural, _ = _item(rng, theme)
    if level == 3 or (level == 2 and rng.random() < 0.4):
        t = rng.randint(9, 20)
        s = rng.randint(2, t - 2)
        return Gen(text=f"You have {t} {plural}. A customer buys {s}. How many {plural} are left?", answer=t - s, unit=None,
                   hint1="Buying takes some away. Is that adding or taking away?", hint2=f"Start at {t} and count back {s}.", explain=f"{t} - {s} = {t - s}.")
    hi = 10 if level == 1 else 20
    a = rng.randint(2, hi - 3)
    b = rng.randint(2, hi - a)
    return Gen(text=f"A customer buys {a} {plural}, then {b} more. How many {plural} did they buy in all?", answer=a + b, unit=None,
               hint1="We are putting them together. Is that adding or taking away?", hint2=f"Start at {max(a, b)} and count on {min(a, b)} more.", explain=f"{a} + {b} = {a + b}.")


def g_share(rng, level, theme) -> Gen:
    plural, _ = _item(rng, theme)
    k = (2, 3)[level - 1] if level < 3 else rng.choice((4, 5))
    e = rng.randint(2, (4, 5, 6)[level - 1])
    n = k * e
    return Gen(text=f"Share {n} {plural} equally between {k} children. How many does each child get?", answer=e, unit=None,
               hint1="Equally means everyone gets the same. Try dealing them out one at a time, round and round.",
               hint2=f"Make {k} piles. Keep putting one in each pile until the {n} are gone. How many are in one pile?", explain=f"{n} shared between {k} is {n} ÷ {k} = {e}.")


def g_measure(rng, level, theme) -> Gen:
    a = rng.randint(10, (20, 40, 60)[level - 1])
    b = rng.randint(3, a - 3)
    if level == 3:
        return Gen(text=f"Ribbon A is {a} cm long. Ribbon B is {b} cm long. How many centimetres longer is ribbon A?", answer=a - b, unit="cm",
                   hint1="'How much longer' asks for the difference. Is that adding or taking away?", hint2=f"Start at {b} and count up to {a}. How far did you go?", explain=f"{a} - {b} = {a - b} cm.")
    return Gen(text=f"A ribbon is {a} cm long. You cut off {b} cm for a customer. How long is the piece left (in cm)?", answer=a - b, unit="cm",
               hint1="Cutting off takes some away. Is that adding or taking away?", hint2=f"Start at {a} and count back {b}.", explain=f"{a} - {b} = {a - b} cm.")


def g_place(rng, level, theme) -> Gen:
    _, one = _item(rng, theme)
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
    plural = _item(rng, theme)[0] if level >= 3 else ""
    text = (f"A {one} is marked ₹{n:,}, but the shopkeeper writes the price to the nearest {name}. What does he write?" if level < 3
            else f"The shop sold {n:,} {plural} this year. The notice board shows it to the nearest {name}. What does it show?")
    return Gen(text=text, answer=ans, unit="₹" if level < 3 else None,
               hint1=f"Look at the {where} digit, just to the right of the place you are rounding to. Is it 5 or more?",
               hint2=f"That digit is {d}. " + (f"5 or more means go up to the next {name}." if d >= 5 else f"Less than 5 means stay on the lower {name}."),
               explain=f"The digit to look at is {d}, so we round {'up' if d >= 5 else 'down'}. The nearest {name} is {ans:,}.")


def g_times(rng, level, theme) -> Gen:
    plural, _ = _item(rng, theme)
    if level == 1:
        a, b = rng.randint(2, 5), rng.randint(2, 9)
    elif level == 2:
        a, b = rng.randint(3, 9), rng.randint(6, 10)
    else:
        a, b = rng.randint(12, 19), rng.randint(3, 9)
    n = a * b
    tens, ones = a // 10 * 10, a % 10
    h2 = f"Count in {min(a, b)}s, {max(a, b)} times." if level < 3 else f"Split {a} into {tens} and {ones}. Do {tens} × {b}, then {ones} × {b}, and add."
    ex = f"{a} × {b} = {n}." if level < 3 else f"{tens} × {b} = {tens * b} and {ones} × {b} = {ones * b}. {tens * b} + {ones * b} = {n}."
    return Gen(text=f"There are {a} baskets with {b} {plural} in each basket. How many {plural} in all?", answer=n, unit=None,
               hint1="The same number goes in every basket. Which operation is that?", hint2=h2, explain=ex)


def g_fractions(rng, level, theme) -> Gen:
    plural, _ = _item(rng, theme)
    num, den = rng.choice(((1, 2), (1, 4)) if level == 1 else ((1, 3), (2, 3), (1, 5), (2, 5)) if level == 2 else ((3, 4), (3, 5), (4, 5), (5, 6)))
    n = den * rng.randint(2, (5, 8, 10)[level - 1])
    part = n // den
    return Gen(text=f"A tray has {n} {plural}. {num}/{den} of them are sold. How many {plural} are sold?", answer=part * num, unit=None,
               hint1=f"The bottom number, {den}, says to split the tray into {den} equal groups.", hint2=f"One group is {n} ÷ {den} = {part}. How many groups were sold?",
               explain=f"{n} ÷ {den} = {part} in each group. {num} {'group' if num == 1 else 'groups'} is {part} × {num} = {part * num}.")


def g_words(rng, level, theme) -> Gen:
    _, one = _item(rng, theme)
    p = rng.choice((6, 8, 9, 12, 15, 18, 20, 25))
    n = rng.randint(2, 6 if level < 3 else 5)
    if level == 1:
        return Gen(text=f"One {one} costs ₹{p}. A customer buys {n}. How much do they pay in all (in ₹)?", answer=p * n, unit="₹",
                   hint1="Same price, many of them. Which operation finds the total?", hint2=f"Try {p} × {n}, or add {p} again and again, {n} times.", explain=f"{n} × ₹{p} = ₹{p * n}.")
    if level == 2:
        total = p * n
        pay = (total // 50 + 1) * 50
        return Gen(text=f"One {one} costs ₹{p}. A customer buys {n} and pays with ₹{pay}. How much change do you give back (in ₹)?", answer=pay - total, unit="₹",
                   hint1="First find the total cost. Then see how much more than that the customer gave.", hint2=f"The total is {n} × {p} = {total}. Now {pay} - {total}.",
                   explain=f"Total: {n} × {p} = {total}. Change: {pay} - {total} = ₹{pay - total}.")
    p2 = rng.choice((5, 10, 14, 16, 30))
    m = rng.randint(1, 4)
    total = p * n + p2 * m
    pay = (total // 100 + 1) * 100
    return Gen(text=f"A customer buys {n} items at ₹{p} each and {m} item{'s' if m > 1 else ''} at ₹{p2} each. They pay with ₹{pay}. How much change (in ₹)?", answer=pay - total, unit="₹",
               hint1="Find the cost of each kind of item first, add them up, and then find the change.", hint2=f"{n} × {p} = {p * n} and {m} × {p2} = {p2 * m}. Add those, then take that from {pay}.",
               explain=f"{n} × {p} = {p * n}. {m} × {p2} = {p2 * m}. Total {total}. Change: {pay} - {total} = ₹{pay - total}.")


def g_ratio(rng, level, theme) -> Gen:
    if level < 3:
        per = rng.randint(2, 5)
        y = rng.choice((2, 3, 4)) if level == 1 else rng.choice((3, 4, 5, 6))
        z = y * rng.randint(2, 4) if level == 1 else rng.choice([v for v in range(y + 1, 13) if v % y])
        x = per * y
        plural = _item(rng, theme)[0]
        return Gen(text=f"The shop packs {x} {plural} for every {y} children, always in the same way. How many {plural} for {z} children?", answer=per * z, unit=None,
                   hint1=f"Find how many {plural} ONE child gets first.", hint2=f"{x} {plural} ÷ {y} children = {per} for one child. Now think about {z} children.",
                   explain=f"One child gets {x} ÷ {y} = {per}. {z} children get {per} × {z} = {per * z} {plural}.")
    a, b = rng.choice(((2, 3), (3, 5), (1, 4), (3, 4), (2, 5)))
    k = rng.randint(3, 9)
    total = (a + b) * k
    big = max(a, b) * k
    return Gen(text=f"Two friends share ₹{total} in the ratio {a}:{b}. How many rupees does the friend with the bigger share get?", answer=big, unit="₹",
               hint1=f"The ratio {a}:{b} makes {a + b} equal parts altogether. How much is one part?", hint2=f"One part is {total} ÷ {a + b} = {k}. The bigger share has {max(a, b)} parts.",
               explain=f"{total} ÷ {a + b} = {k} for one part. {max(a, b)} parts is {max(a, b)} × {k} = ₹{big}.")


def g_percent(rng, level, theme) -> Gen:
    _, one = _item(rng, theme)
    if level == 1:
        pct, n = rng.choice((10, 50)), rng.choice(range(20, 201, 10))
    else:
        pct = rng.choice((5, 15, 20, 25) if level == 2 else (15, 20, 25, 30))
        need = {5: 20, 15: 20, 20: 5, 25: 4, 30: 10}[pct]
        n = need * rng.randint(2, 20 if level == 2 else 30)
    disc = n * pct // 100
    h1 = f"{pct}% means {pct} out of every 100. Try finding 10% first by dividing by 10." if pct != 50 else "50% is one half. Split the price into 2 equal parts."
    h2 = f"10% of {n} is {n // 10}. Build up to {pct}% from that." if pct != 50 else f"Half of {n} is...?"
    if level == 3:
        return Gen(text=f"A {one} costs ₹{n}. There is a {pct}% discount. What does the customer pay now (in ₹)?", answer=n - disc, unit="₹",
                   hint1=h1, hint2=f"The discount is ₹{disc}. The customer pays the price take away the discount.", explain=f"{pct}% of {n} = {disc}. {n} - {disc} = ₹{n - disc}.")
    return Gen(text=f"A {one} costs ₹{n}. There is a {pct}% discount. How many rupees is the discount?", answer=disc, unit="₹",
               hint1=h1, hint2=h2, explain=f"{pct}% of {n} = {n} × {pct} ÷ 100 = ₹{disc}.")


def g_algebra(rng, level, theme) -> Gen:
    x = rng.randint(2, 12 if level < 3 else 15)
    if level == 1:
        if rng.random() < 0.5:
            a = rng.randint(2, 15)
            return Gen(text=f"A shopper says: \"I'm thinking of a number. I add {a} and get {x + a}. What is my number?\"", answer=x, unit=None,
                       hint1="Work backwards: undo the adding.", hint2=f"Take {a} away from {x + a}.", explain=f"{x + a} - {a} = {x}.")
        m = rng.randint(2, 6)
        return Gen(text=f"A shopper says: \"I'm thinking of a number. I multiply it by {m} and get {m * x}. What is my number?\"", answer=x, unit=None,
                   hint1="Work backwards: undo the multiplying.", hint2=f"Divide {m * x} by {m}.", explain=f"{m * x} ÷ {m} = {x}.")
    m, a = rng.randint(2, 6), rng.randint(2, 9)
    if level == 2:
        return Gen(text=f"A shopper says: \"I'm thinking of a number. I multiply it by {m} and add {a}. I get {m * x + a}. What is my number?\"", answer=x, unit=None,
                   hint1="Work backwards, last step first. What was the last thing she did?", hint2=f"Undo the adding: {m * x + a} - {a} = {m * x}. Now undo the multiplying.",
                   explain=f"{m * x + a} - {a} = {m * x}. {m * x} ÷ {m} = {x}.")
    return Gen(text=f"A shopper says: \"I'm thinking of a number. I multiply it by {m}, then take away {a}. I get {m * x - a}. What is my number?\"", answer=x, unit=None,
               hint1="Work backwards, last step first. What was the last thing she did?", hint2=f"Undo the taking away: {m * x - a} + {a} = {m * x}. Now undo the multiplying.",
               explain=f"{m * x - a} + {a} = {m * x}. {m * x} ÷ {m} = {x}.")


GENERATORS = {
    "maths.young.count": g_count, "maths.young.addsub": g_addsub, "maths.young.share": g_share, "maths.young.measure": g_measure,
    "maths.middle.place": g_place, "maths.middle.times": g_times, "maths.middle.fractions": g_fractions, "maths.middle.words": g_words,
    "maths.upper.ratio": g_ratio, "maths.upper.percent": g_percent, "maths.upper.algebra": g_algebra,
}


# ─── choosing the next order ────────────────────────────────────────────────

def theme_for(interests: list | None, salt: int) -> dict:
    tags = [t for t in (interests or []) if t in THEMES]
    return THEMES[tags[salt % len(tags)]] if tags else BENGALURU_STALLS[salt % len(BENGALURU_STALLS)]


def level_for(mastery: float | None) -> int:
    return 1 if mastery is None or mastery < 0.45 else 2 if mastery < 0.75 else 3


def _rng(child_id: uuid.UUID, day: date, seq: int) -> random.Random:
    return random.Random(int(hashlib.sha256(f"{child_id}:{day}:{seq}".encode()).hexdigest()[:12], 16))


def choose(rows: dict, band: str, rng: random.Random, last: MarketOrder | None, only: frozenset[str] | None = None) -> tuple[str, int]:
    """(skill, level). After an order that had to be shown, the same skill one level easier; mostly the frontier, sometimes a review. `only` limits the skills (a delivery uses ones about the goods)."""
    ladder = [s for s in skills.skills_for("maths", band) if s.key in GENERATORS and (only is None or s.key in only)]
    if not ladder:
        raise ACIError("MARKET_UNAVAILABLE", "The market isn't open for this grade yet.", 404)
    if last is not None and last.status == "learned" and last.skill_key in GENERATORS and (only is None or last.skill_key in only):
        row = rows.get(last.skill_key)
        return last.skill_key, max(1, min(last.level, level_for(row.mastery if row else None)) - 1)
    frontier = adv.frontier(rows, "maths", band)
    key = frontier.key if frontier is not None and frontier.key in GENERATORS and (only is None or frontier.key in only) else min(ladder, key=lambda s: rows[s.key].mastery if s.key in rows else 0.0).key
    earlier = [s for s in ladder[: [x.key for x in ladder].index(key)] if s.key in rows and rows[s.key].observations]
    if earlier and rng.random() < 0.3:
        key = min(earlier, key=lambda s: rows[s.key].mastery).key  # spaced practice: a skill they have already met
    row = rows.get(key)
    return key, level_for(row.mastery if row else None)


def pick(learner, band: str, rows: dict, rng: random.Random, last: MarketOrder | None, only: frozenset[str] | None = None) -> tuple[str, int]:
    """(skill, level) for the next maths question: personalised when the child's learner model is known, the plain ladder otherwise."""
    if learner is None:
        return choose(rows, band, rng, last, only)
    return lselector.pick_maths(learner, band, set(GENERATORS), rng, last, only)


def generate(key: str, level: int, theme: dict, rng: random.Random, seed: str, learner) -> Gen:
    """The question itself, and a different one if this child met that exact one in the last fortnight."""
    g = GENERATORS[key](rng, level, theme)
    for attempt in range(1, 4):
        if learner is None or lstore.item_key(g["text"]) not in learner.seen:
            break
        g = GENERATORS[key](random.Random(f"{seed}:{attempt}"), level, theme)
    return g


def build(child: Child, day: date, seq: int, rows: dict, last: MarketOrder | None, learner=None) -> MarketOrder:
    rng = _rng(child.id, day, seq)
    band = skills.band_for(parse_grade(child.grade))
    key, level = pick(learner, band, rows, rng, last)
    theme = theme_for(child.interests, seq + day.toordinal())
    g = generate(key, level, theme, rng, f"{child.id}:{day}:{seq}", learner)
    name, emoji = CUSTOMERS[rng.randrange(len(CUSTOMERS))]
    return MarketOrder(id=uuid.uuid4(), child_id=child.id, day=day, seq=seq, skill_key=key, level=level, stall=theme["stall"], customer=name, customer_emoji=emoji,
                       text=g["text"], unit=g["unit"], answer=str(g["answer"]), hint1=g["hint1"], hint2=g["hint2"], explain=g["explain"],
                       bloom=lmodel.MATHS_BLOOM.get(key), item_key=lstore.item_key(g["text"]))


# ─── answers ────────────────────────────────────────────────────────────────

_CLEAN = re.compile(r"[,\s₹]|rupees?|rs\.?|cm|km|stops?", re.IGNORECASE)


def parse_answer(text: str) -> Decimal:
    t = _CLEAN.sub("", text or "")
    if not re.fullmatch(r"-?\d{1,9}(\.\d{1,4})?", t):
        raise ACIError("NOT_A_NUMBER", "Type the answer as a number, like 24.", 400)
    try:
        return Decimal(t)
    except InvalidOperation:
        raise ACIError("NOT_A_NUMBER", "Type the answer as a number, like 24.", 400)


def score_for(tries: int, hints: int, revealed: bool) -> float:
    if revealed:
        return 0.2
    return (1.0, 0.8, 0.6)[min(2, tries + hints)]


def tip_for(tries: int, hints: int, revealed: bool) -> int:
    return 0 if revealed else (3, 2, 1)[min(2, tries + hints)]


# ─── state ──────────────────────────────────────────────────────────────────

def stall_view(served_total: int) -> dict:
    idx = max(i for i, (n, _) in enumerate(STALL_TITLES) if served_total >= n)
    nxt = STALL_TITLES[idx + 1][0] if idx + 1 < len(STALL_TITLES) else None
    return {"title": STALL_TITLES[idx][1], "level": idx + 1, "served_total": served_total, "next_at": nxt}


def order_view(o: MarketOrder) -> dict:
    """What the child sees. The answer and the later hints are not here: they are released as they are asked for."""
    shown = max(o.hints_used, o.tries)
    hint = None if shown < 1 else o.hint1 if shown == 1 else o.hint2
    return {"id": str(o.id), "text": o.text, "unit": o.unit, "stall": o.stall, "customer": {"name": o.customer, "emoji": o.customer_emoji},
            "tries": o.tries, "hint": hint, "level": o.level, "options": o.options, "subject": o.subject}


async def _rows_today(db: AsyncSession, child_id: uuid.UUID, on: date) -> list[MarketOrder]:
    return list((await db.execute(select(MarketOrder).where(MarketOrder.child_id == child_id, MarketOrder.day == on).order_by(MarketOrder.seq))).scalars().all())


async def _team(db: AsyncSession, child: Child, on: date) -> dict:
    if not (child.multiplayer_ok and child.school_code):
        return {"enabled": False}
    return await cache.get(f"team:{child.school_code}:{on}", 2.0, lambda: _team_now(db, child, on))  # the same numbers for every child at the school


async def _team_now(db: AsyncSession, child: Child, on: date) -> dict:
    served = (await db.execute(select(func.count()).select_from(MarketOrder).join(Child, Child.id == MarketOrder.child_id).where(
        MarketOrder.day == on, MarketOrder.status == "served", Child.school_code == child.school_code, Child.multiplayer_ok.is_(True)))).scalar_one()
    members = (await db.execute(select(func.count()).select_from(Child).where(Child.school_code == child.school_code, Child.multiplayer_ok.is_(True)))).scalar_one()
    return {"enabled": True, "served": int(served), "goal": max(TEAM_FLOOR, 4 * int(members))}


async def _served_total(db: AsyncSession, child_id: uuid.UUID) -> int:
    return int((await db.execute(select(func.count()).select_from(MarketOrder).where(MarketOrder.child_id == child_id, MarketOrder.status == "served"))).scalar_one())


def _streak(rows: list[MarketOrder]) -> int:
    n = 0
    for o in reversed([o for o in rows if o.status != "open"]):
        if o.status == "served" and o.tries == 0 and o.hints_used == 0:
            n += 1
        else:
            break
    return n


async def state(db: AsyncSession, child: Child, on: date | None = None) -> dict:
    on = on or adv.today()
    every = await _rows_today(db, child.id, on)  # solo and showdown orders share one sequence
    rows = [o for o in every if o.showdown_id is None and o.job_id is None and o.race_id is None and o.duel_id is None and o.fare_kind is None]  # the stall's own day: its cap, its streak and its progress ignore showdown rounds, buddy races, delivery jobs and ride fares
    open_order = next((o for o in rows if o.status == "open"), None)
    if open_order is None and len(rows) < MAX_ORDERS_PER_DAY:
        skill_rows = await adv.skill_rows(db, child.id)
        fresh = build(child, on, len(every), skill_rows, rows[-1] if rows else None, await lstore.load(db, child.id))
        db.add(fresh)
        try:
            await db.commit()
            open_order = fresh
            rows.append(fresh)
        except IntegrityError:  # two screens asked at once: use the order the other one made
            await db.rollback()
            await db.refresh(child)  # a rollback expires everything the session holds
            rows = [o for o in await _rows_today(db, child.id, on) if o.showdown_id is None and o.job_id is None and o.race_id is None and o.duel_id is None and o.fare_kind is None]
            open_order = next((o for o in rows if o.status == "open"), None)
    done = [o for o in rows if o.status != "open"]
    return {
        "label": LABEL, "open": open_order is not None, "order": order_view(open_order) if open_order else None,
        "today": {"served": sum(o.status == "served" for o in rows), "done": len(done), "cap": MAX_ORDERS_PER_DAY, "tips": sum(o.tip for o in rows),
                  "shift": {"done": len(done) % SHIFT, "of": SHIFT}},
        "stall": stall_view(await _served_total(db, child.id)), "team": await _team(db, child, on),
        "closing": open_order is None, "streak": _streak(rows),
    }


async def _order(db: AsyncSession, child: Child, order_id: uuid.UUID, *, arrived: bool = True) -> MarketOrder:
    o = await db.get(MarketOrder, order_id)
    if o is None or o.child_id != child.id:
        raise ACIError("ORDER_NOT_FOUND", "I couldn't find that order.", 404)
    if o.status != "open":
        raise ACIError("ORDER_CLOSED", "That customer has already been served.", 409)
    if arrived and o.job_id is not None:  # a delivery's question is answered at its place, not before
        from app.jobs import engine  # here, not at the top: the engine builds on this module

        await engine.assert_unlocked(db, o)
    return o


def _source(o: MarketOrder) -> str:
    return "job" if o.job_id is not None else "showdown" if o.showdown_id is not None else "race" if o.race_id is not None else "challenge" if o.duel_id is not None else "ride" if o.fare_kind is not None else "market"


async def _finish(db: AsyncSession, child: Child, o: MarketOrder, status: str, revealed: bool) -> None:
    o.status, o.resolved_at = status, datetime.now(timezone.utc)
    o.tip = tip_for(o.tries, o.hints_used, revealed)
    score = score_for(o.tries, o.hints_used, revealed)
    await friends_service._bump(db, child, o.skill_key, score, o.day)  # the daily adventure's own mastery numbers
    await lstore.record_outcome(db, child, o, score=score, status=status)  # and the learner model
    await db.commit()


async def answer(db: AsyncSession, child: Child, order_id: uuid.UUID, text: str) -> dict:
    o = await _order(db, child, order_id)
    guess = parse_answer(text)
    right = guess == Decimal(o.answer)
    await lstore.record_attempt(db, child, o, correct=right, picked=text.strip(), source=_source(o), final=right or o.tries + 1 >= MAX_WRONG)
    if right:
        first = o.tries == 0 and o.hints_used == 0
        await _finish(db, child, o, "served", False)
        return {"correct": True, "done": True, "message": ("Exactly right!" if first else "You got it!") + ("" if o.job_id or o.duel_id else " Order served."), "tip": o.tip, "answer": o.answer,
                "explain": None if first else o.explain}
    o.tries += 1
    if o.tries >= MAX_WRONG:
        await _finish(db, child, o, "learned", True)
        return {"correct": False, "done": True, "revealed": True, "answer": o.answer, "explain": o.explain, "tip": 0,
                "message": "Let's work it out together. Here is how it goes. The next customer will be a little easier."}
    await db.commit()
    return {"correct": False, "done": False, "hint": o.hint1 if o.tries == 1 else o.hint2, "tries_left": MAX_WRONG - o.tries, "message": "Not quite. Have another go."}


async def hint(db: AsyncSession, child: Child, order_id: uuid.UUID) -> dict:
    """A hint is always available. Asking for the third one shows the way through, and counts as learning it, not as failing."""
    o = await _order(db, child, order_id)
    await lstore.record_hint(db, child, o, source=_source(o), final=max(o.hints_used + 1, o.tries) >= 3)
    o.hints_used += 1
    shown = max(o.hints_used, o.tries)
    if shown >= 3:
        await _finish(db, child, o, "learned", True)
        return {"done": True, "revealed": True, "answer": o.answer, "explain": o.explain, "message": "Here is how it goes. The next customer will be a little easier."}
    await db.commit()
    return {"done": False, "hint": o.hint1 if shown == 1 else o.hint2}


async def skip(db: AsyncSession, child: Child, order_id: uuid.UUID) -> dict:
    """No penalty and no mastery change: the customer 'comes back later'."""
    o = await _order(db, child, order_id, arrived=False)  # a job's question can be skipped, and it costs nothing
    await lstore.record_skip(db, child, o, source=_source(o))
    o.status, o.resolved_at = "skipped", datetime.now(timezone.utc)
    await db.commit()
    return {"done": True, "message": "No problem. That customer will come back another day."}


async def shown(db: AsyncSession, child: Child, order_id: uuid.UUID) -> dict:
    """The child's screen is now showing this question: start the clock for how long they take. Said once; saying it again changes nothing."""
    o = await _order(db, child, order_id, arrived=False)
    if o.shown_at is None:
        o.shown_at = datetime.now(timezone.utc)
        await db.commit()
    return {"ok": True}
