"""
Missions: knowledge quests with a story, built on the same job engine as the deliveries.

A delivery carries something from A to B. A mission gives the child a problem to solve in town: "Granny's brass pot has gone dull: find what
will make it shine." The child works out WHAT TO ASK FOR from a real use (acids dissolve tarnish), buys it (a bill that belongs to the story),
reads the street sign at the corner, and meets the same idea again at the door in another real-life use (lemon juice on cut apples). So the
science is not a fact stuck on the end: it is why they went to that shop and asked for that thing.

Each mission is a list of STOPS. A stop is a shop or a door (a place of some kind, drawn at random so no two runs are the same), a spot
on the street, or a moment on the way, and each has a Challenge: authored here, or made by challenges.py (puzzles, deduction, reading the
town). Add a mission by adding one entry here; the engine, the screens and the tests do not change.

The science is written to be true at a child's level. Where a use is only roughly right, the explanation says what is going on instead of
a rule of thumb: that is what lets the same idea carry to the next question.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Callable

from app.jobs import challenges as ch
from app.services import friends_cast, town


@dataclass
class Ctx:
    rng: random.Random
    band: str
    level: int  # 1-3: how hard to make puzzles and bills for this child
    places: list[str]  # the places chosen so far, in order
    prev: str  # the place just before this stop
    nxt: str  # the place just after (for a spot on the street)
    spot: dict | None = None  # where a spot on the street is


@dataclass(frozen=True)
class Stop:
    role: str  # pickup | errand | dropoff | spot | event
    label: str = ""  # what the child is told: "Ask for the right thing at {place}"
    kinds: tuple[str, ...] = ()  # kinds of place to draw from ("friend" allowed)
    same_as: int | None = None  # stay at the place of an earlier stop
    make: Callable[[Ctx], ch.Challenge] | None = None
    who: str = "Shopkeeper"  # who is speaking, for the question card


@dataclass(frozen=True)
class Mission:
    key: str
    title: str
    emoji: str
    bands: tuple[str, ...]
    story: str  # what the child is told when the order arrives
    stops: tuple[Stop, ...]
    topics: tuple[str, ...]  # learner-model topics it exercises (subject.topic), for choosing what to offer next
    interests: tuple[str, ...] = ()
    what: str = ""  # a short phrase for the notification: "a lemon"


def _shop_theme(plural: str, singular: str) -> dict:
    return {"stall": "", "emoji": "", "items": [(plural, singular)]}


def _bill(plural: str, singular: str, who: str) -> Callable[[Ctx], ch.Challenge]:
    return lambda c: ch.buy(c.rng, 1 if c.level <= 1 else 2, plural, singular, who)


def _spot(c: Ctx) -> ch.Challenge:
    """A moment on the street: read the sign if the spot is a corner, count side streets if there are some to count, otherwise find a pattern."""
    street = ch.street_at(c.spot["x"]) if c.spot else None
    if street is not None:
        return ch.street_name(c.rng, street)
    return ch.count_streets(c.prev, c.nxt) or ch.sequence(c.rng, c.level, "shutters")


def _q(text, right, wrong, h1, h2, explain, subject, topic, bloom="understand", level=2):
    return lambda c: ch.choice(c.rng, text, right, wrong, hint1=h1, hint2=h2, explain=explain, subject=subject, topic=topic, bloom=bloom, level=level)


MISSIONS: tuple[Mission, ...] = (
    Mission(
        "lemon-pot", "The dull brass pot", "\U0001f34b", ("middle", "upper"),
        "Granny's brass pot has gone dull and brown, and the festival is tomorrow. Find what will make it shine again.",
        (
            Stop("errand", "Ask for the right thing at {place}", ("grocery",), make=_q(
                "Granny's brass pot is dull and brownish. You are at the fruit and grocery shop. What do you ask for to make it shine?",
                "A lemon, and a pinch of salt", ("A packet of sugar", "A bottle of cold water"),
                "The dull brown coating on brass needs something that can dissolve it.", "Sour things like lemons contain an acid, and acids can dissolve that kind of coating.",
                "Dull brass has a thin coating of copper compounds. The acid in lemon juice dissolves it, and the salt helps scrub it off. Sugar and plain water cannot do that.",
                "science", "acids", "apply", 2)),
            Stop("errand", "Pay for the lemons at {place}", same_as=0, make=_bill("lemons", "lemon", "Granny")),
            Stop("spot", "Read the street sign at the corner", make=_spot, who="A street sign"),
            Stop("dropoff", "Take it to {place}", ("home",), who="Granny", make=_q(
                "Granny's pot is shining! For the party she squeezes lemon juice on the cut apple slices. Why?",
                "The acid slows down the apple turning brown", ("It makes the apple sweeter", "It makes the apple colder"),
                "Cut apples turn brown when the air reaches them.", "Lemon juice is an acid, and acid slows that change.",
                "Cut apples turn brown when they meet air. The acid in lemon juice slows that down, so the slices stay fresh-looking. It is the same sourness that cleaned the pot.",
                "science", "acids", "understand", 2)),
        ),
        ("science.acids", "maths.money", "life.navigate"), ("cooking",), "a lemon"),

    Mission(
        "turmeric-soap", "The turmeric stain", "\U0001f9c2", ("middle", "upper"),
        "Meena's white kurta has a yellow turmeric stain. When she rubbed it with soap, the stain turned red. She wants to know why.",
        (
            Stop("errand", "Get the powder at {place}", ("grocery",), make=_q(
                "Meena wants to test soap. Which kitchen powder changes colour when soap touches it?",
                "Turmeric (haldi)", ("Sugar", "Wheat flour"),
                "Think about which kitchen powder is bright yellow, and what you have seen happen to a turmeric stain.", "Turmeric contains a yellow colour that reacts to some things.",
                "Turmeric contains a natural yellow colour called curcumin. It stays yellow in acids and turns red-brown with a base, such as soap. That is why turmeric stains go red with soap. Sugar and flour do not change colour like that.",
                "science", "indicators", "apply", 2)),
            Stop("errand", "Pay for the turmeric at {place}", same_as=0, make=_bill("packets of turmeric", "packet of turmeric", "Meena")),
            Stop("spot", "Read the street sign at the corner", make=_spot, who="A street sign"),
            Stop("dropoff", "Take it to {place}", ("home",), who="Meena", make=_q(
                "Soap turned the turmeric stain red. Now Meena squeezes lemon juice onto the red patch. What do you expect to see?",
                "It turns back towards yellow, because lemon is an acid", ("It turns blue", "Nothing changes at all"),
                "Turmeric is yellow with acids and red with bases. Which one is soap, and which is lemon?", "Soap is a base. Lemon is an acid, the opposite.",
                "Turmeric is yellow in acids and red in bases. Soap is a base, so the stain went red. Lemon is an acid, so it pushes the colour back towards yellow. Scientists use colour-changing things like this to tell acids from bases.",
                "science", "indicators", "analyze", 3)),
        ),
        ("science.indicators", "maths.money", "life.navigate"), ("cooking",), "turmeric"),

    Mission(
        "paneer", "Paneer for dinner", "\U0001f9c0", ("middle", "upper"),
        "Sunita wants to make fresh paneer for dinner. She needs milk, and something sour to split it.",
        (
            Stop("errand", "Buy the milk at {place}", ("dairy",), make=_q(
                "Paneer is a soft cheese made from a liquid. What do you buy at the dairy to make it?",
                "Full-cream milk", ("A bottle of water", "A packet of sugar"),
                "Paneer is a solid made from something an animal gives us.", "Which of these is a creamy liquid with fat and protein in it?",
                "Paneer is made from milk. Full-cream milk works best because it has more fat and protein to turn into paneer.", "science", "acids", "remember", 1)),
            Stop("errand", "Pay for the milk at {place}", same_as=0, make=_bill("litres of milk", "litre of milk", "Sunita")),
            Stop("errand", "Ask for the sour thing at {place}", ("grocery",), make=_q(
                "Hot milk is in the pan. What do you ask for to make little white lumps (the start of paneer) appear?",
                "Lemon juice (something sour)", ("Sugar", "Cold water"),
                "The lumps form when the milk meets something very different from itself.", "Sour things are acids.",
                "Sour things such as lemon juice are acids. An acid makes the protein in hot milk clump into soft white lumps called curds. Pressed together, they become paneer. Sugar and cold water do not do that.", "science", "acids", "apply", 2)),
            Stop("dropoff", "Take it to {place}", ("home",), who="Sunita", make=_q(
                "Sunita pours the lemon juice into the hot milk and white lumps appear. Why?",
                "The acid makes the milk's protein clump together", ("The lemon makes the milk heavier", "The pan makes the lemon melt"),
                "Milk has protein in it. What could make protein stick together?", "Acids change the protein in milk so that it clumps.",
                "Milk protein stays spread out in the liquid. An acid changes its shape so it sticks together in clumps (curds), leaving a watery liquid (whey) behind. The same thing happens when milk goes sour by itself.",
                "science", "acids", "understand", 3)),
        ),
        ("science.acids", "maths.money"), ("cooking",), "milk and lemon"),

    Mission(
        "plant-thirst", "The thirsty plants", "\U0001f335", ("young", "middle"),
        "The nursery has a cactus, a fern and a lotus to deliver, and each one needs a different amount of water.",
        (
            Stop("pickup", "Choose at {place}", ("nursery",), who="The gardener", make=_q(
                "Which of these plants needs the LEAST water?", "The cactus", ("The fern", "The lotus"),
                "One of these plants grows in the desert, where it hardly ever rains.", "A lotus grows in ponds, so it already has plenty of water.",
                "Cacti live in deserts. Their thick stems store water, so they need very little. A lotus grows in water and a fern likes damp shade.", "science", "plants", "remember", 1)),
            Stop("spot", "Read the street sign at the corner", make=_spot, who="A street sign"),
            Stop("dropoff", "Take them to {place}", ("home", "school", "clinic"), who="The customer", make=_q(
                "Why do we put plants near a sunny window?", "Plants use sunlight to make their food", ("Plants like to watch the street", "Sunlight keeps the pot warm"),
                "Plants do not eat like we do. What do they need from the Sun?", "Leaves catch sunlight and use it, with air and water, to make food.",
                "Plants make their own food using sunlight, air and water. A sunny window gives them the light they need to grow.", "science", "plants", "understand", 1)),
        ),
        ("science.plants", "life.navigate"), ("nature", "drawing"), "plants"),

    Mission(
        "hot-soup", "The hot soup", "\U0001f372", ("young", "middle"),
        "The cafe has a pot of soup for a customer who is feeling poorly. It is very hot, so you will need to carry it with care.",
        (
            Stop("pickup", "Carry it from {place}", ("cafe", "sweets", "juice"), who="The cook", make=_q(
                "The soup is steaming. What is the safest way to carry it?", "With a lid on, holding the sides, walking slowly", ("Hold the top of the bowl and run", "Swing it so it cools down"),
                "Steam means it is hot enough to burn. Think about where your hands should be.", "A lid stops it spilling and holding the sides keeps your fingers away from the heat.",
                "Hot food can burn skin badly. A lid keeps it in, holding the sides keeps your hands safe, and walking slowly stops spills.", "life", "hot", "apply", 1)),
            Stop("spot", "Read the street sign at the corner", make=_spot, who="A street sign"),
            Stop("dropoff", "Take it to {place}", ("home", "school", "clinic"), who="The customer", make=_q(
                "Why does the soup stop steaming after a while?", "It gives its heat to the air and gets cooler", ("The soup is tired", "The steam goes back into the Sun"),
                "Things that are hot slowly warm the air around them. What happens to the soup?", "Heat moves from the hot soup into the cooler air, so the soup cools down.",
                "Heat always moves from hot things to cooler things. The soup warms the air around it and slowly gets cooler itself.", "science", "hot", "understand", 1)),
        ),
        ("science.heat", "life.navigate"), ("cooking",), "hot soup"),

    Mission(
        "who-is-it", "Who is it for?", "\U0001f575️", ("young", "middle", "upper"),
        "A parcel must reach exactly the right person, and several people are waiting. You will need to look carefully, and think.",
        (
            Stop("pickup", "Open the shutter code at {place}", ("sweets", "cafe", "stationery", "books", "juice"), make=lambda c: ch.sequence(c.rng, c.level, "shutters")),
            Stop("dropoff", "Hand it over at {place}", ("home", "school"), who="A crowd at the door", make=lambda c: ch.identify(c.rng, c.level)),
        ),
        ("maths.patterns", "life.identify"), (), "a parcel"),

    Mission(
        "fruit-scale", "The broken scale", "⚖️", ("middle", "upper"),
        "The fruit seller's scale is broken. Help her work out the weights, then deliver the bill.",
        (
            Stop("errand", "Help at {place}", ("grocery",), make=lambda c: ch.balance(c.rng, c.level)),
            Stop("spot", "Spot the pattern at the corner", make=lambda c: ch.sequence(c.rng, c.level, "crates"), who="A pattern on the wall"),
            Stop("dropoff", "Take the bill to {place}", ("home",), who="The customer", make=_bill("kilos of mangoes", "kilo of mangoes", "the customer")),
        ),
        ("maths.balance", "maths.patterns", "maths.money"), (), "a bill"),

    Mission(
        "medicine-dose", "The right dose", "\U0001f48a", ("middle", "upper"),
        "Hari's mother needs her medicine. The doctor wrote the dose, and you must read it carefully.",
        (
            Stop("pickup", "Check the label at {place}", ("pharmacy", "clinic"), who="The pharmacist", make=_q(
                "Before you take the medicine from the shelf, what must you check on the label?",
                "That the name is Hari's mother's, and that it has not expired", ("The colour of the box", "How shiny the label is"),
                "Medicine is made for one person, and it stops being safe after a date.", "Look for a name and a date.",
                "A label tells you who the medicine is for and when it stops being safe. Check both every time.", "life", "medicine", "apply", 2)),
            Stop("errand", "Work out the tablets at {place}", same_as=0, who="The pharmacist", make=lambda c: ch.Challenge(
                text="The label says: 2 tablets, 3 times a day, for 4 days. How many tablets does Hari's mother need altogether?", answer="24",
                hint1="First find how many she takes in one day.", hint2="2 tablets, 3 times a day is 2 × 3 tablets each day. Then multiply by the number of days.",
                explain="2 × 3 = 6 tablets a day. 6 × 4 days = 24 tablets.", subject="maths", topic="dosage", bloom="apply", level=2, skill="maths.middle.times")),
            Stop("dropoff", "Hand it over at {place}", ("home",), who="Hari's family", make=_q(
                "At the door, who should you give the medicine to?", "The person named on the label, or a grown-up who lives there", ("Any child who opens the door", "Nobody: leave it at the gate"),
                "Medicine should only reach the right hands.", "A parcel left on its own can be taken by anyone.",
                "Hand medicine to the person it is for, or to a grown-up in their home. Never leave it unattended, and never give it to someone who is not meant to take it.", "life", "medicine", "evaluate", 2)),
        ),
        ("life.medicine", "maths.dosage"), (), "medicine"),

    Mission(
        "cricket-average", "The scorer's average", "\U0001f3cf", ("middle", "upper"),
        "The school team's scorer needs the batters' average before the match, and a kit bag delivered.",
        (
            Stop("pickup", "Work out the average at {place}", ("sports",), who="The coach", make=lambda c: _average(c)),
            Stop("spot", "Read the street sign at the corner", make=_spot, who="A street sign"),
            Stop("dropoff", "Take it to {place}", ("school", "friend"), who="The captain", make=_q(
                "Your team lost the match, and the captain is upset. What helps most?", "Say 'Well played, let's practise together'", ("Say it was all their fault", "Walk away without a word"),
                "Think about how you would like to be spoken to.", "Kind words help a team do better next time.", "Encouragement helps people try again. Blame only makes things worse.", "life", "sport", "evaluate", 2)),
        ),
        ("maths.averages", "life.sport", "life.navigate"), ("cricket", "football"), "a kit bag"),
)
BY_KEY = {m.key: m for m in MISSIONS}


def _average(c: Ctx) -> ch.Challenge:
    n = 3 if c.level <= 2 else 4
    mean = c.rng.randint(12, 40)
    spread = [c.rng.randint(-8, 8) for _ in range(n - 1)]
    scores = [mean + s for s in spread] + [mean - sum(spread)]
    c.rng.shuffle(scores)
    return ch.Challenge(
        text=f"The batters scored {', '.join(map(str, scores[:-1]))} and {scores[-1]} runs. What is their average?", answer=str(mean),
        hint1="An average shares the total out equally. First find the total.", hint2=f"The total is {sum(scores)}. Now share it between {n} batters.",
        explain=f"{' + '.join(map(str, scores))} = {sum(scores)}. {sum(scores)} ÷ {n} = {mean} runs each, on average.", subject="maths", topic="averages", bloom="apply", level=min(3, c.level + 1))


def eligible(band: str) -> list[Mission]:
    return [m for m in MISSIONS if band in m.bands]


def plan(m: Mission, rng: random.Random, band: str, level: int, avoid: tuple[str, ...] = ()) -> list[dict]:
    """Where the mission goes and what it asks. Everything about the answers stays in `ch` (server side): the browser is never sent it."""
    places: list[str | None] = []
    friends = [f"friend:{f.id}" for f in friends_cast.CAST]
    for i, s in enumerate(m.stops):
        if s.role in ("spot", "event"):
            places.append(None)
        elif s.same_as is not None:
            places.append(places[s.same_as])
        else:
            pool = [p.id for p in town.PLACES if p.kind in s.kinds and p.id not in avoid and p.id not in [x for x in places if x]]
            if "friend" in s.kinds:
                pool += friends
            pool = pool or [p.id for p in town.PLACES if p.kind in s.kinds]
            places.append(rng.choice(pool))
    stages = []
    for i, s in enumerate(m.stops):
        prev = next((p for p in reversed(places[:i]) if p), next(p for p in places if p))
        nxt = next((p for p in places[i + 1:] if p), prev)
        stage: dict = {"i": i, "label": s.label, "reached": False}
        if s.role in ("spot", "event"):
            spot = town.midway(prev, nxt)
            stage.update(type="spot", role="spot", at=spot, order_id=None, who=s.who, who_emoji="\U0001faa7")
            ctx = Ctx(rng, band, level, [p for p in places if p], prev, nxt, spot)
            stage["label"] = s.label or "Look around"
        else:
            place = town.view(places[i])
            stage.update(type="visit", role=s.role, place=places[i], order_id=None, who=s.who if s.who != "Shopkeeper" else f"Shopkeeper at {place['name']}"[:40], who_emoji=place["emoji"])
            stage["label"] = s.label.format(place=place["name"])
            ctx = Ctx(rng, band, level, [p for p in places if p], prev, nxt)
        stage["ch"] = s.make(ctx).dict()
        if stage["type"] == "spot" and stage["ch"].get("topic") == "navigate":  # the question is "what is this street called?": the stage must not say
            stage["at"] = {**stage["at"], "name": "the corner"}
        stages.append(stage)
    return stages
