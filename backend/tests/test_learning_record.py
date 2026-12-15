"""The long-term record: finished homework becomes durable history, moves the topic's ability, and survives as monthly summaries."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.learner import ChildTopicState, LearningEvent
from app.models.learning_summary import LearningSummary
from app.models.practice_attempt import PracticeAttempt
from app.models.practice_question import PracticeQuestion
from app.services import learning_record as lr
from tests.test_family import V1, _four_question_world, real_auth, _att  # noqa: F401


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
