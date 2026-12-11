"""
The learner model's arithmetic. Pure functions: no database, no randomness, so every rule can be tested and explained to a parent.

Ability and difficulty share one scale (a logit scale, roughly -3 to 3). A question has a difficulty from its level (1 to 3) and the level
of thinking it asks for (Bloom's: remember, understand, apply, analyze, evaluate). A child has an ability per topic. The chance that
they get a question right first time is `sigmoid(ability - difficulty)`: the question is "just right" when that is around 75%, a stretch
when it is lower and a confidence-builder when it is higher.

Each finished question nudges the ability by how surprising the result was (the Elo / one-parameter Rasch update): a hard question
answered well moves it up a lot, an easy one answered well a little. How big the nudge is shrinks as evidence builds up.

Bloom's taxonomy here is a way to TAG QUESTIONS and to track how a child does at each kind of thinking. It is not a measure of the child.
"""
from __future__ import annotations

import math

BLOOM = ("remember", "understand", "apply", "analyze", "evaluate", "create")
BANDS = ("young", "middle", "upper")  # up to grade 2, grades 3-5, grade 6 and above
THETA_MIN, THETA_MAX = -4.0, 4.0
TARGET_P = 0.75

# what each maths skill mostly asks of a child (skills.py has the ladders)
MATHS_BLOOM = {
    "maths.young.count": "remember", "maths.young.addsub": "apply", "maths.young.share": "apply", "maths.young.measure": "apply",
    "maths.middle.place": "remember", "maths.middle.times": "remember", "maths.middle.fractions": "understand", "maths.middle.words": "apply",
    "maths.upper.ratio": "apply", "maths.upper.percent": "apply", "maths.upper.algebra": "analyze",
}
# and what the science / life-skill topics ask (content.py)
TOPIC_BLOOM = {
    "hot": "understand", "cold": "understand", "plants": "remember", "paper": "understand", "germs": "understand", "fragile": "apply",
    "wheels": "understand", "medicine": "apply", "hygiene": "apply", "address": "apply", "time": "evaluate", "books": "apply", "sport": "apply",
}


def bloom_index(b: str | None) -> int:
    return BLOOM.index(b) if b in BLOOM else 2


def difficulty(level: int, bloom: str | None) -> float:
    """Level 2 applying something is 0; each level is 0.9 harder, each step up in thinking 0.25 harder."""
    return (level - 2) * 0.9 + (bloom_index(bloom) - 2) * 0.25


def sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def p_success(theta: float, d: float) -> float:
    """The chance of getting it right first time."""
    return sigmoid(theta - d)


def k_factor(n: int) -> float:
    """How far one result can move the ability: a lot at first, less as evidence builds up, never zero (children grow)."""
    return max(0.2, 1.1 / (1 + 0.15 * n))


def update_theta(theta: float, n: int, d: float, score: float) -> tuple[float, float]:
    """(new ability, the chance we had expected). `score` is 1 for right first time down to about 0.2 for 'the answer had to be shown'."""
    p = p_success(theta, d)
    return min(THETA_MAX, max(THETA_MIN, theta + k_factor(n) * (score - p))), p


def ewma(old: float | None, x: float, n: int, floor: float = 0.08) -> float:
    """A running average that starts as a plain mean and settles into favouring recent behaviour."""
    if old is None:
        return x
    return old + (x - old) * max(floor, 1.0 / (n + 1))


def target_p(persistence: float | None, stretch: float | None, guessing: float | None) -> float:
    """How likely to be right a child should usually be. A child who moves on after mistakes or guesses gets a few more wins to build
    confidence; one who keeps trying and copes well with hard questions is stretched a little more."""
    per = 0.6 if persistence is None else persistence
    st = 0.6 if stretch is None else stretch
    g = guessing or 0.0
    if g >= 0.35 or per <= 0.3:
        return 0.82
    if per >= 0.7 and st >= 0.65 and g < 0.15:
        return 0.68
    return TARGET_P


def expected_ms(words: int, choice: bool) -> float:
    """Roughly how long a child needs just to read a question and its choices, and to answer."""
    return (900 + 250 * words) if choice else (700 + 200 * words)


def is_fast_guess(correct: bool, response_ms: int | None, words: int, choice: bool) -> bool:
    """A wrong answer that came faster than the question could have been read: that is a guess, not a misunderstanding."""
    return (not correct) and response_ms is not None and response_ms < 0.35 * expected_ms(words, choice)


def next_shift(current: int, mean_theta: float, n: int) -> int:
    """Work a band above (or below) the grade? Hysteresis, so a child is not bounced between bands by a few answers."""
    if current == 0:
        if n >= 10 and mean_theta >= 1.0:
            return 1
        if n >= 8 and mean_theta <= -0.9:
            return -1
    elif current > 0 and mean_theta < 0.3:
        return 0
    elif current < 0 and mean_theta > -0.3:
        return 0
    return current


def shifted_band(base: str, shift: int) -> str:
    i = BANDS.index(base) if base in BANDS else 1
    return BANDS[min(len(BANDS) - 1, max(0, i + shift))]


def prior_theta(aggregate: float, n: int) -> float:
    """A topic the child has not met yet starts from half of what they show in the subject, so a strong child is not asked to start again at the bottom."""
    return 0.0 if n < 5 else max(-1.0, min(1.0, 0.5 * aggregate))
