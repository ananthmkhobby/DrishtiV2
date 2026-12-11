"""
Reading and writing the learner model. Everything a child does with a question becomes an event; finished questions move the ability of
the topic; behaviours move the child's signals. All of it is added to the caller's database session, and the caller commits once, so a
question is never half recorded.
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.learner import model
from app.models.child import Child
from app.models.learner import ChildLearnerProfile, ChildTopicState, LearningEvent
from app.models.market import MarketOrder
from app.services import adventure_service as adv

SEEN_DAYS = 14  # a question is not served again within this many days if there is another to serve
MAX_THINKING_MS = 30 * 60_000  # longer than this and the child went off to do something else: not a thinking time
EVENT_WINDOW = 80  # recent events read to know what was seen and what came last


def item_key(text: str) -> str:
    """Which exact question this is (so it is not repeated too soon)."""
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def subject_of(skill_key: str) -> tuple[str, str]:
    return skill_key.split(".", 1)[0], skill_key


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@dataclass
class Learner:
    """One child's learner model as the selector needs it, read in three queries."""

    child_id: uuid.UUID
    states: dict[tuple[str, str], ChildTopicState] = field(default_factory=dict)
    profile: ChildLearnerProfile | None = None
    seen: dict[str, datetime] = field(default_factory=dict)  # item_key -> when it was last met
    recent: list[tuple[str, str, str]] = field(default_factory=list)  # newest first: (subject, topic, outcome) of finished questions

    def state(self, subject: str, topic: str) -> ChildTopicState | None:
        return self.states.get((subject, topic))

    def aggregate(self, subject: str) -> tuple[float, int]:
        """(average ability, questions finished) across the topics of a subject, weighted by how much evidence each has."""
        rows = [s for (sub, _), s in self.states.items() if sub == subject and s.n > 0]
        n = sum(s.n for s in rows)
        return (sum(s.theta * s.n for s in rows) / n if n else 0.0), n

    def theta(self, subject: str, topic: str) -> float:
        s = self.state(subject, topic)
        if s is not None and s.n > 0:
            return s.theta
        return model.prior_theta(*self.aggregate(subject))

    def n(self, subject: str, topic: str) -> int:
        s = self.state(subject, topic)
        return s.n if s else 0

    def shift(self, subject: str) -> int:
        return int((self.profile.band_shift or {}).get(subject, 0)) if self.profile else 0

    def band(self, base: str, subject: str) -> str:
        """The band to work in: the child's grade band, a step above it for a child who is racing ahead, a step below for one who needs building blocks."""
        return model.shifted_band(base, self.shift(subject))

    def target(self) -> float:
        p = self.profile
        return model.target_p(p.persistence if p else None, p.stretch if p else None, p.guessing if p else None)

    def days_since(self, subject: str, topic: str) -> float | None:
        s = self.state(subject, topic)
        return None if s is None or s.last_seen_at is None else (_now() - _aware(s.last_seen_at)).total_seconds() / 86400


async def load(db: AsyncSession, child_id: uuid.UUID) -> Learner:
    L = Learner(child_id=child_id)
    for s in (await db.execute(select(ChildTopicState).where(ChildTopicState.child_id == child_id))).scalars():
        L.states[(s.subject, s.topic)] = s
    L.profile = await db.get(ChildLearnerProfile, child_id)
    cutoff = _now() - timedelta(days=SEEN_DAYS)
    rows = (await db.execute(select(LearningEvent.item_key, LearningEvent.subject, LearningEvent.topic, LearningEvent.final, LearningEvent.correct, LearningEvent.ts)
                             .where(LearningEvent.child_id == child_id).order_by(LearningEvent.ts.desc()).limit(EVENT_WINDOW))).all()
    for key, subject, topic, final, correct, ts in rows:
        if key and _aware(ts) >= cutoff and key not in L.seen:
            L.seen[key] = _aware(ts)
        if final:
            L.recent.append((subject, topic, "served" if correct else "learned"))
    return L


# ─── rows that must exist, made safely when two answers arrive together ─────

async def _ensure(db: AsyncSession, table, values: dict, keys: list[str]) -> None:
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    await db.execute(insert(table).values(**values).on_conflict_do_nothing(index_elements=keys))


async def _profile(db: AsyncSession, child_id: uuid.UUID) -> ChildLearnerProfile:
    await _ensure(db, ChildLearnerProfile.__table__, {"child_id": child_id, "affinity": {}, "counts": {}, "band_shift": {}}, ["child_id"])
    return (await db.execute(select(ChildLearnerProfile).where(ChildLearnerProfile.child_id == child_id))).scalar_one()


async def _state(db: AsyncSession, child_id: uuid.UUID, subject: str, topic: str) -> ChildTopicState:
    existing = (await db.execute(select(ChildTopicState).where(ChildTopicState.child_id == child_id, ChildTopicState.subject == subject, ChildTopicState.topic == topic))).scalars().first()
    if existing is not None:
        return existing
    rows = (await db.execute(select(ChildTopicState.theta, ChildTopicState.n).where(ChildTopicState.child_id == child_id, ChildTopicState.subject == subject, ChildTopicState.n > 0))).all()
    n = sum(r.n for r in rows)
    prior = model.prior_theta(sum(r.theta * r.n for r in rows) / n if n else 0.0, n)
    await _ensure(db, ChildTopicState.__table__, {"id": uuid.uuid4(), "child_id": child_id, "subject": subject, "topic": topic, "theta": prior, "n": 0, "bloom": {}, "streak": 0}, ["child_id", "subject", "topic"])
    return (await db.execute(select(ChildTopicState).where(ChildTopicState.child_id == child_id, ChildTopicState.subject == subject, ChildTopicState.topic == topic))).scalar_one()


def _bump(p: ChildLearnerProfile, signal: str, x: float) -> None:
    counts = dict(p.counts or {})
    n = int(counts.get(signal, 0))
    setattr(p, signal, round(model.ewma(getattr(p, signal), x, n), 4))
    counts[signal] = n + 1
    p.counts = counts  # reassigned, not changed in place: JSON columns do not notice in-place changes


def _engage(p: ChildLearnerProfile, subject: str, x: float) -> None:
    aff, counts = dict(p.affinity or {}), dict(p.counts or {})
    n = int(counts.get(f"aff:{subject}", 0))
    aff[subject] = round(model.ewma(aff.get(subject), x, n), 4)
    counts[f"aff:{subject}"] = n + 1
    p.affinity, p.counts = aff, counts


# ─── what a child does ──────────────────────────────────────────────────────

def _ms(o: MarketOrder, now: datetime) -> int | None:
    base = o.last_event_at or o.shown_at
    if base is None:
        return None  # never guess a thinking time
    ms = int((now - _aware(base)).total_seconds() * 1000)
    return ms if 0 <= ms <= MAX_THINKING_MS else None


async def record_attempt(db: AsyncSession, child: Child, o: MarketOrder, *, correct: bool, picked: str, source: str, final: bool, now: datetime | None = None) -> LearningEvent:
    """An answer. Call it BEFORE the order's own counters change: it records what they were."""
    now = now or _now()
    subject, topic = subject_of(o.skill_key)
    ms = _ms(o, now)
    words = len(o.text.split()) + (sum(len(x.split()) for x in o.options) if o.options else 0)
    guess = model.is_fast_guess(correct, ms, words, bool(o.options))
    ev = LearningEvent(child_id=child.id, ts=now, source=source, kind="answer", order_id=o.id, subject=subject, topic=topic, bloom=o.bloom, level=o.level, item_key=o.item_key,
                       correct=correct, picked=str(picked)[:40], response_ms=ms, tries_before=o.tries, hints_before=o.hints_used, final=final, guess=guess,
                       context={"hour": (now + timedelta(minutes=adv.LOCAL_OFFSET_MINUTES)).hour})
    db.add(ev)
    p = await _profile(db, child.id)
    if not correct:
        _bump(p, "guessing", 1.0 if guess else 0.0)
    if o.tries >= 1:  # they tried again after a mistake
        _bump(p, "persistence", 1.0)
    if o.tries == 0 and o.hints_used == 0:  # the first go: did they ask for help first, and how do they do when it is hard for them?
        _bump(p, "help_seeking", 0.0)
        theta = (await _state(db, child.id, subject, topic)).theta
        if model.p_success(theta, model.difficulty(o.level, o.bloom)) < 0.6:
            _bump(p, "stretch", 1.0 if correct else 0.0)
    p.updated_at = now
    o.last_event_at = now
    return ev


async def record_hint(db: AsyncSession, child: Child, o: MarketOrder, *, source: str, final: bool, now: datetime | None = None) -> None:
    now = now or _now()
    subject, topic = subject_of(o.skill_key)
    db.add(LearningEvent(child_id=child.id, ts=now, source=source, kind="hint", order_id=o.id, subject=subject, topic=topic, bloom=o.bloom, level=o.level, item_key=o.item_key,
                         response_ms=_ms(o, now), tries_before=o.tries, hints_before=o.hints_used, final=final))
    p = await _profile(db, child.id)
    if o.tries == 0 and o.hints_used == 0:
        _bump(p, "help_seeking", 1.0)  # asked before trying
    elif o.tries >= 1:
        _bump(p, "persistence", 1.0)  # a mistake, then still working at it
    p.updated_at = now
    o.last_event_at = now


async def record_skip(db: AsyncSession, child: Child, o: MarketOrder, *, source: str, now: datetime | None = None) -> None:
    now = now or _now()
    subject, topic = subject_of(o.skill_key)
    db.add(LearningEvent(child_id=child.id, ts=now, source=source, kind="skip", order_id=o.id, subject=subject, topic=topic, bloom=o.bloom, level=o.level, item_key=o.item_key,
                         response_ms=_ms(o, now), tries_before=o.tries, hints_before=o.hints_used, final=True))
    p = await _profile(db, child.id)
    if o.tries >= 1:
        _bump(p, "persistence", 0.0)  # a mistake, then moved on
    _engage(p, subject, 0.25)
    p.updated_at = now


async def record_outcome(db: AsyncSession, child: Child, o: MarketOrder, *, score: float, status: str, now: datetime | None = None) -> None:
    """A question is finished (right, or the way through was shown): the ability of the topic moves, and so may the band the child works in."""
    now = now or _now()
    subject, topic = subject_of(o.skill_key)
    st = await _state(db, child.id, subject, topic)
    d = model.difficulty(o.level, o.bloom)
    st.theta, _ = model.update_theta(st.theta, st.n, d, score)
    st.n += 1
    b = o.bloom or "apply"
    levels = dict(st.bloom or {})
    levels[b] = round(levels[b] + (score - levels[b]) * 0.3, 4) if b in levels else round(score, 4)
    st.bloom = levels
    first_try = status == "served" and o.tries == 0 and o.hints_used == 0
    st.streak = st.streak + 1 if first_try else 0
    if first_try and o.last_event_at and o.shown_at:
        ms = _ms_between(o)
        if ms is not None:
            words = len(o.text.split()) + (sum(len(x.split()) for x in o.options) if o.options else 0)
            st.fluency = round(model.ewma(st.fluency, ms / model.expected_ms(words, bool(o.options)), st.n, floor=0.2), 3)
    st.last_seen_at, st.last_outcome = now, status
    p = await _profile(db, child.id)
    _engage(p, subject, 1.0 if status == "served" else 0.6)
    await db.flush()
    rows = (await db.execute(select(ChildTopicState.theta, ChildTopicState.n).where(ChildTopicState.child_id == child.id, ChildTopicState.subject == subject, ChildTopicState.n > 0))).all()
    n = sum(r.n for r in rows)
    mean = sum(r.theta * r.n for r in rows) / n if n else 0.0
    shifts = dict(p.band_shift or {})
    new = model.next_shift(int(shifts.get(subject, 0)), mean, n)
    if new != shifts.get(subject, 0):
        shifts[subject] = new
        p.band_shift = shifts
    p.updated_at = now


def _ms_between(o: MarketOrder) -> int | None:
    if o.shown_at is None or o.last_event_at is None:
        return None
    ms = int((_aware(o.last_event_at) - _aware(o.shown_at)).total_seconds() * 1000)
    return ms if 0 < ms <= MAX_THINKING_MS else None


async def erase(db: AsyncSession, child_id: uuid.UUID) -> dict:
    """Forget what the model learned about a child."""
    from sqlalchemy import delete

    counts = {
        "events": int((await db.execute(select(func.count()).select_from(LearningEvent).where(LearningEvent.child_id == child_id))).scalar_one()),
        "topics": int((await db.execute(select(func.count()).select_from(ChildTopicState).where(ChildTopicState.child_id == child_id))).scalar_one()),
    }
    await db.execute(delete(LearningEvent).where(LearningEvent.child_id == child_id))
    await db.execute(delete(ChildTopicState).where(ChildTopicState.child_id == child_id))
    await db.execute(delete(ChildLearnerProfile).where(ChildLearnerProfile.child_id == child_id))
    return counts
