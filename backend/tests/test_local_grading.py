"""Station-scoped, offline numeric grading has no image or model side effects."""

import uuid

import pytest
from sqlalchemy import func, select

from app import answer_keys, tutor
from app.config import get_settings
from app.database import _get_session_factory
from app.models.child import Child
from app.models.learner import ChildTopicState, LearningEvent
from app.models.practice_attempt import PracticeAttempt
from app.models.practice_question import PracticeQuestion
from app.models.practice_station import PracticeStation
from app.models.session import Session
from app.models.teacher import Teacher
from app.security import create_station_token
from app.services import learning_record, local_grading


@pytest.fixture
async def grading_station(db, client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "skip_auth", False)
    monkeypatch.setattr(settings, "local_homework_scan", True)
    monkeypatch.setattr(settings, "local_homework_grading", True)

    session = Session(id=uuid.uuid4(), teacher_id=uuid.uuid4(), status="active")
    question = PracticeQuestion(
        id=uuid.uuid4(),
        session_id=session.id,
        subject="Maths",
        text="What is 7 x 10?",
        answer_domain="numeric",
        final_answer={"text": "70"},
        status="approved",
    )
    station = PracticeStation(
        id=uuid.uuid4(),
        session_id=session.id,
        active_question_id=question.id,
        label="Asha",
    )
    db.add_all([session, question, station])
    await db.commit()
    client.headers["Authorization"] = f"Bearer {create_station_token(station.id, session.id)}"
    return station, question


def _body(question_id, answer, submission_id=None):
    return {
        "question_id": str(question_id),
        "answer": answer,
        "submission_id": str(submission_id or uuid.uuid4()),
    }


async def _attempts(db, station_id, question_id):
    return (
        (
            await db.execute(
                select(PracticeAttempt).where(
                    PracticeAttempt.station_id == station_id,
                    PracticeAttempt.question_id == question_id,
                )
            )
        )
        .scalars()
        .all()
    )


async def _attempt_count(db, station_id, question_id):
    return (
        await db.execute(
            select(func.count())
            .select_from(PracticeAttempt)
            .where(
                PracticeAttempt.station_id == station_id,
                PracticeAttempt.question_id == question_id,
            )
        )
    ).scalar_one()


@pytest.mark.parametrize("answer", ["7 × 10 = 70", "70"])
async def test_grade_accepts_numeric_answer_and_updates_progress(
    client, db, grading_station, answer
):
    station, question = grading_station
    response = await client.post(
        f"/v1/practice-stations/{station.id}/grade",
        json=_body(question.id, answer),
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["correct"] is True
    assert isinstance(payload["message"], str) and payload["message"]

    progress = (await client.get(f"/v1/practice-stations/{station.id}/progress")).json()
    assert progress["question_id"] == str(question.id)
    assert progress["tries"] == 1
    assert progress["solved"] == 1
    assert progress["done"] is True

    attempts = await _attempts(db, station.id, question.id)
    assert len(attempts) == 1
    assert attempts[0].input_type == "text"
    assert attempts[0].image_path is None
    assert attempts[0].audio_path is None


async def test_wrong_answer_is_counted_without_leaking_answer(client, db, grading_station):
    station, question = grading_station
    response = await client.post(
        f"/v1/practice-stations/{station.id}/grade",
        json=_body(question.id, "71"),
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["correct"] is False
    assert isinstance(payload["message"], str) and payload["message"]
    assert "70" not in payload["message"]
    assert set(payload) == {"correct", "message", "progress"}
    assert "final_answer" not in response.text

    progress = (await client.get(f"/v1/practice-stations/{station.id}/progress")).json()
    assert progress["tries"] == 1
    assert progress["solved"] == 0
    assert progress["done"] is False
    attempts = await _attempts(db, station.id, question.id)
    assert len(attempts) == 1 and attempts[0].image_path is None


@pytest.mark.parametrize(
    "answer", ["seventy", "70 or 71", "10 × 7 = 70 = 70", "8 × 10 = 70", "1/0", "7 × 10"]
)
async def test_invalid_or_ambiguous_answer_is_rejected_without_counting(
    client, db, grading_station, answer
):
    station, question = grading_station
    response = await client.post(
        f"/v1/practice-stations/{station.id}/grade",
        json=_body(question.id, answer),
    )

    assert response.status_code == 422, response.text
    assert await _attempt_count(db, station.id, question.id) == 0
    progress = (await client.get(f"/v1/practice-stations/{station.id}/progress")).json()
    assert progress["tries"] == 0 and progress["solved"] == 0


@pytest.mark.parametrize("setting", ["local_homework_scan", "local_homework_grading"])
async def test_grade_is_hidden_when_local_feature_is_disabled(
    client, db, grading_station, monkeypatch, setting
):
    station, question = grading_station
    monkeypatch.setattr(get_settings(), setting, False)

    response = await client.post(
        f"/v1/practice-stations/{station.id}/grade",
        json=_body(question.id, "70"),
    )

    assert response.status_code == 404
    assert await _attempt_count(db, station.id, question.id) == 0


async def test_duplicate_submission_is_idempotent(client, db, grading_station):
    station, question = grading_station
    submission_id = uuid.uuid4()
    body = _body(question.id, "70", submission_id)

    first = await client.post(f"/v1/practice-stations/{station.id}/grade", json=body)
    second = await client.post(f"/v1/practice-stations/{station.id}/grade", json=body)

    assert first.status_code == second.status_code == 200
    assert first.json()["correct"] is second.json()["correct"] is True
    assert await _attempt_count(db, station.id, question.id) == 1
    assert (await client.get(f"/v1/practice-stations/{station.id}/progress")).json()["tries"] == 1


async def test_stale_question_is_rejected_without_counting(client, db, grading_station):
    station, question = grading_station
    stale = PracticeQuestion(
        id=uuid.uuid4(),
        session_id=station.session_id,
        subject="Maths",
        text="What is 8 x 10?",
        answer_domain="numeric",
        final_answer={"text": "80"},
        status="approved",
    )
    db.add(stale)
    await db.commit()

    response = await client.post(
        f"/v1/practice-stations/{station.id}/grade",
        json=_body(stale.id, "80"),
    )

    assert response.status_code == 409
    assert await _attempt_count(db, station.id, question.id) == 0
    assert await _attempt_count(db, station.id, stale.id) == 0


async def test_station_token_cannot_grade_another_station(client, db, grading_station):
    station, question = grading_station
    sibling = PracticeStation(
        id=uuid.uuid4(),
        session_id=station.session_id,
        active_question_id=question.id,
        label="Ravi",
    )
    db.add(sibling)
    await db.commit()

    response = await client.post(
        f"/v1/practice-stations/{sibling.id}/grade",
        headers={"Authorization": f"Bearer {create_station_token(station.id, station.session_id)}"},
        json=_body(question.id, "70"),
    )

    assert response.status_code == 404
    assert await _attempt_count(db, sibling.id, question.id) == 0


@pytest.mark.parametrize(
    ("key", "response", "correct"),
    [
        ("1/2", "0.5", True),
        ("0.25", "2 / 8", True),
        ("1/3", "0.33", False),
        ("x = -4", "x = −4", True),
        ("x = 5", "x = 6", False),
        ("70", "10*7=70", True),
        ("70", "7x10=71", False),
    ],
)
def test_exact_final_values(key, response, correct):
    question = PracticeQuestion(final_answer={"text": key}, text="What is 7 x 10?")
    assert local_grading.check_answer(question, response)[0] is correct


@pytest.mark.parametrize("key", [None, {"text": "Light travels in straight lines"}])
async def test_no_numeric_key_keeps_scanning_only(client, db, grading_station, key):
    station, question = grading_station
    question.final_answer = key
    await db.commit()
    url = f"/v1/practice-stations/{station.id}"
    progress = (await client.get(url + "/progress")).json()
    assert progress["local_homework_scan"] and not progress["can_grade_locally"]
    response = await client.post(url + "/grade", json=_body(question.id, "70"))
    assert response.status_code == 422
    assert await _attempt_count(db, station.id, question.id) == 0


async def test_wrong_then_correct_tracks_one_solve(client, db, grading_station):
    station, question = grading_station
    url = f"/v1/practice-stations/{station.id}/grade"
    first = _body(question.id, "71")
    wrong = await client.post(url, json=first)
    assert not wrong.json()["progress"]["question_done"]
    changed = await client.post(url, json={**first, "answer": "70"})
    assert changed.status_code == 409
    right = await client.post(url, json=_body(question.id, "70"))
    assert right.json()["progress"]["question_done"] and right.json()["progress"]["done"]
    repeated = await client.post(url, json=_body(question.id, "70"))
    assert repeated.status_code == 409
    assert await _attempt_count(db, station.id, question.id) == 2


async def test_automatic_reads_count_distinct_values_once_even_after_restart(
    client, db, grading_station
):
    station, question = grading_station
    url = f"/v1/practice-stations/{station.id}/grade"
    for answer, tries in [
        ("7 x 10 = 71", 1), ("71", 1), ("71.0", 1), ("142/2", 1),
        ("72", 2), ("71", 2), ("70", 3), ("7 × 10 = 70", 3),
    ]:
        response = await client.post(url, json={**_body(question.id, answer), "automatic": True})
        assert response.status_code == 200
        assert response.json()["progress"]["tries"] == tries
        assert response.json()["correct"] is (tries == 3)
    assert await _attempt_count(db, station.id, question.id) == 3


async def test_automatic_read_succeeds_after_answer_key_is_corrected(
    client, db, grading_station
):
    station, question = grading_station
    url = f"/v1/practice-stations/{station.id}/grade"
    question.final_answer = {"text": "71"}
    await db.commit()

    first = await client.post(url, json={**_body(question.id, "70"), "automatic": True})
    assert first.status_code == 200
    assert first.json()["correct"] is False
    assert first.json()["progress"]["done"] is False
    assert first.json()["progress"]["tries"] == 1

    question.final_answer = {"text": "70"}
    await db.commit()

    second = await client.post(url, json={**_body(question.id, "70"), "automatic": True})
    assert second.status_code == 200
    assert second.json()["correct"] is True
    assert second.json()["progress"]["question_done"] is True
    assert second.json()["progress"]["done"] is True
    assert second.json()["progress"]["tries"] == 2

    # Repeating the now-accepted automatic answer stays idempotent.
    repeat = await client.post(url, json={**_body(question.id, "70"), "automatic": True})
    assert repeat.status_code == 200
    assert repeat.json()["correct"] is True
    assert repeat.json()["progress"]["done"] is True
    assert repeat.json()["progress"]["tries"] == 2
    assert await _attempt_count(db, station.id, question.id) == 2


async def _attach_child(db, station):
    session = await db.get(Session, station.session_id)
    teacher = Teacher(id=session.teacher_id, name="Parent")
    child = Child(id=uuid.uuid4(), parent_id=teacher.id, name="Asha")
    station.child_id = child.id
    db.add_all([teacher, child])
    await db.commit()
    return child


async def test_unverified_key_is_not_gradable_offline(client, db, grading_station):
    station, question = grading_station
    question.final_answer = {"text": "70", "verified": False}
    await db.commit()

    assert not local_grading.can_grade(question)
    url = f"/v1/practice-stations/{station.id}"
    progress = (await client.get(url + "/progress")).json()
    assert progress["local_homework_scan"] and not progress["can_grade_locally"]
    response = await client.post(url + "/grade", json=_body(question.id, "70"))
    assert response.status_code == 422
    assert response.json()["error"] == "NO_LOCAL_KEY"
    assert await _attempt_count(db, station.id, question.id) == 0


async def test_correct_grade_syncs_learning_record_once(client, db, grading_station, monkeypatch):
    station, question = grading_station
    child = await _attach_child(db, station)
    calls = 0
    real_sync = learning_record.sync_question

    async def spy_sync(*args, **kwargs):
        nonlocal calls
        calls += 1
        return await real_sync(*args, **kwargs)

    monkeypatch.setattr(learning_record, "sync_question", spy_sync)
    url = f"/v1/practice-stations/{station.id}/grade"

    wrong = await client.post(url, json=_body(question.id, "71"))
    assert wrong.status_code == 200 and wrong.json()["correct"] is False
    assert calls == 0

    submission_id = uuid.uuid4()
    body = _body(question.id, "70", submission_id)
    right = await client.post(url, json=body)
    assert right.status_code == 200 and right.json()["correct"] is True
    assert calls == 1

    # Replaying the same submission must not trigger a second sync.
    replay = await client.post(url, json=body)
    assert replay.status_code == 200 and replay.json()["correct"] is True
    assert calls == 1

    async with _get_session_factory()() as fresh:
        events = (
            await fresh.execute(
                select(LearningEvent).where(
                    LearningEvent.child_id == child.id,
                    LearningEvent.source == learning_record.SOURCE,
                )
            )
        ).scalars().all()
        assert len(events) == 1 and events[0].correct is True
        state = (
            await fresh.execute(select(ChildTopicState).where(ChildTopicState.child_id == child.id))
        ).scalars().one()
        assert state.n == 1


async def test_correct_grade_skips_learning_record_without_child(
    client, db, grading_station, monkeypatch
):
    station, question = grading_station
    assert station.child_id is None

    async def fail_sync(*args, **kwargs):
        raise AssertionError("sync_question should be skipped without child_id")

    monkeypatch.setattr(learning_record, "sync_question", fail_sync)
    response = await client.post(
        f"/v1/practice-stations/{station.id}/grade",
        json=_body(question.id, "70"),
    )
    assert response.status_code == 200 and response.json()["correct"] is True
    assert await _attempt_count(db, station.id, question.id) == 1


async def test_learning_record_sync_failure_still_returns_200_and_keeps_attempt(
    client, db, grading_station, monkeypatch
):
    station, question = grading_station
    station_id, question_id = station.id, question.id
    child_id = (await _attach_child(db, station)).id
    real_sync = learning_record.sync_question

    async def boom(sync_db, cid, sid, qid):
        assert await real_sync(sync_db, cid, sid, qid) == 1
        raise RuntimeError("learning record down")

    monkeypatch.setattr(learning_record, "sync_question", boom)
    response = await client.post(
        f"/v1/practice-stations/{station_id}/grade",
        json=_body(question_id, "70"),
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["correct"] is True
    assert payload["progress"]["solved"] == 1 and payload["progress"]["done"] is True
    # Check the request session so a missing rollback leaves the flushed sync visible.
    leaked_events = (
        await db.execute(
            select(LearningEvent).where(
                LearningEvent.child_id == child_id, LearningEvent.source == learning_record.SOURCE
            )
        )
    ).scalars().all()
    leaked_states = (
        await db.execute(select(ChildTopicState).where(ChildTopicState.child_id == child_id))
    ).scalars().all()
    assert leaked_events == [] and leaked_states == []
    async with _get_session_factory()() as fresh:
        assert await _attempt_count(fresh, station_id, question_id) == 1
        persisted_events = (
            await fresh.execute(
                select(LearningEvent).where(
                    LearningEvent.child_id == child_id,
                    LearningEvent.source == learning_record.SOURCE,
                )
            )
        ).scalars().all()
        assert persisted_events == []


async def test_offline_wrong_answers_do_not_count_as_tutor_help_rounds(
    client, db, grading_station, monkeypatch
):
    station, question = grading_station
    url = f"/v1/practice-stations/{station.id}"
    for guess in ("71", "72", "73", "74", "75"):
        res = await client.post(url + "/grade", json=_body(question.id, guess))
        assert res.status_code == 200 and res.json()["correct"] is False

    attempts = await _attempts(db, station.id, question.id)
    assert len(attempts) == 5
    assert all(not tutor.is_help_attempt(a) for a in attempts)

    monkeypatch.setattr(get_settings(), "local_homework_scan", False)
    help_res = await client.post(url + "/help", json={})
    assert help_res.status_code == 200, help_res.text
    payload = help_res.json()
    assert payload["hint_level"] == 1
    assert payload["student_state"] == "stuck"


async def test_help_and_explain_are_refused_in_local_mode(client, db, grading_station, monkeypatch):
    station, question = grading_station
    url = f"/v1/practice-stations/{station.id}"

    async def forbid(*args, **kwargs):
        raise AssertionError("AI helper must not run in local mode")

    monkeypatch.setattr(tutor, "respond", forbid)
    monkeypatch.setattr(answer_keys, "explain", forbid)

    help_res = await client.post(url + "/help", json={})
    assert help_res.status_code == 409
    assert help_res.json()["error"] == "SCAN_ONLY"
    assert await _attempt_count(db, station.id, question.id) == 0

    explain_res = await client.post(url + "/explain", json={"previous": []})
    assert explain_res.status_code == 409
    assert explain_res.json()["error"] == "SCAN_ONLY"
    assert await _attempt_count(db, station.id, question.id) == 0

    # Even with an already-revealed answer, /explain is still refused before calling AI.
    db.add(
        PracticeAttempt(
            session_id=station.session_id,
            station_id=station.id,
            question_id=question.id,
            attempt_no=1,
            input_type="text",
            status="complete",
            student_state="revealed",
        )
    )
    await db.commit()
    explain_after_reveal = await client.post(url + "/explain", json={"previous": []})
    assert explain_after_reveal.status_code == 409
    assert explain_after_reveal.json()["error"] == "SCAN_ONLY"
    assert await _attempt_count(db, station.id, question.id) == 1
