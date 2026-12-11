"""
What a parent is told about how their child is learning: plain sentences, never a score, a rank or a label.

It says what is going well, what is still being built, whether the questions are being made harder or gentler than the grade usually gets,
and a few habits (keeps trying, asks for hints, answers very fast), each only once there is enough to go on. It says how many answers it
rests on, and that it changes as the child plays. Nothing in it is shown to other children.
"""
from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.learner import model
from app.learner.store import Learner, load
from app.models.child import Child
from app.models.learner import LearningEvent
from app.services import skills
from app.services.misconception_library import parse_grade

TITLES = {"maths": "Maths", "science": "Science", "life": "Life skills"}
LABELS = {
    "hot": "Heat, and keeping food warm", "cold": "Heat and melting", "plants": "What plants need", "paper": "Paper and water", "germs": "Keeping food fresh",
    "fragile": "Carrying fragile things", "wheels": "Wheels and moving heavy loads", "medicine": "Medicine safety", "hygiene": "Keeping food clean",
    "address": "Finding the right address", "time": "Being on time, safely", "books": "Looking after shared things", "sport": "Being a good team-mate",
}
MIN_TOPIC = 3  # a topic is only talked about after this many questions
MIN_HABIT = 6  # a habit only after this many observations


def label(topic_key: str) -> str:
    sk = skills.BY_KEY.get(topic_key)
    return sk.label if sk else LABELS.get(topic_key.split(".", 1)[-1], topic_key)


def _name(child: Child) -> str:
    return child.name.split()[0] if child.name else "Your child"


def describe(L: Learner, child: Child, answers: int) -> dict:
    name = _name(child)
    base = skills.band_for(parse_grade(child.grade))
    subjects = []
    for subject, title in TITLES.items():
        rows = [(topic, s) for (sub, topic), s in L.states.items() if sub == subject and s.n >= MIN_TOPIC]
        if not rows and not L.shift(subject):
            continue
        rows.sort(key=lambda r: r[1].theta, reverse=True)
        strong = [label(t) for t, s in rows if model.sigmoid(s.theta) >= 0.72][:3]
        building = [label(t) for t, s in reversed(rows) if model.sigmoid(s.theta) <= 0.45][:3]
        shift = L.shift(subject)
        note = (f"{name} is doing so well that the questions are now a step harder than the grade usually gets." if shift > 0
                else f"{name} is getting some building-block questions first, so the harder ones feel easier when they come." if shift < 0 else None)
        subjects.append({"subject": subject, "title": title, "strong": strong, "building": building, "note": note, "working_above_grade": shift > 0, "working_below_grade": shift < 0})
    habits = []
    p = L.profile
    c = (p.counts or {}) if p else {}
    if p:
        if p.persistence is not None and c.get("persistence", 0) >= MIN_HABIT:
            if p.persistence >= 0.7:
                habits.append(f"{name} keeps trying after a mistake.")
            elif p.persistence <= 0.3:
                habits.append(f"{name} often moves on after a mistake. A little encouragement to have another go helps.")
        if p.help_seeking is not None and c.get("help_seeking", 0) >= MIN_HABIT and p.help_seeking >= 0.5:
            habits.append(f"{name} asks for a hint early, which is a good way to learn.")
        if p.guessing is not None and c.get("guessing", 0) >= MIN_HABIT and p.guessing >= 0.35:
            habits.append(f"{name} sometimes answers very quickly, before reading. Slowing down tends to help.")
        aff = {k: v for k, v in (p.affinity or {}).items() if c.get(f"aff:{k}", 0) >= MIN_HABIT}
        if len(aff) >= 2:
            top, low = max(aff, key=aff.get), sum(aff.values()) / len(aff)
            if aff[top] - low >= 0.1:
                habits.append(f"{name} enjoys the {TITLES.get(top, top).lower()} questions most.")
    levels: dict[str, list[float]] = {}
    for s in L.states.values():
        for b, v in (s.bloom or {}).items():
            levels.setdefault(b, []).append(v)
    avg = {b: sum(v) / len(v) for b, v in levels.items() if len(v) >= 2}
    if avg.get("remember", 0) >= 0.8 and "understand" in avg and avg["understand"] < 0.6:
        habits.append(f"{name} remembers facts well. The next step is explaining why things happen.")
    elif "apply" in avg and avg.get("remember", 0) - avg["apply"] >= 0.25:
        habits.append(f"{name} knows the facts and is learning to use them in real situations.")
    return {
        "has_data": answers > 0, "answers": answers, "subjects": subjects, "habits": habits, "base_band": base,
        "note": f"Based on {answers} answer{'s' if answers != 1 else ''} so far. This is how {name} is doing right now, not a label, and it changes as they play. It is never shown to other children.",
    }


async def view(db: AsyncSession, child: Child) -> dict:
    L = await load(db, child.id)
    answers = int((await db.execute(select(func.count()).select_from(LearningEvent).where(LearningEvent.child_id == child.id, LearningEvent.kind == "answer"))).scalar_one())
    return describe(L, child, answers)


async def export(db: AsyncSession, child_id: uuid.UUID) -> dict:
    """Everything the model holds about a child, for the parent's data export."""
    L = await load(db, child_id)
    events = (await db.execute(select(LearningEvent).where(LearningEvent.child_id == child_id).order_by(LearningEvent.ts.desc()).limit(500))).scalars().all()
    p = L.profile
    return {
        "topics": [{"subject": s.subject, "topic": s.topic, "questions_finished": s.n, "ability": round(s.theta, 3), "by_thinking_level": s.bloom, "fluency": s.fluency, "last_seen": s.last_seen_at.isoformat() if s.last_seen_at else None}
                   for s in L.states.values()],
        "habits": None if p is None else {"keeps_trying": p.persistence, "asks_for_hints_early": p.help_seeking, "answers_before_reading": p.guessing, "copes_with_hard": p.stretch,
                                         "engagement_by_subject": p.affinity, "working_band_shift": p.band_shift},
        "recent_events": [{"at": e.ts.isoformat(), "what": e.kind, "subject": e.subject, "topic": e.topic, "thinking_level": e.bloom, "level": e.level, "correct": e.correct,
                           "seconds": None if e.response_ms is None else round(e.response_ms / 1000, 1)} for e in events],
    }
