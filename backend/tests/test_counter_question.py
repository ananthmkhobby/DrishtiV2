"""
Tests for the "productive struggle" counter-question step — on a student's
FIRST genuine mistake on a question, the system now asks them to explain
their own reasoning BEFORE handing them a hint, instead of going straight
to Gate G. Implements the NBER field-experiment finding (6,000+ middle-
school students) that AI support is most effective intervening with a
reflection prompt right after a mistake, not by immediately becoming more
helpful.

Coverage:
  - generate_counter_question/generate_safe_hint unit
    behavior (mocked LLM, real prompt content)
  - process_attempt: a FIRST mistake sets counter_question and leaves
    hint_text null; a SECOND mistake on the same question (help_streak=1)
    skips the counter-question and goes straight to a normal hint
  - counter-question generation failing or leaking falls back to an
    immediate hint rather than leaving the student with nothing
"""
from __future__ import annotations

import json
import types
import uuid
from unittest.mock import AsyncMock, patch

import cv2
import numpy as np
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.session import Session
from app.models.practice_question import PracticeQuestion
from app.models.practice_station import PracticeStation
from app.models.practice_attempt import PracticeAttempt
from app.ocr import practice_engine
from app.services import practice_service, storage_service
from tests.conftest import TEACHER_ID


def _mock_openai_client(payload: dict):
    calls: list[dict] = []

    async def create(**kwargs):
        calls.append(kwargs)
        message = types.SimpleNamespace(content=json.dumps(payload))
        choice = types.SimpleNamespace(message=message)
        return types.SimpleNamespace(choices=[choice])

    fake_client = types.SimpleNamespace(
        chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create))
    )
    return fake_client, calls


def _make_question(**overrides):
    base = dict(text="Evaluate: lim(x->0) sin(3x)/x", subject="Mathematics", answer_domain="numeric")
    base.update(overrides)
    return PracticeQuestion(session_id=None, **base)


@pytest.mark.asyncio
async def test_generate_counter_question_asks_about_reasoning_not_correctness():
    question = _make_question()
    fake_client, calls = _mock_openai_client({"counter_question": "What identity did you use to expand sin(3x)?"})
    with patch("openai.AsyncOpenAI", return_value=fake_client):
        result = await practice_service.generate_counter_question(
            question, "sin(3x) = 3sinx - 2sin^3x",
            ollama_base_url="http://unreachable.invalid:1", ollama_model="unused",
            openai_api_key="test-key", local_enabled=False,
        )
    assert result["counter_question"] == "What identity did you use to expand sin(3x)?"
    system_prompt_sent = calls[0]["messages"][0]["content"]
    assert "not a hint itself" in system_prompt_sent.lower()
    assert "never state or imply the correct answer" in system_prompt_sent.lower()


@pytest.mark.asyncio
async def test_generate_safe_hint_falls_back_on_leak():
    question = _make_question(final_answer={"text": "1"})
    with patch.object(practice_service, "generate_hint", new=AsyncMock(return_value={"hint_text": "the answer is 1", "source": "cloud"})), \
         patch.object(practice_service, "check_hint_leakage", new=AsyncMock(return_value=True)):
        hint_text, level = await practice_service.generate_safe_hint(
            question, 1, {"validation_status": "arithmetic_slip", "misconception_code": None},
            ollama_base_url="unused", ollama_model="unused", openai_api_key="unused", local_enabled=False,
        )
    assert level == 1
    assert "re-checking" in hint_text.lower()


# ---------------------------------------------------------------------------
# process_attempt integration — real Gate D/pipeline plumbing, mocked LLM gates
# ---------------------------------------------------------------------------

def _valid_test_image_bytes() -> bytes:
    img = np.random.randint(80, 200, (400, 600, 3), dtype=np.uint8)
    cv2.rectangle(img, (50, 50), (550, 350), (0, 0, 0), 3)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return buf.tobytes()


async def _make_attempt(db: AsyncSession, attempt_no: int = 1):
    session = Session(
        teacher_id=uuid.UUID(TEACHER_ID),
        subject="Math", grade="Grade 8",
        status="active",
    )
    db.add(session)
    await db.flush()

    question = PracticeQuestion(
        session_id=session.id, text="47 + 58 = ?", subject="Math", topic="Addition",
        final_answer={"text": "105"}, status="approved",
    )
    db.add(question)
    await db.flush()

    station = PracticeStation(session_id=session.id, label="Desk 1", capture_interval_sec=10, status="capturing")
    station.active_question_id = question.id
    db.add(station)
    await db.flush()

    image_bytes = _valid_test_image_bytes()
    attempt_id = uuid.uuid4()
    image_path = await storage_service.save_practice_attempt_image(session.id, str(attempt_id), image_bytes)

    attempt = PracticeAttempt(
        id=attempt_id, question_id=question.id, session_id=session.id, station_id=station.id,
        attempt_no=attempt_no, input_type="image", image_path=image_path, status="processing",
    )
    db.add(attempt)
    await db.commit()
    return attempt, station, question


# The "productive struggle" counter-question (ask the child to explain, then wait) was replaced by guided help (app/tutor.py):
# every try that needs help is answered at once, in rounds, and the fifth hands the answer over. These tests cover that flow.

_WRONG = {"validation_status": "arithmetic_slip", "error_step_index": 0, "misconception_code": None,
          "reason_code": "wrong_sum", "confidence": 0.9, "source": "cloud", "column_hint": None}
_STEPS = {"steps": [{"text": "47+58=103", "bbox": None, "confidence": 0.95}], "overall_confidence": 0.95, "empty_reason": "none", "diagram_context": None}


async def _next_attempt(db, prior, n):
    attempt_id = uuid.uuid4()
    path = await storage_service.save_practice_attempt_image(prior.session_id, str(attempt_id), _valid_test_image_bytes())
    a = PracticeAttempt(id=attempt_id, question_id=prior.question_id, session_id=prior.session_id, station_id=prior.station_id,
                        attempt_no=n, input_type="image", image_path=path, status="processing")
    db.add(a)
    await db.commit()
    return a


async def _run(db, attempt_id, rounds):
    from app import tutor

    async def fake(db_, attempt, question, written, round_no, *a, **k):
        rounds.append((round_no, written))
        attempt.hint_level = round_no
        attempt.hint_text = f"guidance for round {round_no}"

    with patch.object(practice_engine, "extract_steps", new=AsyncMock(return_value=_STEPS)), \
         patch.object(practice_service, "validate_step", new=AsyncMock(return_value=_WRONG)), \
         patch.object(tutor, "respond", new=fake):
        return await practice_service.process_attempt(attempt_id, db)


@pytest.mark.asyncio
async def test_first_mistake_is_guided_at_once_with_no_waiting_question(db: AsyncSession):
    attempt, station, question = await _make_attempt(db, attempt_no=1)
    rounds = []
    result = await _run(db, attempt.id, rounds)
    assert rounds == [(1, "47+58=103")]                       # the tutor sees what the child wrote
    assert result.hint_level == 1 and result.hint_text == "guidance for round 1"
    assert result.counter_question is None and result.explanation_outcome is None
    assert result.student_state == "stuck"      # an arithmetic slip


@pytest.mark.asyncio
async def test_each_further_mistake_is_the_next_round(db: AsyncSession):
    prior, station, question = await _make_attempt(db, attempt_no=1)
    prior.status, prior.validation_status = "complete", "arithmetic_slip"
    prior.latency_ms_breakdown = {"gate_d_ms": 1}
    await db.commit()
    rounds = []
    result = await _run(db, (await _next_attempt(db, prior, 2)).id, rounds)
    assert [r for r, _ in rounds] == [2] and result.hint_level == 2 and result.hint_text == "guidance for round 2"


@pytest.mark.asyncio
async def test_the_fifth_try_that_needs_help_hands_over_the_answer_for_revision(db: AsyncSession):
    first, station, question = await _make_attempt(db, attempt_no=1)
    rows, last = [first], first
    for n in range(2, 5):
        last = await _next_attempt(db, first, n)
        rows.append(last)
    for r in rows:
        r.status, r.validation_status, r.latency_ms_breakdown = "complete", "arithmetic_slip", {"gate_d_ms": 1}
    await db.commit()
    rounds = []
    fifth = await _run(db, (await _next_attempt(db, first, 5)).id, rounds)
    assert rounds == [] and fifth.student_state == "revision" and fifth.hint_level == 5      # no more guiding: the answer comes next
    assert fifth.post_hint_outcome == "answer_shown_for_revision"


@pytest.mark.asyncio
async def test_saying_i_dont_know_again_to_the_follow_up_is_a_new_round_that_knows_it(db: AsyncSession):
    """The same words again, after guidance, on a page that changed: the next round, told the child is still stuck."""
    from app import tutor

    first, station, question = await _make_attempt(db, attempt_no=1)
    first.status, first.validation_status, first.validation_reason_code = "complete", "incomplete", "non_answer"
    first.recognized_steps, first.student_state, first.hint_level, first.hint_text = [{"text": "I dont know"}], "stuck", 1, "round one guidance"
    first.latency_ms_breakdown = {"gate_d_ms": 1}
    await db.commit()
    seen = []

    async def fake(db_, attempt, question, written, round_no, parent_id, grade, earlier, api_key, still_stuck=False, mistake=None):
        seen.append((round_no, written, earlier, still_stuck))
        attempt.hint_level, attempt.hint_text = round_no, f"guidance for round {round_no}"

    said = {"steps": [{"text": "I dont know", "bbox": None, "confidence": 0.9}], "overall_confidence": 0.9, "empty_reason": "none", "diagram_context": None}
    for fresh, expect_round in ((False, None), (True, 2)):
        a = await _next_attempt(db, first, 2 if not fresh else 3)
        a.latency_ms_breakdown = {"fresh": fresh}
        await db.commit()
        with patch.object(practice_engine, "extract_steps", new=AsyncMock(return_value=said)), patch.object(tutor, "respond", new=fake):
            result = await practice_service.process_attempt(a.id, db)
        if not fresh:
            assert result.validation_reason_code == "non_answer" and result.hint_text == "round one guidance" and not seen   # an unchanged page: carried forward
    assert seen == [(2, "I dont know", ["round one guidance"], True)] and result.hint_level == 2 and result.student_state == "stuck"


@pytest.mark.asyncio
async def test_an_incomplete_written_answer_to_an_explain_question_is_guided_not_left_alone(db: AsyncSession):
    attempt, station, question = await _make_attempt(db, attempt_no=1)
    question.answer_domain = "conceptual"
    await db.commit()
    rounds = []
    from app import tutor

    async def fake(db_, attempt_, q, written, round_no, *a, **k):
        rounds.append((round_no, written))
        attempt_.hint_level, attempt_.hint_text = round_no, "guidance"

    thin = {"validation_status": "incomplete", "error_step_index": None, "misconception_code": None, "reason_code": "insufficient_explanation",
            "confidence": 0.8, "source": "cloud", "column_hint": None}
    steps = {"steps": [{"text": "Fractions", "bbox": None, "confidence": 0.9}, {"text": "To ensure", "bbox": None, "confidence": 0.9}],
             "overall_confidence": 0.9, "empty_reason": "none", "diagram_context": None}
    with patch.object(practice_engine, "extract_steps", new=AsyncMock(return_value=steps)), \
         patch.object(practice_service, "validate_step", new=AsyncMock(return_value=thin)), patch.object(tutor, "respond", new=fake):
        result = await practice_service.process_attempt(attempt.id, db)
    assert rounds == [(1, "Fractions To ensure")] and result.student_state == "stuck" and result.hint_text == "guidance"
    question.answer_domain = "numeric"      # a sum still being written is left alone
    await db.commit()
    nxt = await _next_attempt(db, attempt, 2)
    steps["steps"] = [{"text": "47 + 58", "bbox": None, "confidence": 0.9}]
    with patch.object(practice_engine, "extract_steps", new=AsyncMock(return_value=steps)), \
         patch.object(practice_service, "validate_step", new=AsyncMock(return_value=thin)), patch.object(tutor, "respond", new=fake):
        again = await practice_service.process_attempt(nxt.id, db)
    assert len(rounds) == 1 and again.student_state == "progressing"
