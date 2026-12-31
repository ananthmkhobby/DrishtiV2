"""The long-term record: finished homework becomes durable history, moves the topic's ability, and survives as monthly summaries."""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.database import get_db
from app.main import app
from app.models.base import Base
from app.models.child import Child
from app.models.learner import ChildTopicState, LearningEvent
from app.models.learning_summary import LearningSummary
from app.models.practice_attempt import PracticeAttempt
from app.models.practice_question import PracticeQuestion
from app.models.practice_station import PracticeStation
from app.models.session import Session
from app.models.teacher import Teacher
from app.security import create_guardian_token
from app.services import learning_record as lr
from tests.test_family import V1, H, _att, _four_question_world, real_auth  # noqa: F401


async def _topic(db, qs, topic="fractions", subject="Maths"):
    for q in qs:
        row = await db.get(PracticeQuestion, q)
        row.topic, row.subject = topic, subject
    await db.commit()


def _at(st, q, state, when, **kw):
    a = _att(st, q, state, **kw)
    a.created_at = when
    return a


@pytest.mark.asyncio
async def test_finished_questions_become_history_once_and_move_the_topic(client, db: AsyncSession):
    P, kid, st, qs, S = await _four_question_world(client, db)
    await _topic(db, qs)
    now = datetime.now(timezone.utc)
    db.add_all([
        _at(st, qs[0], "solved", now - timedelta(minutes=30)),                                                          # alone
        _at(st, qs[1], "misconception", now - timedelta(minutes=20)), _at(st, qs[1], "solved", now - timedelta(minutes=19)),   # self-fixed
        _at(st, qs[2], "stuck", now - timedelta(minutes=10), hint_level=1), _at(st, qs[2], "solved", now - timedelta(minutes=9)),  # after a hint
        _at(st, qs[3], "revision", now - timedelta(minutes=5)),                                                         # answer handed over
    ])
    await db.commit()
    child = uuid.UUID(kid["id"])
    assert await lr.sync_child(db, child) == 4
    await db.commit()
    assert await lr.sync_child(db, child) == 0                       # idempotent: nothing is written twice
    events = (await db.execute(select(LearningEvent).where(LearningEvent.child_id == child, LearningEvent.source == "homework"))).scalars().all()
    assert sorted((e.context or {})["path"] for e in events) == ["after_hint", "alone", "answer_shown", "self_fixed"]
    assert all(e.subject == "maths" and e.topic == "fractions" and e.final for e in events)
    assert sum(1 for e in events if e.correct) == 3                   # the one whose answer had to be shown is not "correct"
    state = (await db.execute(select(ChildTopicState).where(ChildTopicState.child_id == child))).scalars().one()
    assert state.n == 4 and state.last_outcome == "answer_shown"


@pytest.mark.asyncio
async def test_record_says_how_secure_each_topic_is_and_what_is_due_for_a_look(client, db: AsyncSession):
    P, kid, st, qs, S = await _four_question_world(client, db)
    await _topic(db, qs)
    long_ago = datetime.now(timezone.utc) - timedelta(days=45)
    db.add_all([_at(st, q, "solved", long_ago + timedelta(minutes=i)) for i, q in enumerate(qs)])      # four alone, six weeks ago
    await db.commit()
    from tests.test_family import H
    r = (await client.get(f"{V1}/children/{kid['id']}/learning-record", headers=P)).json()
    t = r["topics"][0]
    assert (t["subject"], t["topic"], t["finished"], t["alone"], t["needed_revision"]) == ("maths", "fractions", 4, 4, 0)
    assert t["band"] in ("secure", "building") and t["days_since"] >= 44 and t["review_due"] is True
    assert r["totals"]["review_due"] == 1 and r["months"][0]["finished"] == 4
    # a month stays summarised even when the detailed events are later pruned
    await db.execute(LearningEvent.__table__.delete().where(LearningEvent.child_id == uuid.UUID(kid["id"])))
    await db.commit()
    rows = (await db.execute(select(LearningSummary).where(LearningSummary.child_id == uuid.UUID(kid["id"])))).scalars().all()
    assert rows and rows[0].finished == 4 and rows[0].alone == 4


@pytest.mark.asyncio
async def test_a_struggling_topic_is_listed_first_and_another_family_cannot_read_it(client, db: AsyncSession):
    P, kid, st, qs, S = await _four_question_world(client, db)
    await _topic(db, qs[:2], "fractions")
    await _topic(db, qs[2:], "decimals")
    now = datetime.now(timezone.utc)
    db.add_all([_at(st, q, "solved", now - timedelta(minutes=i)) for i, q in enumerate(qs[:2])])
    db.add_all([_at(st, q, "revision", now - timedelta(minutes=10 + i)) for i, q in enumerate(qs[2:])])
    await db.commit()
    r = (await client.get(f"{V1}/children/{kid['id']}/learning-record", headers=P)).json()
    assert {t["topic"] for t in r["topics"]} == {"fractions", "decimals"}
    dec = next(t for t in r["topics"] if t["topic"] == "decimals")
    assert dec["needed_revision"] == 2
    from tests.test_family import H, _parent
    from app.security import create_guardian_token
    other = H(create_guardian_token((await _parent(db)).id))
    assert (await client.get(f"{V1}/children/{kid['id']}/learning-record", headers=other)).status_code in (403, 404)


def test_words_for_how_secure_a_topic_is_and_when_to_look_again():
    assert lr.band(2.0, 2) == "new"                                   # too little evidence to say
    assert lr.band(2.0, 6) == "secure" and lr.band(0.0, 6) == "building" and lr.band(-2.0, 6) == "needs practice"
    assert lr.review_after_days(6, 0) < lr.review_after_days(6, 3) < lr.review_after_days(6, 5) < lr.review_after_days(6, 9)
    assert lr.subject_key("Mathematics") == "maths" and lr.subject_key(None) == "other" and len(lr.subject_key("Environmental Science")) <= 10


@pytest.mark.asyncio
async def test_finishing_one_question_records_just_that_one(client, db: AsyncSession):
    P, kid, st, qs, S = await _four_question_world(client, db)
    await _topic(db, qs)
    now = datetime.now(timezone.utc)
    db.add_all([_at(st, qs[0], "solved", now), _at(st, qs[1], "solved", now)])
    await db.commit()
    child = uuid.UUID(kid["id"])
    assert await lr.sync_question(db, child, st.id, qs[0]) == 1      # only the question just finished
    assert await lr.sync_question(db, child, st.id, qs[0]) == 0
    assert await lr.sync_question(db, child, st.id, qs[2]) == 0      # one that is not finished adds nothing
    assert await lr.sync_child(db, child) == 1                       # the other is picked up later


async def _file_db(tmp_path):
    url = f"sqlite+aiosqlite:///{tmp_path / 'race.db'}"
    engine = create_async_engine(url, connect_args={"timeout": 30})

    @event.listens_for(engine.sync_engine, "connect")
    def _busy_timeout(conn, _):
        cur = conn.cursor()
        cur.execute("PRAGMA busy_timeout=30000")
        cur.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest.mark.asyncio
async def test_concurrent_learning_record_requests_write_each_event_once(tmp_path):
    engine, SessionLocal = await _file_db(tmp_path)
    try:
        now = datetime(2026, 3, 15, 12, 0, tzinfo=timezone.utc)
        parent = Teacher(id=uuid.uuid4(), name="Mum", email="race@example.com", is_active=True)
        child = Child(id=uuid.uuid4(), parent_id=parent.id, name="Asha")
        sess = Session(
            id=uuid.uuid4(), teacher_id=parent.id, subject="Maths", title="HW", status="active",
        )
        st = PracticeStation(id=uuid.uuid4(), session_id=sess.id, child_id=child.id, label="Asha")
        qids = [uuid.uuid4() for _ in range(10)]
        async with SessionLocal() as seed:
            seed.add_all([parent, child, sess, st])
            for i, qid in enumerate(qids):
                seed.add(PracticeQuestion(
                    id=qid, session_id=sess.id, subject="Maths", topic="fractions",
                    text=f"Q{i}", status="approved",
                ))
                seed.add(PracticeAttempt(
                    id=uuid.uuid4(), session_id=sess.id, station_id=st.id, question_id=qid,
                    attempt_no=1, input_type="text", status="complete", student_state="solved",
                    created_at=now - timedelta(minutes=20 - i),
                ))
            await seed.commit()

        async def override_get_db():
            async with SessionLocal() as session:
                yield session

        prev = app.dependency_overrides.get(get_db)
        app.dependency_overrides[get_db] = override_get_db
        try:
            headers = H(create_guardian_token(parent.id))
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
                r1, r2 = await asyncio.gather(
                    c.get(f"{V1}/children/{child.id}/learning-record", headers=headers),
                    c.get(f"{V1}/children/{child.id}/learning-record", headers=headers),
                )
        finally:
            if prev is None:
                app.dependency_overrides.pop(get_db, None)
            else:
                app.dependency_overrides[get_db] = prev

        assert r1.status_code == 200 and r2.status_code == 200
        assert r1.json()["totals"]["finished"] == 10 and r2.json()["totals"]["finished"] == 10
        async with SessionLocal() as check:
            events = (await check.execute(
                select(LearningEvent).where(
                    LearningEvent.child_id == child.id, LearningEvent.source == lr.SOURCE,
                )
            )).scalars().all()
            assert len(events) == 10
            state = (await check.execute(
                select(ChildTopicState).where(ChildTopicState.child_id == child.id)
            )).scalars().one()
            assert state.n == 10 and state.streak == 10
            summary = (await check.execute(
                select(LearningSummary).where(LearningSummary.child_id == child.id)
            )).scalars().one()
            assert summary.finished == 10
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_sync_refreshes_stale_topic_state_and_respects_legacy_random_ids(tmp_path):
    engine, SessionLocal = await _file_db(tmp_path)
    try:
        now = datetime.now(timezone.utc)
        parent = Teacher(id=uuid.uuid4(), name="Mum", email="stale@example.com", is_active=True)
        child = Child(id=uuid.uuid4(), parent_id=parent.id, name="Asha")
        sess = Session(
            id=uuid.uuid4(), teacher_id=parent.id, subject="Maths", title="HW", status="active",
        )
        st = PracticeStation(id=uuid.uuid4(), session_id=sess.id, child_id=child.id, label="Asha")
        q_legacy, q_other, q_stale = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        async with SessionLocal() as seed:
            seed.add_all([parent, child, sess, st])
            for i, qid in enumerate((q_legacy, q_other, q_stale)):
                seed.add(PracticeQuestion(
                    id=qid, session_id=sess.id, subject="Maths", topic="fractions",
                    text=f"Q{i}", status="approved",
                ))
                seed.add(PracticeAttempt(
                    id=uuid.uuid4(), session_id=sess.id, station_id=st.id, question_id=qid,
                    attempt_no=1, input_type="text", status="complete", student_state="solved",
                    created_at=now - timedelta(minutes=10 - i),
                ))
            # Older event recorded with a random primary key before deterministic ids existed.
            seed.add(LearningEvent(
                id=uuid.uuid4(), child_id=child.id, ts=now - timedelta(minutes=10),
                source=lr.SOURCE, kind="homework", subject="maths", topic="fractions",
                bloom="apply", level=2, item_key=lr.item_key(q_legacy),
                correct=True, tries_before=0, hints_before=0, final=True, guess=False,
                context={"path": "alone", "homework": str(sess.id)},
            ))
            seed.add(ChildTopicState(
                id=uuid.uuid4(), child_id=child.id, subject="maths", topic="fractions",
                theta=0.0, n=1, bloom={}, streak=1,
            ))
            await seed.commit()

        async with SessionLocal() as s_a, SessionLocal() as s_b:
            # Session A caches ChildTopicState(n=1) before session B commits q_other.
            cached = (await s_a.execute(
                select(ChildTopicState).where(ChildTopicState.child_id == child.id)
            )).scalars().one()
            assert cached.n == 1

            assert await lr.sync_question(s_b, child.id, st.id, q_other) == 1
            await s_b.commit()

            assert await lr.sync_question(s_a, child.id, st.id, q_legacy) == 0
            assert await lr.sync_question(s_a, child.id, st.id, q_stale) == 1
            await s_a.commit()

        async with SessionLocal() as check:
            events = (await check.execute(
                select(LearningEvent).where(
                    LearningEvent.child_id == child.id, LearningEvent.source == lr.SOURCE,
                )
            )).scalars().all()
            assert len(events) == 3
            state = (await check.execute(
                select(ChildTopicState).where(ChildTopicState.child_id == child.id)
            )).scalars().one()
            assert state.n == 3 and state.streak == 3
    finally:
        await engine.dispose()
