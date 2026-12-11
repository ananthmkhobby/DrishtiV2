import uuid
from datetime import datetime, timezone
from pydantic import BaseModel, field_serializer


def _ser_dt(v: datetime | None) -> str | None:
    if v is None:
        return None
    if v.tzinfo is None:
        v = v.replace(tzinfo=timezone.utc)
    return v.isoformat().replace("+00:00", "Z")


# ─── Practice questions ─────────────────────────────────────────────────────


# ─── Practice attempts ──────────────────────────────────────────────────────


class PracticeAttemptResponse(BaseModel):
    attempt_id: uuid.UUID
    question_id: uuid.UUID
    # Denormalized at response-build time (see from_orm's question_text
    # param) — a station's timeline can span multiple questions if its
    # assignment was ever changed, and a hint/result shown with no
    # indication of which question it's actually about reads as "mixed up"
    # even when each one is computed correctly (reported 2026-09-19).
    # Optional/None for callers that don't look it up (e.g. immediately
    # after creating an attempt, before it's even processed).
    question_text: str | None = None
    session_id: uuid.UUID
    station_id: uuid.UUID | None
    attempt_no: int
    student_label: str | None
    input_type: str
    image_path: str | None
    audio_path: str | None
    captured_at: datetime | None
    capture_quality_status: str | None
    capture_quality_reason: str | None
    recognized_steps: list | None
    recognition_confidence: float | None
    normalized_step: dict | None
    diagram_context: str | None
    gate_d_result: dict | None
    validation_status: str | None
    validation_reason_code: str | None
    error_step_index: int | None
    misconception_code: str | None
    student_state: str | None
    # Productive-struggle step, before Gate G's hint — see practice_service's
    # counter_question wiring. counter_question is set on a first genuine
    # mistake; hint_text stays null until student_explanation/
    # explanation_outcome are filled in (via /explain or /skip-explanation).
    counter_question: str | None
    student_explanation: str | None
    explanation_outcome: str | None
    hint_level: int | None
    hint_text: str | None
    post_hint_outcome: str | None
    latency_ms_breakdown: dict | None
    # {"conceptual_error": str, "perfect_answer": list[str], "tip": str} —
    # None until a student/teacher explicitly requests it (see
    # POST /practice-attempts/{attempt_id}/review); never auto-populated.
    review: dict | None
    teacher_override: dict | None
    teacher_feedback: str | None
    status: str
    error_message: str | None
    created_at: datetime

    model_config = {"from_attributes": True}

    @field_serializer("captured_at", "created_at", mode="plain", when_used="json")
    def _ser(self, v: datetime | None) -> str | None:
        return _ser_dt(v)

    @classmethod
    def from_orm(cls, obj, question_text: str | None = None):
        return cls(
            attempt_id=obj.id,
            question_id=obj.question_id,
            question_text=question_text,
            session_id=obj.session_id,
            station_id=obj.station_id,
            attempt_no=obj.attempt_no,
            student_label=obj.student_label,
            # Defensive: existing rows from before this column existed may
            # have it NULL at the raw data level (the ORM's default="image"
            # only applies to new inserts, not backfilled on old rows by
            # whatever process added the column) — never let that 500 the
            # whole list/refresh endpoint over an old capture.
            input_type=obj.input_type or "image",
            # Never expose server filesystem/S3 paths; clients only need to know a file exists.
            image_path="stored" if obj.image_path else None,
            audio_path="stored" if obj.audio_path else None,
            captured_at=obj.captured_at,
            capture_quality_status=obj.capture_quality_status,
            capture_quality_reason=obj.capture_quality_reason,
            recognized_steps=obj.recognized_steps,
            recognition_confidence=obj.recognition_confidence,
            normalized_step=obj.normalized_step,
            diagram_context=obj.diagram_context,
            gate_d_result=obj.gate_d_result,
            validation_status=obj.validation_status,
            validation_reason_code=obj.validation_reason_code,
            error_step_index=obj.error_step_index,
            misconception_code=obj.misconception_code,
            student_state=obj.student_state,
            counter_question=obj.counter_question,
            student_explanation=obj.student_explanation,
            explanation_outcome=obj.explanation_outcome,
            hint_level=obj.hint_level,
            hint_text=obj.hint_text,
            post_hint_outcome=obj.post_hint_outcome,
            latency_ms_breakdown=obj.latency_ms_breakdown,
            review=obj.review,
            teacher_override=obj.teacher_override,
            teacher_feedback=obj.teacher_feedback,
            status=obj.status,
            error_message=obj.error_message,
            created_at=obj.created_at,
        )


# ─── Practice stations (per-student/notebook capture channel) ──────────────


# ─── Classroom Brain chat — a student asking about their current question ──


# ─── Station-scoped notes/quiz — voice-command analogs of a session's
# generate_notes/generate_quiz, scoped to one station's attempt history ────


# ─── AI Tutor (Learning mode) — a live voice+vision conversation ───────────
# Stateless server-side: the client resends the running turn history each
# call (same shape as a normal chat API) rather than the server tracking a
# session id — see practice_service.tutor_turn().


# ─── Class Misconception Radar ──────────────────────────────────────────────


