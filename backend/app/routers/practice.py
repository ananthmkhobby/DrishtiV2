"""
The child's side of guided practice: upload a photo of the page, read the graded attempt,
and ask for the hint after the counter-question. Homework, stations and progress live in family.py.
"""
import asyncio
import hashlib
import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, File, Form, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app import demo  # DEMO
from app.config import get_settings
from app.dependencies import DB, AttemptAny, StationAny
from app.exceptions import ACIError
from app.models.practice_attempt import PracticeAttempt
from app.models.practice_question import PracticeQuestion
from app.models.practice_station import PracticeStation
from app.models.session import Session
from app.routers import family
from app.schemas.practice import PracticeAttemptResponse
from app.services import local_grading, practice_service, storage_service
from app.services.misconception_library import parse_grade
from app.uploads import MAX_IMAGE_BYTES, image_media_type, is_jpeg_or_png, read_audio, read_image

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Guided Practice"])

_ALLOWED_SCAN_CONTENT_TYPES = {"image/jpeg", "image/png", "image/jpg"}
_ALLOWED_ATTEMPT_IMAGE_TYPES = _ALLOWED_SCAN_CONTENT_TYPES | {"image/webp"}
_ALLOWED_AUDIO_CONTENT_TYPES = {"audio/webm", "audio/ogg", "audio/mp4", "audio/wav", "audio/mpeg"}


async def _read_attempt_media(
    image: UploadFile | None, audio: UploadFile | None,
) -> tuple[bytes | None, bytes | None]:
    """
    Exactly one of image/audio must be provided — a written capture (photo
    of notebook work) or a spoken answer (for theory/conceptual questions
    with nothing to photograph). Shared by both attempt-creation endpoints.
    """
    if image is not None and audio is not None:
        raise ACIError("AMBIGUOUS_INPUT", "Provide either an image or audio, not both", 400)
    if image is not None:
        if image.content_type not in _ALLOWED_ATTEMPT_IMAGE_TYPES:
            raise ACIError("INVALID_IMAGE_TYPE", "Only JPEG, PNG, and WebP images are accepted", 400)
        return await read_image(image, allow_webp=True), None
    if audio is not None:
        if audio.content_type not in _ALLOWED_AUDIO_CONTENT_TYPES:
            raise ACIError("INVALID_AUDIO_TYPE", "Unsupported audio format", 400)
        return None, await read_audio(audio)
    raise ACIError("NO_CAPTURE_PROVIDED", "Provide either an image or audio capture", 400)


async def _persist_attempt(
    db: DB, question: PracticeQuestion, image_bytes: bytes | None, audio_bytes: bytes | None,
    student_label: str | None, station_id: uuid.UUID | None,
) -> PracticeAttempt:
    prior_count = (
        await db.execute(
            select(func.count()).select_from(PracticeAttempt).where(PracticeAttempt.question_id == question.id)
        )
    ).scalar_one()
    attempt_no = prior_count + 1
    attempt_id = uuid.uuid4()

    if audio_bytes is not None:
        input_type = "audio"
        image_path = None
        image_size_kb = None
        audio_path = await storage_service.save_practice_attempt_audio(
            question.session_id, str(attempt_id), audio_bytes,
        )
    else:
        input_type = "image"
        audio_path = None
        image_path = await storage_service.save_practice_attempt_image(
            question.session_id, str(attempt_id), image_bytes,
        )
        image_size_kb = int(len(image_bytes) / 1024)

    attempt = PracticeAttempt(
        id=attempt_id,
        question_id=question.id,
        session_id=question.session_id,
        station_id=station_id,
        attempt_no=attempt_no,
        student_label=student_label,
        input_type=input_type,
        image_path=image_path,
        image_size_kb=image_size_kb,
        audio_path=audio_path,
        captured_at=datetime.now(timezone.utc),
        status="processing",
    )
    db.add(attempt)
    await db.commit()
    await db.refresh(attempt)
    return attempt


async def _run_attempt_background(attempt_id: uuid.UUID, image_bytes: bytes | None = None):
    from app.database import _get_session_factory
    factory = _get_session_factory()
    async with factory() as db:
        try:
            if demo.enabled(get_settings()):  # DEMO
                attempt = await demo.grade_attempt(attempt_id, db)  # DEMO
            else:
                attempt = await practice_service.process_attempt(attempt_id, db, image_bytes=image_bytes)
            # Bound the raw attempt history. Best-effort: a pruning failure must not fail a graded attempt.
            try:
                await practice_service.prune_old_attempts_with_summary(
                    db, attempt.question_id, attempt.station_id,
                )
            except Exception:
                logger.exception("Attempt-history pruning failed for question %s", attempt.question_id)
        except Exception:
            logger.exception("Background practice-attempt processing failed for %s", attempt_id)
            try:
                failed = await db.get(PracticeAttempt, attempt_id)
                if failed:
                    failed.status = "failed"
                    failed.error_message = "internal_error"
                    await db.commit()
            except Exception:
                logger.exception("Also failed to mark attempt %s as failed", attempt_id)
        finally:
            from app.services import attempt_events

            attempt_events.notify(attempt_id)


def _attempt_has_mark(attempt: PracticeAttempt) -> bool:
    return any(isinstance(s, dict) and s.get("mark") for s in (attempt.recognized_steps or []))


def _attempt_wait_done(attempt: PracticeAttempt, wait_mark: bool) -> bool:
    if attempt.status == "processing":
        return False
    if not wait_mark:
        return True
    if attempt.error_step_index is None or attempt.validation_reason_code == "no_new_work_since_last_capture":
        return True
    if (attempt.latency_ms_breakdown or {}).get("mark_done"):
        return True
    return _attempt_has_mark(attempt)


@router.get("/practice-attempts/{attempt_id}", response_model=PracticeAttemptResponse)
async def get_attempt(
    attempt_id: uuid.UUID,
    db: DB,
    p: AttemptAny,
    wait: int = Query(0, ge=0, le=20),
    wait_mark: bool = Query(False),
):
    import time

    from app.services import attempt_events

    attempt = await db.get(PracticeAttempt, attempt_id)
    if not attempt:
        raise ACIError("ATTEMPT_NOT_FOUND", "Practice attempt not found", 404)
    if wait > 0 and not _attempt_wait_done(attempt, wait_mark):
        deadline = time.monotonic() + float(wait)
        while not _attempt_wait_done(attempt, wait_mark):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            # Release the DB transaction while sleeping so no connection is held idle and cross-worker
            # updates on Postgres/SQLite are visible on the next read.
            await db.rollback()
            await attempt_events.wait_for_change(attempt_id, min(0.5, remaining))
            db.expire_all()
            attempt = await db.get(PracticeAttempt, attempt_id)
            if not attempt:
                raise ACIError("ATTEMPT_NOT_FOUND", "Practice attempt not found", 404)
    return PracticeAttemptResponse.from_orm(attempt)


@router.get("/practice-attempts/{attempt_id}/photo")
async def attempt_photo(attempt_id: uuid.UUID, db: DB, p: AttemptAny):
    """
    The photo as it was graded: turned upright, straightened and cropped to the page. The marks on the steps (step.mark.box) are
    positions on THIS image, so showing them anywhere else would put the circle in the wrong place.
    """
    attempt = await db.get(PracticeAttempt, attempt_id)
    if not attempt or not attempt.image_path:
        raise ACIError("PHOTO_NOT_FOUND", "There is no photo for this try.", 404)
    try:
        data = await storage_service.load_frame_bytes(attempt.image_path)
    except Exception as exc:
        logger.info("photo for attempt %s could not be read: %s", attempt_id, exc)
        raise ACIError("PHOTO_NOT_FOUND", "That photo is no longer kept.", 404) from exc
    return Response(content=data, media_type=image_media_type(data), headers={"Cache-Control": "private, no-store"})


async def _grade_of(db, attempt) -> int | None:
    """The homework's grade as a number, so hints speak at the child's level."""
    sess = await db.get(Session, attempt.session_id)
    return parse_grade(sess.grade) if sess else None


@router.post("/practice-attempts/{attempt_id}/skip-explanation", response_model=PracticeAttemptResponse)
async def skip_explanation(attempt_id: uuid.UUID, db: DB, p: AttemptAny):
    """
    A student who doesn't want to (or can't, e.g. no working mic) respond
    to the counter-question — gives them the real hint immediately instead
    of leaving them stuck with only a question and no way to answer it.
    """
    attempt = await db.get(PracticeAttempt, attempt_id)
    if not attempt:
        raise ACIError("ATTEMPT_NOT_FOUND", "Practice attempt not found", 404)
    if not attempt.counter_question:
        raise ACIError("NO_COUNTER_QUESTION", "This attempt has no counter-question awaiting a response", 409)
    if attempt.explanation_outcome is not None:
        raise ACIError("ALREADY_EXPLAINED", "This attempt's counter-question was already answered", 409)

    question = await db.get(PracticeQuestion, attempt.question_id)
    if not question:
        raise ACIError("QUESTION_NOT_FOUND", "The attempt's question no longer exists", 404)

    attempt.explanation_outcome = "skipped"
    settings = get_settings()
    if demo.enabled(settings):  # DEMO
        attempt.hint_text, attempt.hint_level = demo.hint_text(), 1  # DEMO
        await db.commit()  # DEMO
        await db.refresh(attempt)  # DEMO
        return PracticeAttemptResponse.from_orm(attempt)  # DEMO
    from app import llm_client

    validation = {"validation_status": attempt.validation_status, "misconception_code": attempt.misconception_code}
    hint_text, effective_level = await practice_service.generate_safe_hint(
        question, 1, validation, grade=await _grade_of(db, attempt),
        ollama_base_url=settings.ollama_base_url,
        ollama_model=settings.ollama_brain_model,
        openai_api_key=llm_client.effective_chat_api_key(settings),
        local_enabled=settings.practice_local_llm_enabled,
    )
    attempt.hint_text = hint_text
    attempt.hint_level = effective_level
    attempt.hint_hash = hashlib.sha256(hint_text.encode()).hexdigest()[:16]

    await db.commit()
    await db.refresh(attempt)
    return PracticeAttemptResponse.from_orm(attempt)


async def _resolve_station(db: DB, station_id: uuid.UUID) -> PracticeStation:
    station = await db.get(PracticeStation, station_id)
    if not station:
        raise ACIError("STATION_NOT_FOUND", "Practice station not found", 404)
    return station


async def _active_question(db: DB, station: PracticeStation) -> PracticeQuestion:
    if not station.active_question_id:
        raise ACIError("NO_ACTIVE_QUESTION", "There is no question to work on right now.", 409)
    question = await db.get(PracticeQuestion, station.active_question_id)
    if not question or question.session_id != station.session_id:
        raise ACIError(
            "QUESTION_NOT_FOUND", "The station's assigned question no longer exists", 404
        )
    if question.status != "approved":
        raise ACIError("QUESTION_NOT_APPROVED", "This question isn't ready yet", 409)
    return question


@router.post("/practice-stations/{station_id}/scan")
async def scan_homework_page(
    station_id: uuid.UUID, request: Request, response: Response, db: DB, p: StationAny
):
    """One in-memory camera frame, with no attempt, storage or grading side effects."""
    from app.ocr import scan_pipeline

    if not get_settings().local_homework_scan:
        raise ACIError("SCAN_DISABLED", "Local homework scanning is turned off.", 404)
    station = await _resolve_station(db, station_id)
    question = await _active_question(db, station)
    # Raw bytes avoid multipart spooling a large notebook photo to a temporary file.
    if request.headers.get("content-type") not in _ALLOWED_SCAN_CONTENT_TYPES:
        raise ACIError("INVALID_IMAGE_TYPE", "Only JPEG and PNG images are accepted", 400)
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_IMAGE_BYTES:
            raise ACIError("IMAGE_TOO_LARGE", "Try a photo under 10 MB.", 413)
        data.extend(chunk)
    if not is_jpeg_or_png(data):
        raise ACIError("INVALID_IMAGE_TYPE", "Only JPEG and PNG images are accepted", 400)
    try:
        result = await asyncio.to_thread(scan_pipeline.scan_homework, bytes(data), question.subject)
    except scan_pipeline.ScanError as exc:
        raise ACIError(exc.code, str(exc), 400) from exc
    response.headers["Cache-Control"] = "no-store"
    return result.as_dict()


class LocalAnswer(BaseModel):
    question_id: uuid.UUID
    submission_id: uuid.UUID
    automatic: bool = False
    answer: str = Field(min_length=1, max_length=160)


@router.post("/practice-stations/{station_id}/grade")
async def grade_local_answer(station_id: uuid.UUID, body: LocalAnswer, db: DB, p: StationAny):
    """Grade a single final line from the local reader. No photo, demo grader or LLM."""
    settings = get_settings()
    if not (settings.local_homework_scan and settings.local_homework_grading):
        raise ACIError("GRADING_DISABLED", "Local grading is turned off.", 404)
    station = await db.get(PracticeStation, station_id, with_for_update=True)
    if not station or station.active_question_id != body.question_id:
        raise ACIError("QUESTION_CHANGED", "The question changed. Scan your page again.", 409)
    question = await _active_question(db, station)
    child_id = station.child_id
    question_id = question.id
    answer = body.answer.strip()
    correct, value = local_grading.check_answer(question, answer)
    # Camera retries can outlive a tab and OCR formatting can vary between frames.
    # Count each distinct numeric value and verdict once per question in automatic mode.
    key = f"auto:{question.id}:{value}:{correct}" if body.automatic else str(body.submission_id)
    attempt_id = uuid.uuid5(station_id, key)
    steps = [{"text": answer}]
    prior = await db.get(PracticeAttempt, attempt_id)
    inserted = False
    if prior is None:
        if question.id in (await family._solved(db, [station_id])).get(station_id, set()):
            raise ACIError("ALREADY_SOLVED", "You already finished this question.", 409)
        tries = await family._tries(db, station_id, question.id)
        db.add(PracticeAttempt(
            id=attempt_id, session_id=station.session_id, station_id=station_id,
            question_id=question.id, attempt_no=tries + 1, student_label=station.label,
            input_type="text", status="complete", capture_quality_status="ok",
            captured_at=datetime.now(timezone.utc), recognized_steps=steps,
            validation_reason_code="local_final_answer",
            validation_status="solved" if correct else "arithmetic_slip",
            student_state="solved" if correct else "stuck",
        ))
        try:
            await db.commit()
            inserted = True
        except IntegrityError:
            await db.rollback()
            prior = await db.get(PracticeAttempt, attempt_id)
            if prior is None:
                raise
            station = await _resolve_station(db, station_id)
    if prior and (
        prior.question_id != body.question_id
        or (not body.automatic and prior.recognized_steps != steps)
    ):
        raise ACIError("SUBMISSION_CHANGED", "Scan again to submit a new answer.", 409)
    progress = await family._progress_view(db, station)
    if inserted and correct and child_id:
        try:  # the long-term record is an extra: grading never fails because of it
            from app.services import learning_record

            await learning_record.sync_question(db, child_id, station_id, question_id)
            await db.commit()
        except Exception as exc:
            await db.rollback()
            logger.info("learning record not updated: %s", exc)
    return {
        "correct": correct,
        "message": (
            "Your final answer is correct!" if correct else "Check your calculation and try again."
        ),
        "progress": progress,
    }


@router.post(
    "/practice-stations/{station_id}/attempts",
    status_code=202,
    response_model=PracticeAttemptResponse,
)
async def create_station_attempt(
    station_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    db: DB,
    p: StationAny,
    image: UploadFile | None = File(None),
    audio: UploadFile | None = File(None),
    fresh: str = Form("0"),
):
    """
    Periodic auto-capture upload from a station's device — no question_id
    in the request, the station's currently-assigned active_question_id
    decides it, so the capturing device never needs to know or re-select it.
    Accepts either a photo (written work) or a spoken answer.
    """
    if get_settings().local_homework_scan:
        raise ACIError("SCAN_ONLY", "Refresh to scan your page locally.", 409)
    station = await _resolve_station(db, station_id)
    question = await _active_question(db, station)

    image_bytes, audio_bytes = await _read_attempt_media(image, audio)

    attempt = await _persist_attempt(
        db, question, image_bytes, audio_bytes, station.label, station_id=station.id,
    )

    station.last_capture_at = datetime.now(timezone.utc)
    meta = {"fresh": fresh == "1"}   # the page changed / the child asked to check: a new reply, not a re-look
    if image_bytes is not None:
        meta["upload_bytes"] = len(image_bytes)
    attempt.latency_ms_breakdown = meta
    await db.commit()

    background_tasks.add_task(_run_attempt_background, attempt.id, image_bytes)
    return PracticeAttemptResponse.from_orm(attempt)
