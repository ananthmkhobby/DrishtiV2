"""
What a child has done and where they stand, kept for years.

Homework used to leave no trace in the learner model (only the street did). Here each finished homework question becomes one durable
learning event (append-only, idempotent), moves the child's ability for that topic, and is rolled into monthly summaries that outlive the
detailed history. From those we answer "what has this child covered so far, how secure is each topic, and what is due for a second look".
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.learner import model
from app.models.child import Child
from app.models.learner import ChildTopicState, LearningEvent
from app.models.learning_summary import LearningSummary
from app.models.practice_question import PracticeQuestion
from app.models.session import Session

SOURCE = "homework"
# How much a finished question counts as a success for the ability estimate.
SCORE = {"alone": 1.0, "self_fixed": 0.8, "after_hint": 0.6, "answer_shown": 0.0}
LEVEL = {"easy": 1, "medium": 2, "hard": 3}
_SUBJECTS = {"mathematics": "maths", "math": "maths", "maths": "maths", "science": "science", "english": "english", "hindi": "hindi",
             "kannada": "kannada", "social": "social", "evs": "evs", "sst": "social", "physics": "physics", "chemistry": "chemistry", "biology": "biology"}


def subject_key(raw: str | None) -> str:
    s = (raw or "").strip().lower()
    return _SUBJECTS.get(s) or (s.replace(" ", "")[:10] or "other")


def topic_key(q: PracticeQuestion, sess: Session | None) -> str:
    raw = q.topic or q.skill_tag or (sess.title if sess else None) or "general"
    return " ".join(raw.replace("_", " ").split()).lower()[:60] or "general"


def item_key(question_id: uuid.UUID) -> str:
    return question_id.hex[:20]


def _event_id(child_id: uuid.UUID, key: str) -> uuid.UUID:
    return uuid.uuid5(child_id, f"{SOURCE}:{key}")


async def _insert_once(db: AsyncSession, table, values: dict, keys: list[str]) -> bool:
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    stmt = insert(table).values(**values).on_conflict_do_nothing(index_elements=keys)
    res = await db.execute(stmt)
    return res.rowcount == 1


def _utc(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


async def sync_child(db: AsyncSession, child_id: uuid.UUID) -> int:
    """
    Record every finished homework question that is not yet in the learning history. Safe to call as often as you like: each question is
    written once. The caller commits. Returns how many were added.
    """
    from app.routers.family import _child_attempts

    return await _write_finished(db, child_id, await _child_attempts(db, child_id))


async def sync_question(db: AsyncSession, child_id: uuid.UUID, station_id: uuid.UUID, question_id: uuid.UUID) -> int:
    """The cheap version for the moment a question is finished: look at that one question's tries only."""
    from app.models.practice_attempt import PracticeAttempt

    attempts = list((await db.execute(select(PracticeAttempt).where(
        PracticeAttempt.station_id == station_id, PracticeAttempt.question_id == question_id, PracticeAttempt.student_state.is_not(None))
        .order_by(PracticeAttempt.created_at))).scalars())
    return await _write_finished(db, child_id, attempts)


async def _write_finished(db: AsyncSession, child_id: uuid.UUID, attempts: list) -> int:
    # Postgres serialises writers per child; SQLite ignores it.
    await db.execute(select(Child.id).where(Child.id == child_id).with_for_update(key_share=True))
    from app.routers.family import _finished       # the one definition of "how a question was finished"

    finished = _finished(attempts)
    if not finished:
        return 0
    qids = {key[1] for _, _, _, key in finished}
    have = set((await db.execute(select(LearningEvent.item_key).where(
        LearningEvent.child_id == child_id, LearningEvent.source == SOURCE, LearningEvent.item_key.in_([item_key(q) for q in qids])))).scalars())
    questions = {q.id: q for q in (await db.execute(select(PracticeQuestion).where(PracticeQuestion.id.in_(qids)))).scalars()}
    sessions = {s.id: s for s in (await db.execute(select(Session).where(Session.id.in_({q.session_id for q in questions.values()})))).scalars()} if questions else {}
    added = 0
    for when, path, helps, (_station, qid) in sorted(finished, key=lambda f: (f[0], str(f[3][1]))):
        key = item_key(qid)
        q = questions.get(qid)
        if q is None or key in have:
            continue
        sess = sessions.get(q.session_id)
        subject, topic = subject_key(q.subject or (sess.subject if sess else None)), topic_key(q, sess)
        level = LEVEL.get((q.difficulty or "medium").lower(), 2)
        claimed = await _insert_once(
            db,
            LearningEvent.__table__,
            {
                "id": _event_id(child_id, key), "child_id": child_id, "ts": when,
                "source": SOURCE, "kind": "homework", "subject": subject, "topic": topic,
                "bloom": "apply", "level": level, "item_key": key,
                "correct": path != "answer_shown", "tries_before": 0, "hints_before": helps,
                "final": True, "guess": False,
                "context": {"path": path, "homework": str(q.session_id)},
            },
            ["id"],
        )
        have.add(key)
        if not claimed:
            continue
        # Read topic state after the claim holds the write lock; refresh any stale copy.
        st = await _state(db, child_id, subject, topic)
        d = model.difficulty(level, "apply")
        st.theta, _ = model.update_theta(st.theta, st.n, d, SCORE[path])
        st.n += 1
        st.streak = st.streak + 1 if path == "alone" else 0
        if st.last_seen_at is None or _utc(st.last_seen_at) < when:
            st.last_seen_at, st.last_outcome = when, path
        await db.flush()
        added += 1
    return added


async def _state(
    db: AsyncSession, child_id: uuid.UUID, subject: str, topic: str
) -> ChildTopicState:
    await _insert_once(
        db,
        ChildTopicState.__table__,
        {
            "id": uuid.uuid4(), "child_id": child_id, "subject": subject, "topic": topic,
            "theta": 0.0, "n": 0, "bloom": {}, "streak": 0,
        },
        ["child_id", "subject", "topic"],
    )
    return (await db.execute(
        select(ChildTopicState)
        .where(
            ChildTopicState.child_id == child_id,
            ChildTopicState.subject == subject,
            ChildTopicState.topic == topic,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )).scalar_one()


def band(theta: float, n: int) -> str:
    """Plain words for how secure a topic is. Fewer than three finished questions is too little to say."""
    if n < 3:
        return "new"
    p = model.p_success(theta, model.difficulty(2, "apply"))
    return "secure" if p >= 0.75 else "building" if p >= 0.5 else "needs practice"


def review_after_days(n: int, streak: int) -> int:
    """Spaced review: a topic the child keeps getting right alone is looked at again after longer and longer."""
    return 7 if streak < 2 else 14 if streak < 4 else 30 if streak < 7 else 60


async def rollup_month(db: AsyncSession, child_id: uuid.UUID, month: date) -> int:
    """Rebuild one month's summary rows from the detailed history (idempotent). The caller commits. Returns the rows written."""
    start = datetime(month.year, month.month, 1, tzinfo=timezone.utc)
    end = datetime(month.year + (month.month == 12), month.month % 12 + 1, 1, tzinfo=timezone.utc)
    events = (await db.execute(select(LearningEvent).where(LearningEvent.child_id == child_id, LearningEvent.source == SOURCE,
                                                           LearningEvent.ts >= start, LearningEvent.ts < end))).scalars().all()
    groups: dict[tuple[str, str], dict] = defaultdict(lambda: {"finished": 0, "alone": 0, "self_fixed": 0, "after_hint": 0, "answer_shown": 0, "help_rounds": 0})
    for e in events:
        g = groups[(e.subject, e.topic)]
        g["finished"] += 1
        g[(e.context or {}).get("path", "alone") if (e.context or {}).get("path") in SCORE else "alone"] += 1
        g["help_rounds"] += e.hints_before or 0
    for (subject, topic), g in sorted(groups.items()):
        theta = (await _state(db, child_id, subject, topic)).theta
        vals = {**g, "theta_end": round(theta, 3)}
        if not await _insert_once(
            db,
            LearningSummary.__table__,
            {
                "id": uuid.uuid4(), "child_id": child_id, "month": month,
                "subject": subject, "topic": topic, **vals,
            },
            ["child_id", "month", "subject", "topic"],
        ):
            row = (await db.execute(
                select(LearningSummary)
                .where(LearningSummary.child_id == child_id, LearningSummary.month == month,
                       LearningSummary.subject == subject, LearningSummary.topic == topic)
                .with_for_update()
                .execution_options(populate_existing=True)
            )).scalar_one()
            for k, v in vals.items():
                setattr(row, k, v)
    # Never delete a summary whose detailed events were already pruned: only rows we just rebuilt are touched.
    await db.flush()
    return len(groups)


async def record(db: AsyncSession, child_id: uuid.UUID, now: datetime | None = None) -> dict:
    """Everything a parent (or the planner) needs to know about this child's learning so far."""
    now = now or datetime.now(timezone.utc)
    await sync_child(db, child_id)
    # complete months already behind us are summarised and kept; the current one is always rebuilt from the events
    first = (await db.execute(select(LearningEvent.ts).where(LearningEvent.child_id == child_id, LearningEvent.source == SOURCE)
                              .order_by(LearningEvent.ts).limit(1))).scalars().first()
    if first is not None:
        m = date(_utc(first).year, _utc(first).month, 1)
        this = date(now.year, now.month, 1)
        while m <= this:
            await rollup_month(db, child_id, m)
            m = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
    states = (await db.execute(
        select(ChildTopicState).where(ChildTopicState.child_id == child_id, ChildTopicState.n > 0)
        .execution_options(populate_existing=True)
    )).scalars().all()
    sums = (await db.execute(
        select(LearningSummary).where(LearningSummary.child_id == child_id).order_by(LearningSummary.month)
        .execution_options(populate_existing=True)
    )).scalars().all()
    by_topic: dict[tuple[str, str], list[LearningSummary]] = defaultdict(list)
    for r in sums:
        by_topic[(r.subject, r.topic)].append(r)
    topics = []
    for s in states:
        rows = by_topic.get((s.subject, s.topic), [])
        total = sum(r.finished for r in rows)
        seen = _utc(s.last_seen_at) if s.last_seen_at else None
        days = (now - seen).days if seen else None
        due = band(s.theta, s.n) in ("secure", "building") and days is not None and days >= review_after_days(s.n, s.streak)
        topics.append({
            "subject": s.subject, "topic": s.topic, "band": band(s.theta, s.n), "finished": total or s.n,
            "alone": sum(r.alone for r in rows), "after_help": sum(r.self_fixed + r.after_hint for r in rows),
            "needed_revision": sum(r.answer_shown for r in rows), "streak": s.streak,
            "first_month": rows[0].month.isoformat() if rows else None, "last_seen": seen.date().isoformat() if seen else None,
            "days_since": days, "review_due": due,
        })
    order = {"needs practice": 0, "building": 1, "new": 2, "secure": 3}
    topics.sort(key=lambda t: (order[t["band"]], t["subject"], t["topic"]))
    timeline = defaultdict(lambda: {"finished": 0, "alone": 0, "answer_shown": 0})
    for r in sums:
        t = timeline[r.month.isoformat()]
        t["finished"] += r.finished
        t["alone"] += r.alone
        t["answer_shown"] += r.answer_shown
    return {"topics": topics, "months": [{"month": m, **v} for m, v in sorted(timeline.items())],
            "totals": {"topics": len(topics), "finished": sum(t["finished"] for t in topics), "secure": sum(t["band"] == "secure" for t in topics),
                       "needs_practice": sum(t["band"] == "needs practice" for t in topics), "review_due": sum(t["review_due"] for t in topics)}}
