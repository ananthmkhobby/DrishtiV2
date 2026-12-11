"""
Kinds of delivery job. A kind of job is a row of data: where it starts, where it can go, what is carried, and what it teaches.
To add a variant (a pet-food run, a school-supplies run), add a Template here and, if it needs new questions, add them to content.py.
The engine, the routes, the directions, the screens and the tests do not change.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Template:
    key: str
    title: str
    emoji: str
    pickup_kinds: tuple[str, ...]  # kinds of place (town.py) the order can start at
    drop_kinds: tuple[str, ...]  # kinds it can go to; "friend" means one of the friends on the lane
    items: tuple[tuple[str, str], ...]  # (plural, singular) of what is carried: these are the words in the maths question
    topics: tuple[str, ...]  # topics (content.py) for the question at the door; the first is the main one
    interests: tuple[str, ...] = ()  # child interests that make this kind of job a little more likely


TEMPLATES: tuple[Template, ...] = (
    Template("sweets", "Sweets run", "\U0001f36c", ("sweets",), ("home", "school", "friend"),
             (("laddoos", "laddoo"), ("jalebis", "jalebi"), ("barfis", "barfi")), ("hygiene", "address"), ("cooking",)),
    Template("hot_food", "Hot food run", "\U0001f958", ("cafe",), ("home", "school", "friend"),
             (("samosas", "samosa"), ("idlis", "idli"), ("dosas", "dosa"), ("vadas", "vada")), ("hot", "time"), ("cooking",)),
    Template("cold", "Cold treats run", "\U0001f366", ("icecream", "juice"), ("home", "school", "friend"),
             (("ice creams", "ice cream"), ("fruit juices", "fruit juice"), ("kulfis", "kulfi")), ("cold", "address")),
    Template("flowers", "Flowers and plants run", "\U0001f33a", ("florist", "nursery"), ("home", "clinic", "school", "friend"),
             (("flower garlands", "flower garland"), ("saplings", "sapling"), ("bunches of roses", "bunch of roses")), ("plants", "address"), ("nature", "drawing")),
    Template("medicine", "Medicine run", "\U0001f48a", ("pharmacy", "clinic"), ("home", "friend"),
             (("strips of tablets", "strip of tablets"), ("bottles of syrup", "bottle of syrup"), ("packets of bandages", "packet of bandages")), ("medicine", "address")),
    Template("dairy", "Fresh food run", "\U0001f95b", ("dairy", "fish"), ("home", "friend"),
             (("packets of milk", "packet of milk"), ("cups of curd", "cup of curd"), ("fish", "fish"), ("trays of eggs", "tray of eggs")), ("germs", "fragile", "time")),
    Template("groceries", "Grocery run", "\U0001f96d", ("grocery",), ("home", "friend"),
             (("sacks of rice", "sack of rice"), ("sacks of potatoes", "sack of potatoes"), ("sacks of lentils", "sack of lentils")), ("wheels", "address")),
    Template("books", "Books and stationery run", "\U0001f4da", ("books", "stationery", "library"), ("home", "school", "friend"),
             (("notebooks", "notebook"), ("storybooks", "storybook"), ("picture books", "picture book"), ("comic books", "comic book")), ("books", "paper"), ("stories", "drawing")),
    Template("sports", "Sports kit run", "\U0001f3cf", ("sports",), ("school", "friend", "home"),
             (("cricket balls", "cricket ball"), ("caps", "cap"), ("water bottles", "water bottle")), ("sport", "time"), ("cricket", "football")),
)
BY_KEY = {t.key: t for t in TEMPLATES}


def topic_for(t: Template, item: str, rng, learner=None) -> str:
    """The question's topic: mostly the main one, sometimes another. A question that only fits some goods (eggs break) is asked only for them.
    With a learner model, a topic the child is still building and one they have not met are a little more likely."""
    pool = [x for x in t.topics if x != "fragile" or "egg" in item]
    if learner is None:
        return pool[0] if rng.random() < 0.6 or len(pool) == 1 else rng.choice(pool[1:])
    from app.jobs import content
    from app.learner import model

    weights = []
    for i, topic in enumerate(pool):
        sub = content.TOPIC_SUBJECT.get(topic, "life")
        w = 0.6 if i == 0 else 0.4 / max(1, len(pool) - 1)
        n = learner.n(sub, f"{sub}.{topic}")
        w *= 1.3 if n == 0 else 1 + 0.5 * (1 - model.sigmoid(learner.theta(sub, f"{sub}.{topic}")))
        weights.append(w)
    return rng.choices(pool, weights=weights)[0]
