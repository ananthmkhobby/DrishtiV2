"""
What comes next for this child. One selector for maths, for the science and life-skill questions at a delivery's door, and for which
kind of delivery to offer. It reads the learner model (store.py) and scores candidates; it never invents content.

Every candidate question has a difficulty on the same scale as the child's ability, so "how likely is this child to get it right" is
a number. The score rewards:
  * being close to the target (about 3 in 4, a few more wins for a child who gives up or guesses, a little more stretch for one who keeps going);
  * coming back to something not seen for a while (spaced practice), and meeting something new;
  * not repeating the skill just asked, and not repeating an exact question seen in the last two weeks;
  * following the curriculum order: the first skill not yet comfortable in the child's band.
A softmax over the best few then picks with a little randomness, so two children with the same model do not get the same thing and the
same child does not get a predictable run. The randomness comes from the caller's seeded generator, so a choice can be reproduced.

The band the child works in is not fixed by their grade: a child who is racing ahead draws from the next band up (the "advanced
concepts") and one who needs building blocks from the band below (the alternate, gentler route to the same ideas).
"""
from __future__ import annotations

import math
import random

from app.learner import model
from app.learner.store import Learner, item_key
from app.services import skills

SPREAD = 0.12  # how far from the target chance of being right still scores well
TEMPERATURE = 0.6
TOP = 5


def _softmax_pick(scored: list[tuple[float, object]], rng: random.Random, temperature: float = TEMPERATURE, top: int = TOP):
    best = sorted(scored, key=lambda t: t[0], reverse=True)[:top]
    top_score = best[0][0]
    weights = [math.exp((s - top_score) / temperature) for s, _ in best]
    return rng.choices([c for _, c in best], weights=weights)[0]


def _closeness(theta: float, d: float, target: float) -> float:
    p = model.p_success(theta, d)
    return -(((p - target) / SPREAD) ** 2)


def pick_maths(learner: Learner, base_band: str, available: set[str], rng: random.Random, last, only: frozenset[str] | None = None) -> tuple[str, int]:
    """(skill, level) for the next maths question."""
    eb = learner.band(base_band, "maths")
    ladders = [skills.skills_for("maths", b) for b in dict.fromkeys((eb, base_band))]  # the working band first, then the grade band for review
    keep = lambda s: s.key in available and (only is None or s.key in only)  # noqa: E731
    pool = [s for lad in ladders for s in lad if keep(s)] or [s for s in skills.skills_for("maths", base_band) if s.key in available]
    if not pool:
        raise LookupError("no maths skills to choose from")
    target = learner.target()
    if last is not None and last.status == "learned" and last.skill_key in {s.key for s in pool}:
        failed_in_a_row = 0
        for sub, topic, outcome in learner.recent:
            if sub == "maths" and topic == last.skill_key and outcome == "learned":
                failed_in_a_row += 1
            else:
                break
        if failed_in_a_row < 2:
            return last.skill_key, max(1, last.level - 1)  # the answer had to be shown: the same idea again, one step easier
        # Twice running: stop pressing on this one. A different route to the same ideas, from a gentler place, with more wins to start with.
        pool = [s for s in pool if s.key != last.skill_key] or pool
        target = max(target, 0.85)
    work = [s for s in skills.skills_for("maths", eb) if keep(s)]
    frontier = next((s.key for s in work if learner.n("maths", s.key) < 3 or learner.theta("maths", s.key) < 1.0), None)
    recent = [t for sub, t, _ in learner.recent if sub == "maths"][:3]
    scored: list[tuple[float, tuple[str, int]]] = []
    for s in pool:
        theta, n, days = learner.theta("maths", s.key), learner.n("maths", s.key), learner.days_since("maths", s.key)
        for level in (1, 2, 3):
            score = _closeness(theta, model.difficulty(level, model.MATHS_BLOOM.get(s.key)), target)
            if n >= 3 and days is not None:
                score += min(1.0, days / 7.0) * 0.8  # due to be revisited
            if n == 0:
                score += 0.3  # something new
            for back, penalty in enumerate((1.2, 0.5, 0.2)):
                if back < len(recent) and recent[back] == s.key:
                    score -= penalty
            if s.key == frontier:
                score += 0.6
            scored.append((score, (s.key, level)))
    return _softmax_pick(scored, rng)


def q_level(q) -> int:
    """A multiple-choice question's level: the youngest band it is written for."""
    return min(skills.BANDS.index(b) for b in q.bands if b in skills.BANDS) + 1


def pick_q(learner: Learner, subject_hint: str, pool: list, rng: random.Random, item: str):
    """One question from a pool (all on one topic): the best fit for this child that they have not just seen."""
    from app.jobs import content  # here: content builds on the selector for its personalised path

    if len(pool) == 1:
        return pool[0]
    scored = []
    for q in pool:
        topic = f"{q.subject}.{q.topic}"
        d = model.difficulty(q_level(q), model.TOPIC_BLOOM.get(q.topic))
        score = _closeness(learner.theta(q.subject, topic), d, learner.target())
        if item_key(q.text.replace("{item}", item)) in learner.seen:
            score -= 4.0  # met in the last fortnight: another one, unless the other is a very poor fit
        scored.append((score, q))
    return _softmax_pick(scored, rng, temperature=0.5, top=3)


def template_weights(learner: Learner | None, templates: list, interests: list | None, door_subject: dict[str, str], recent_templates: list[str]) -> list[float]:
    """How likely each kind of delivery is. What the child likes and does well at engaging with counts; so does variety; nothing drops to nothing."""
    liked = set(interests or [])
    aff = (learner.profile.affinity or {}) if learner and learner.profile else {}
    mean = sum(aff.values()) / len(aff) if aff else 0.0
    out = []
    for t in templates:
        w = 3.0 if liked & set(t.interests) else 1.0
        sub = door_subject.get(t.key)
        if sub in aff:
            w *= min(1.6, max(0.6, 1.0 + 1.2 * (aff[sub] - mean)))  # a child who finishes the science ones happily gets a few more of them
        if t.key in recent_templates[:3]:
            w *= 0.5
        out.append(max(0.3, w))
    return out
