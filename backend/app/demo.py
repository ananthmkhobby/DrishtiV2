"""
DEMO MODE: scripted grading so the UI can be built and shown without an AI key.

Remove when real AI is configured:
  1. delete this file and scripts/seed_demo.py (and backend/demo.db)
  2. delete the two `# DEMO` hooks in app/routers/practice.py
  3. drop `demo_mode` from app/config.py
Only active when DEMO_MODE=true AND ENVIRONMENT is development/test.

Each station cycles through the same story per question, so a tablet that keeps
uploading photos sees every prompter state in turn:
  on track -> misconception (counter-question) -> on track -> arithmetic slip
  -> solved -> blurry photo -> (repeat)
"""
import asyncio
import hashlib
import uuid

from sqlalchemy import func, select

from app.config import Settings
from app.models.misconception import Misconception
from app.models.practice_attempt import PracticeAttempt

_STEPS = [
    "Write down what is given",
    "Choose the method",
    "Work out the first part",
    "Combine the parts",
]
_COUNTER = "Walk me through how you got this step. What did you do first?"
_HINT = "Look at the step marked with ! and check it against the one before it. What changed between them?"

# (student_state, validation_status, steps_shown, error_step_index, counter_question, quality_rejection)
_STORY = [
    ("progressing", "valid_progress", 2, None, None, None),
    ("misconception", "conceptual_misconception", 3, 2, _COUNTER, None),
    ("progressing", "valid_progress", 3, None, None, None),
    ("stuck", "arithmetic_slip", 3, 1, None, None),
    ("solved", "solved", 4, None, None, None),
    ("ambiguous", None, 0, None, None, "blur"),
]


def enabled(settings: Settings) -> bool:
    return settings.demo_mode and (settings.is_development or settings.is_test)


def hint_text() -> str:
    return _HINT


async def demo_misconception_code(db) -> str | None:
    code = (await db.execute(
        select(Misconception.code).where(Misconception.subject_key == "math").order_by(Misconception.code).limit(1)
    )).scalars().first()
    return code


async def grade_attempt(attempt_id: uuid.UUID, db) -> PracticeAttempt:
    attempt = await db.get(PracticeAttempt, attempt_id)
    prior = (await db.execute(
        select(func.count()).select_from(PracticeAttempt).where(
            PracticeAttempt.question_id == attempt.question_id,
            PracticeAttempt.station_id == attempt.station_id,
            PracticeAttempt.id != attempt.id,
            PracticeAttempt.created_at <= attempt.created_at,
        )
    )).scalar_one()
    state, validation, n_steps, bad, counter, reject = _STORY[prior % len(_STORY)]

    await asyncio.sleep(1.2)  # feel like a real grading round-trip

    attempt.student_state = state
    attempt.recognized_steps = [{"text": t} for t in _STEPS[:n_steps]]
    attempt.recognition_confidence = 0.9
    if reject:
        attempt.capture_quality_status = f"rejected_{reject}"
        attempt.capture_quality_reason = reject
    else:
        attempt.capture_quality_status = "ok"
        attempt.validation_status = validation
        attempt.error_step_index = bad
        attempt.counter_question = counter
        if state == "misconception":
            attempt.misconception_code = await demo_misconception_code(db)
        if state == "stuck":
            attempt.hint_level, attempt.hint_text = 1, _HINT
            attempt.hint_hash = hashlib.sha256(_HINT.encode()).hexdigest()[:16]
    attempt.status = "complete"
    await db.commit()
    await db.refresh(attempt)
    return attempt


def sample_lesson(subject: str, topic: str) -> str:
    """Stand-in for the AI lesson on a concept."""
    return (
        f"Today you are learning about {topic} in {subject}.\n\n"
        f"First, read the idea slowly. Say it in your own words. Then look at one small example "
        f"and follow every step.\n\n"
        f"When you feel ready, try the questions. Write your working on paper so I can follow along."
    )


def sample_questions(subject: str, topic: str, count: int) -> list[dict]:
    """Stand-in for AI question generation: n plausible questions on the topic."""
    templates = [
        ("easy", "Explain in your own words what {t} means, then give one example."),
        ("medium", "Solve a worked example on {t}. Show every step."),
        ("medium", "Find the mistake in this working on {t}, then correct it."),
        ("hard", "Make up your own problem on {t} and solve it."),
        ("easy", "Write the first step you would take for a {t} problem."),
    ]
    out = []
    for i in range(count):
        diff, tpl = templates[i % len(templates)]
        out.append({
            "subject": subject, "topic": topic, "difficulty": diff, "text": tpl.format(t=topic),
            "answer_domain": "conceptual",
            "expected_solution_graph": [{"label": "standard method", "steps": [
                {"step": t, "description": "demo step"} for t in _STEPS]}],
            "final_answer": {"text": "(demo)"},
            "known_misconceptions": [],
        })
    return out


# What "reading a photo of a worksheet" returns until a real vision model is wired in.
PHOTO_TEXT = """Science worksheet - states of matter. Due Friday.
1. Name the three states of matter and give one example of each.
2. Why does ice float on water?
3. What happens to water particles when water boils?
"""
