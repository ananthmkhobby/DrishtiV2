"""
Challenges that are not just "a question": puzzles, deduction, and reading the town. Each is a Challenge, the one shape every stage of a
job asks (text, an exact answer, two hints, an explanation), whether it is authored (missions.py) or made here.

Everything is built from a seeded generator and checked in code, so a puzzle always has exactly one right answer and the answer is
never in doubt. No model is involved.

  sequence       "the numbers on the crates go 4, 8, 12, 16: what comes next?"   pattern finding, three levels
  balance        "3 mangoes weigh as much as 5 oranges..."                       reasoning with equal weights, three levels
  identify       four people wait; clues say which one the parcel is for          deduction. Only one person fits every clue, by construction
  street_name    "look at the blue sign: what is this street called?"             reading the world
  count_streets  "how many side streets are between here and there?"              looking ahead, counting
  buy            "lemons are ₹6 each, you need 4 and pay ₹50: what is your change?"   a bill that belongs to the story
"""
from __future__ import annotations

import random
from dataclasses import asdict, dataclass, field

from app.services import town


@dataclass
class Challenge:
    text: str
    answer: str  # a number as text, or the position of the right option
    hint1: str
    hint2: str
    explain: str
    options: list[str] | None = None
    unit: str | None = None
    subject: str = "maths"  # maths | science | life
    topic: str = "puzzle"
    bloom: str = "apply"
    level: int = 1
    skill: str | None = None  # a maths skill key from skills.py when this should also feed the daily adventure's mastery

    @property
    def skill_key(self) -> str:
        return self.skill or f"{self.subject}.{self.topic}"

    def dict(self) -> dict:
        return asdict(self)


def choice(rng: random.Random, text: str, right: str, wrong: tuple[str, ...], *, hint1: str, hint2: str, explain: str, subject: str, topic: str, bloom: str = "understand", level: int = 2) -> Challenge:
    """A multiple-choice challenge with the options in a seeded order."""
    options = [right, *wrong]
    rng.shuffle(options)
    return Challenge(text=text, answer=str(options.index(right)), options=options, hint1=hint1, hint2=hint2, explain=explain, subject=subject, topic=topic, bloom=bloom, level=level)


# ─── number patterns ────────────────────────────────────────────────────────

def sequence(rng: random.Random, level: int, noun: str = "crates") -> Challenge:
    """What comes next. Level 1 counts on by the same step, 2 multiplies or alternates two steps, 3 has steps that grow."""
    if level <= 1:
        s, d = rng.randint(2, 12), rng.randint(2, 6)
        terms = [s + d * i for i in range(6)]
        rule, tip = f"each number is {d} more than the one before", f"The jump from one number to the next is always the same. How big is it?"
    elif level == 2 and rng.random() < 0.5:
        s, m = rng.randint(1, 4), rng.choice((2, 3))
        terms = [s * m**i for i in range(6)]
        rule, tip = f"each number is {m} times the one before", "The numbers grow faster and faster. Try dividing one by the one before it."
    elif level == 2:
        s, a, b = rng.randint(1, 9), rng.randint(2, 5), rng.randint(6, 9)
        terms = [s]
        for i in range(5):
            terms.append(terms[-1] + (a if i % 2 == 0 else b))
        rule, tip = f"the jumps alternate: {a}, then {b}, then {a}, then {b}", "The jump is not always the same. Write the jumps down."
    else:
        s, d, e = rng.randint(1, 6), rng.randint(1, 4), rng.randint(1, 3)
        terms, step = [s], d
        for _ in range(5):
            terms.append(terms[-1] + step)
            step += e
        rule, tip = f"the jumps themselves grow by {e} each time", "Look at the jumps between the numbers. Do those jumps follow a pattern too?"
    shown, ans = terms[:4], terms[4]
    return Challenge(
        text=f"The numbers painted on the {noun} go: {', '.join(map(str, shown))}, … What number comes next?", answer=str(ans),
        hint1=tip, hint2=f"The first jump is {shown[1] - shown[0]}, and the next one is {shown[2] - shown[1]}.",
        explain=f"In this pattern {rule}, so after {shown[-1]} comes {ans}.", subject="maths", topic="patterns", bloom="analyze", level=level,
    )


# ─── weights ────────────────────────────────────────────────────────────────

def balance(rng: random.Random, level: int) -> Challenge:
    """Reasoning with things that weigh the same. Level 1 shares a total, 2 swaps one fruit for another, 3 chains two swaps."""
    if level <= 1:
        k, each = rng.randint(2, 5), rng.choice((60, 80, 100, 120, 150))
        return Challenge(text=f"{k} identical apples weigh {k * each} g altogether. How much does 1 apple weigh?", answer=str(each), unit="g",
                         hint1="They all weigh the same. How can you share the total equally?", hint2=f"Share {k * each} g between {k} apples.",
                         explain=f"{k * each} g ÷ {k} = {each} g for each apple.", subject="maths", topic="balance", bloom="apply", level=1)
    if level == 2:
        a, b = rng.choice(((2, 3), (3, 4), (3, 5), (2, 5), (4, 5))), rng.choice((60, 80, 90, 120))
        a_n, b_n = a
        # a_n mangoes weigh the same as b_n oranges: one orange is `b` g, so a_n mangoes weigh b_n * b, and one mango weighs b_n * b / a_n
        total = b_n * b
        if total % a_n:
            b = b * a_n
            total = b_n * b
        return Challenge(text=f"{a_n} mangoes weigh exactly the same as {b_n} oranges. One orange weighs {b} g. How much does 1 mango weigh?", answer=str(total // a_n), unit="g",
                         hint1=f"First find how much {b_n} oranges weigh. That is the same as {a_n} mangoes.", hint2=f"{b_n} oranges weigh {total} g, so {a_n} mangoes weigh {total} g. Share that between {a_n} mangoes.",
                         explain=f"{b_n} oranges weigh {b_n} × {b} = {total} g. {a_n} mangoes weigh the same, so 1 mango weighs {total} ÷ {a_n} = {total // a_n} g.", subject="maths", topic="balance", bloom="analyze", level=2)
    o = rng.choice((60, 80, 90, 100))
    m, w = rng.choice((2, 3)), rng.choice((2, 3))
    return Challenge(text=f"1 mango weighs the same as {m} oranges, and 1 melon weighs the same as {w} mangoes. One orange weighs {o} g. How much does 1 melon weigh?", answer=str(o * m * w), unit="g",
                     hint1="Work in steps: oranges to a mango first, then mangoes to a melon.", hint2=f"1 mango weighs {m} × {o} = {m * o} g. A melon is {w} mangoes.",
                     explain=f"1 mango = {m} × {o} = {m * o} g. 1 melon = {w} × {m * o} = {o * m * w} g.", subject="maths", topic="balance", bloom="analyze", level=3)


# ─── who is it for? ─────────────────────────────────────────────────────────

SHIRTS = ("red", "blue", "green", "yellow", "orange", "purple")
HOLDING = ("an umbrella", "a bag", "a book", "a ball", "flowers")
FACES = ("\U0001f467", "\U0001f466", "\U0001f469", "\U0001f468", "\U0001f9d3")
ATTRS = ("shirt", "holding", "cap", "glasses")


def _says(person: dict, attr: str, negative: bool = False) -> str:
    if attr == "shirt":
        return f"in a {person['shirt']} shirt"
    if attr == "holding":
        return f"holding {person['holding']}"
    if attr == "cap":
        return "wearing a cap" if person["cap"] else "not wearing a cap"
    return "wearing glasses" if person["glasses"] else "not wearing glasses"


def _describe(p: dict) -> str:
    return f"{p['face']} {_says(p, 'shirt')}, {_says(p, 'holding')}, {'with' if p['cap'] else 'no'} cap, {'with' if p['glasses'] else 'no'} glasses"


def identify(rng: random.Random, level: int) -> Challenge:
    """
    Several people are waiting and the clues say which one the parcel is for. The clues are chosen so that exactly one person fits every
    one of them (checked by trying everyone), and the child cannot find the person by guessing a colour: they have to rule people out.
    """
    n = 3 if level <= 1 else 4 if level == 2 else 5
    for _ in range(200):
        shirts = rng.sample(SHIRTS, n) if level <= 1 else [rng.choice(SHIRTS[:3 if level >= 3 else 4]) for _ in range(n)]
        people = [{"face": FACES[i % len(FACES)], "shirt": shirts[i], "holding": rng.choice(HOLDING), "cap": rng.random() < 0.5, "glasses": rng.random() < 0.5} for i in range(n)]
        target = rng.randrange(n)
        want = 2 if level <= 1 else 3 if level == 2 else 4
        attrs = rng.sample(ATTRS, want)
        clues = [(a, people[target]) for a in attrs]
        fits = lambda p: all(_says(p, a) == _says(people[target], a) for a, _ in clues)  # noqa: E731
        matching = [i for i, p in enumerate(people) if fits(p)]
        # the puzzle must need the clues together: no single clue may name the person on its own
        alone = [len([q for q in people if _says(q, a) == _says(people[target], a)]) for a in attrs]
        if matching == [target] and (level <= 1 or min(alone) > 1):
            break
    else:  # a very unlucky draw: fall back to a puzzle that is always unique
        shirts = rng.sample(SHIRTS, n)
        people = [{"face": FACES[i % len(FACES)], "shirt": shirts[i], "holding": HOLDING[i % len(HOLDING)], "cap": bool(i % 2), "glasses": bool(i % 3 == 0)} for i in range(n)]
        target, attrs = rng.randrange(n), ["shirt", "holding"]
        matching = [target]
    tp = people[target]
    clue_text = " and ".join(_says(tp, a) for a in attrs)
    after_first = [i for i, p in enumerate(people) if _says(p, attrs[0]) == _says(tp, attrs[0])]
    options = [_describe(p) for p in people]
    return Challenge(
        text=f"The parcel is for the customer who is {clue_text}. Four people are waiting at the door. Who do you hand it to?".replace("Four", {3: "Three", 4: "Four", 5: "Five"}[n]),
        answer=str(target), options=options, hint1="Take the clues one at a time and rule out everyone who does not fit.",
        hint2=f"Using only the first clue ({_says(tp, attrs[0])}), {len(after_first)} {'person fits' if len(after_first) == 1 else 'people fit'}. Now check the next clue on them.",
        explain=f"Only one person is {clue_text}: {options[target]}. Checking everyone against every clue is how you make sure a parcel reaches the right person.",
        subject="life", topic="identify", bloom="analyze", level=level)


# ─── reading the town ───────────────────────────────────────────────────────

def street_at(x: float) -> town.CrossStreet | None:
    return next((c for c in town.CROSS_STREETS if abs(c.x - x) < 0.5), None)


def street_name(rng: random.Random, street: town.CrossStreet) -> Challenge:
    others = [c.name for c in town.CROSS_STREETS if c.id != street.id]
    return choice(rng, "Look at the blue sign on the post at this corner. What is this street called?", street.name, tuple(rng.sample(others, 2)),
                  hint1="Streets have their names on blue signs on posts at the corners.", hint2="Turn around slowly. The sign is on a post by the pavement, with white letters.",
                  explain=f"This is {street.name}. Reading the street sign tells you exactly where you are.", subject="life", topic="navigate", bloom="remember", level=1)


def count_streets(a: str, b: str) -> Challenge | None:
    """How many side streets lie between two places along the lane. None when there are none to count (so something else is asked)."""
    pts = town.route(a, b)
    lane = [p for p in pts if abs(p[1]) < 0.01]
    if len(lane) < 2:
        return None
    lo, hi = sorted((lane[0][0], lane[-1][0]))
    between = [c for c in town.CROSS_STREETS if lo + 0.5 < c.x < hi - 0.5]
    start, end = town.view(a), town.view(b)
    if not between:
        return None
    n = len(between)
    names = ", ".join(c.name for c in between)
    return Challenge(text=f"Look along the lane. How many side streets (each has a blue sign) are there between {start['street_name']} and {end['street_name']}, not counting those two?", answer=str(n),
                     hint1="Each side street has a blue sign on a post. Look along the lane and count them as you pass.", hint2="Do not count the street you start on, or the street you are heading for.",
                     explain=f"There {'is' if n == 1 else 'are'} {n} in between: {names}.", subject="maths", topic="counting", bloom="apply", level=1 if n <= 2 else 2)


# ─── a bill that belongs to the story ───────────────────────────────────────

def buy(rng: random.Random, level: int, plural: str, singular: str, who: str, prices: tuple[int, ...] = (5, 6, 8, 9, 12, 15, 18, 20)) -> Challenge:
    """The cost of what the story needs, and (from level 2) the change. It also feeds the daily adventure's 'which operation' skill."""
    p, n = rng.choice(prices), rng.randint(2, 6)
    total = p * n
    if level <= 1:
        return Challenge(text=f"One {singular} costs ₹{p}. {who} needs {n}. How much will {who} pay in all?", answer=str(total), unit="₹",
                         hint1="The same price, again and again. Which operation finds the total?", hint2=f"Try {p} × {n}, or add {p} again and again, {n} times.",
                         explain=f"{n} × ₹{p} = ₹{total}.", subject="maths", topic="money", bloom="apply", level=1, skill="maths.middle.words")
    pay = (total // 50 + 1) * 50
    return Challenge(text=f"One {singular} costs ₹{p}. {who} buys {n} and pays with ₹{pay}. How much change comes back?", answer=str(pay - total), unit="₹",
                     hint1="First find the total cost. Then see how much more than that was paid.", hint2=f"The total is {n} × {p} = {total}. Now {pay} − {total}.",
                     explain=f"Total: {n} × ₹{p} = ₹{total}. Change: ₹{pay} − ₹{total} = ₹{pay - total}.", subject="maths", topic="money", bloom="apply", level=2, skill="maths.middle.words")
