"""Station-scoped, offline numeric grading has no image or model side effects."""

import uuid

import pytest
from sqlalchemy import func, select

from app.config import get_settings
from app.models.practice_attempt import PracticeAttempt
from app.models.practice_question import PracticeQuestion
from app.models.practice_station import PracticeStation
from app.models.session import Session
from app.security import create_station_token
from app.services import local_grading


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
