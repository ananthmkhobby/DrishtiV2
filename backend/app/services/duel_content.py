"""
Buddy Challenge content: the concepts two buddies learn together, each learning a different half and then challenging the other on it.

Everything a child can send is a pick from a fixed menu (how hard, which numbers, which story, which cheer): no word a child types ever
reaches the other child. A challenge is turned into a question here, in code, so its answer is known exactly. The sender sees what they
are sending but never the other child's answer, and the receiver gets the question at the level the sender picked, with the usual hints.

A concept has two halves (0 and 1). Each half has a short teach card (what the child learns first, and later what the buddy's half is) and
three story templates. `build(concept, half, level, pick, story)` makes the question; the three numbers are small indexes, checked.
"""
from __future__ import annotations

from dataclasses import dataclass

LEVELS = ("Easy", "Medium", "Tricky")
CHEERS = ("Good luck!", "You can do it!", "Take your time!", "Think about my tip!")


@dataclass(frozen=True)
class Half:
    title: str  # "Going round"
    card: tuple[str, ...]  # short steps, in plain words
    example: str
    stories: tuple[str, str, str]  # labels for the story menu
    skill: str  # the learning skill the question counts for


@dataclass(frozen=True)
class Concept:
    key: str
    title: str
    emoji: str
    tagline: str
    halves: tuple[Half, Half]


class Gen(dict):
    """text, answer, unit, hint1, hint2, explain: the same shape as a Market Day question."""


# ─── Rectangles: the way round, and covering up ─────────────────────────────

_DIMS = (((4, 3), (5, 2), (6, 3)), ((8, 5), (9, 6), (12, 7)), ((15, 8), (14, 9), (25, 12)))  # [level][pick] = (length, width)


def _rect_perimeter(level: int, pick: int, story: int) -> Gen:
    L, W = _DIMS[level][pick]
    p = 2 * (L + W)
    intro = (
        f"Your buddy's garden is {L} m long and {W} m wide. A fence goes all the way round the edge. How many metres of fence?",
        f"A photo frame is {L} cm long and {W} cm wide. Your buddy sticks ribbon all along its edge. How many cm of ribbon?",
        f"The school track is a rectangle, {L} m by {W} m. Your buddy runs once all the way round. How many metres is that?",
    )[story]
    return Gen(text=intro, answer=p, unit=("m", "cm", "m")[story],
               hint1="The way all round the edge is the perimeter. A rectangle has 4 sides: two long and two short.",
               hint2=f"Add every side: {L} + {W} + {L} + {W}. First {L} + {W} = {L + W}, then twice that.",
               explain=f"{L} + {W} + {L} + {W} = {p}. Or {L} + {W} = {L + W}, and double it is {p}.")


def _rect_area(level: int, pick: int, story: int) -> Gen:
    L, W = _DIMS[level][pick]
    a = L * W
    intro = (
        f"Your buddy is covering a floor {L} m long and {W} m wide with 1-metre square tiles. How many tiles?",
        f"Your buddy has a chocolate bar with {W} rows and {L} squares in each row. How many squares in all?",
        f"A notice board is {L} cm by {W} cm. Your buddy covers it with 1-cm squares of paper. How many squares?",
    )[story]
    return Gen(text=intro, answer=a, unit=None,
               hint1="The flat space inside is the area. Think of rows of squares: how many in a row, and how many rows?",
               hint2=f"{W} rows with {L} in each row. Count in {L}s, {W} times, or multiply {L} x {W}.",
               explain=f"{W} rows of {L} is {L} x {W} = {a}.")


# ─── Fair shares: sharing out, and a part of a group ────────────────────────

_SHARE = (((12, 3), (10, 5), (8, 4)), ((24, 4), (30, 6), (36, 9)), ((45, 5), (56, 7), (72, 8)))  # [level][pick] = (total, friends)
_THINGS = ("mangoes", "stickers", "marbles")


def _fair_share(level: int, pick: int, story: int) -> Gen:
    n, k = _SHARE[level][pick]
    t = _THINGS[story]
    each = n // k
    return Gen(text=f"Your buddy has {n} {t} to share equally among {k} friends. How many does each friend get?", answer=each, unit=None,
               hint1="Sharing equally means every friend gets the same. That is dividing.",
               hint2=f"Split {n} into {k} equal groups. How many in each group? Think: {k} times what makes {n}?",
               explain=f"{n} divided by {k} is {each}, because {k} x {each} = {n}.")


_PART = (((12, 2, 1), (8, 4, 1), (20, 4, 1)), ((12, 3, 1), (20, 5, 1), (18, 6, 1)), ((12, 4, 3), (20, 5, 2), (18, 3, 2)))  # (total, parts, how many parts)


def _part_group(level: int, pick: int, story: int) -> Gen:
    n, k, p = _PART[level][pick]
    t = _THINGS[story]
    each = n // k
    ans = each * p
    word = f"1/{k}" if p == 1 else f"{p}/{k}"
    tail = f" Then take {p} of those groups." if p > 1 else ""
    return Gen(text=f"Your buddy has {n} {t}. What is {word} of them?", answer=ans, unit=None,
               hint1=f"The bottom number {k} says: split into {k} equal groups. The top number says how many groups to take.",
               hint2=f"{n} split into {k} equal groups is {each} in each group.{tail}",
               explain=f"{n} / {k} = {each}." + (f" Taking {p} groups: {p} x {each} = {ans}." if p > 1 else f" So {word} of {n} is {each}."))


# ─── Shop maths: the bill, and the change ───────────────────────────────────

_BILL = (((4, 5), (3, 6), (5, 4)), ((6, 8), (7, 9), (8, 12)), ((12, 15), (9, 25), (14, 18)))  # (how many, price each)
_ITEMS = (("pencils", "pencil"), ("samosas", "samosa"), ("notebooks", "notebook"))


def _shop_bill(level: int, pick: int, story: int) -> Gen:
    q, p = _BILL[level][pick]
    many, one = _ITEMS[story]
    return Gen(text=f"Your buddy buys {q} {many}. One {one} costs ₹{p}. How much is the whole bill?", answer=q * p, unit="₹",
               hint1=f"Every {one} costs the same, so this is {q} lots of ₹{p}.",
               hint2=f"Add ₹{p} again and again, {q} times, or multiply {q} x {p}.",
               explain=f"{q} x {p} = {q * p}. The bill is ₹{q * p}.")


_CHANGE = (((20, 13), (50, 35), (10, 7)), ((100, 64), (50, 29), (100, 72)), ((500, 385), (200, 147), (100, 58)))  # (pays, cost)


def _shop_change(level: int, pick: int, story: int) -> Gen:
    pay, cost = _CHANGE[level][pick]
    many, _ = _ITEMS[story]
    return Gen(text=f"Your buddy buys {many} that cost ₹{cost} and pays with ₹{pay}. How much change comes back?", answer=pay - cost, unit="₹",
               hint1="Change is what is left over: what you paid, take away what it cost.",
               hint2=f"Count up from {cost} to {pay}, or work out {pay} - {cost}.",
               explain=f"{pay} - {cost} = {pay - cost}. The change is ₹{pay - cost}.")


CONCEPTS: tuple[Concept, ...] = (
    Concept("rectangles", "Rectangle Twins", "\U0001f4d0", "One of you learns the way round. The other learns what is inside.", (
        Half("The way round", ("Perimeter is the distance all the way round the edge.", "A rectangle has two long sides and two short sides.", "Add all four sides: length + width + length + width."),
             "A garden 5 m by 3 m: 5 + 3 + 5 + 3 = 16 m of fence.", ("Garden fence", "Photo frame ribbon", "School track"), "maths.young.measure"),
        Half("Covering up", ("Area is how much flat space is covered.", "Cover it with 1-metre squares and count: rows and squares in each row.", "Multiply: length x width."),
             "A floor 5 m by 3 m: 3 rows of 5 tiles = 15 tiles.", ("Floor tiles", "Chocolate bar", "Notice board"), "maths.middle.times"),
    )),
    Concept("shares", "Fair Shares", "\U0001f96d", "One of you learns sharing out. The other learns a part of a group.", (
        Half("Sharing out", ("To share equally, every friend gets the same.", "Sharing equally is dividing.", "Check it: friends x each should make the total."),
             "12 mangoes among 3 friends: 12 / 3 = 4 each, because 3 x 4 = 12.", ("Mangoes", "Stickers", "Marbles"), "maths.young.share"),
        Half("A part of a group", ("A fraction says: split into equal groups.", "The bottom number is how many groups. The top number is how many groups to take.", "1/4 of 12 is one group when 12 is split in 4."),
             "1/4 of 12: 12 / 4 = 3. So 1/4 of 12 is 3.", ("Mangoes", "Stickers", "Marbles"), "maths.middle.fractions"),
    )),
    Concept("shop", "Shop Pair", "\U0001f6d2", "One of you learns the bill. The other learns the change.", (
        Half("The whole bill", ("Things that cost the same make a times question.", "4 pencils at ₹5 each is 4 lots of ₹5.", "Multiply how many by the price of one."),
             "4 pencils at ₹5: 4 x 5 = ₹20.", ("Pencils", "Samosas", "Notebooks"), "maths.middle.times"),
        Half("Giving change", ("Change is what comes back when you pay more than it costs.", "Take away: what you paid, minus what it cost.", "Or count up from the cost to what you paid."),
             "Pay ₹20 for ₹13: 20 - 13 = ₹7 change.", ("Pencils", "Samosas", "Notebooks"), "maths.young.addsub"),
    )),
)
BY_KEY = {c.key: c for c in CONCEPTS}
_MAKERS = {"rectangles": (_rect_perimeter, _rect_area), "shares": (_fair_share, _part_group), "shop": (_shop_bill, _shop_change)}


def valid(concept: str) -> bool:
    return concept in BY_KEY


def clean(params: dict) -> dict | None:
    """A challenge's picks, if every one is in range; otherwise None. Nothing else is kept."""
    try:
        out = {"level": int(params["level"]), "pick": int(params["pick"]), "story": int(params["story"]), "cheer": int(params.get("cheer", 0))}
    except (KeyError, TypeError, ValueError):
        return None
    return out if 0 <= out["level"] < 3 and 0 <= out["pick"] < 3 and 0 <= out["story"] < 3 and 0 <= out["cheer"] < len(CHEERS) else None


def build(concept: str, half: int, params: dict) -> Gen:
    return _MAKERS[concept][half](params["level"], params["pick"], params["story"])


def menu(concept: str, half: int) -> dict:
    """What the sender can pick from, with the question each pick makes so they can see what they are sending."""
    c = BY_KEY[concept]
    return {"levels": list(LEVELS), "stories": list(c.halves[half].stories), "cheers": list(CHEERS), "picks": 3}


def card(concept: str, half: int) -> dict:
    h = BY_KEY[concept].halves[half]
    return {"title": h.title, "steps": list(h.card), "example": h.example}


def skill(concept: str, half: int) -> str:
    return BY_KEY[concept].halves[half].skill
