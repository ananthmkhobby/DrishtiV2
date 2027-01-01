"""
Ready-to-draw screens for thin devices (the Drishti lamp's ESP32). The device uploads photos to the station's
/attempts endpoint as before, then draws whatever GET /screen returns and sends taps to POST /tap. All the wording
and "what does this attempt mean for the child" logic lives here, so changing it never needs a firmware update.
The web app's frontend/src/lib/coach.ts does the same job in the browser; keep the wording in step.
"""
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.config import Settings, get_settings
from app.dependencies import DB, StationAny
from app.exceptions import ACIError
from app.models.practice_attempt import PracticeAttempt
from app.models.practice_question import PracticeQuestion
from app.models.practice_station import PracticeStation
from app.routers import family, practice

router = APIRouter(tags=["Device"])

_NOTHING_YET = {"no_progress_made", "no_relevant_content", "insufficient_explanation", "insufficient_information", "off_topic_content"}
_GUIDANCE = {"solved", "progressing", "stuck", "misconception", "guardian_required", "revision"}

_RETAKE = {
    "too_blurry": "The page is blurry. Hold it still for a moment.",
    "too_dark": "It's too dark. Turn the lamp up.",
    "too_small": "Move the page under the lamp.",
}
_UNREADABLE = {
    "off_topic_content": "That doesn't look like this question. Show me your work on it.",
    "blank_page": "I can't see any writing yet.",
    "recognition_unavailable": "I couldn't check that one. Looking again soon.",
}
# A spoken answer (the lamp without a camera) gets no advice about writing or the page.
_UNHEARD = {
    "off_topic_content": "That doesn't sound like this question. Tell me how you'd solve it.",
    "recognition_unavailable": "I couldn't check that one. Press Help and try again.",
}


def _is_guidance(a) -> bool:
    return a.status == "complete" and a.capture_quality_status == "ok" and a.student_state in _GUIDANCE


def note_for(a) -> str:
    """A short message for a look that gave no usable answer."""
    if a.input_type == "audio":
        if a.status == "failed":
            return "I couldn't check that one. Press Help and try again."
        unheard = "I didn't catch that. Press Help and say it again."
        return _UNHEARD.get(a.validation_reason_code or "", unheard)
    if a.status == "failed":
        return "I couldn't read that one. Looking again soon."
    if (a.capture_quality_status or "").startswith("rejected_"):
        return _RETAKE.get(a.capture_quality_reason or "", "Move the page under the lamp and hold it steady.")
    return _UNREADABLE.get(a.validation_reason_code or "", "I can't read that clearly. Write a little bigger.")


def shown_attempt(attempts: list):
    """The attempt whose guidance stays on screen: the newest real guidance (a blurry look does not wipe a hint)."""
    return next((a for a in attempts if a.status != "processing" and _is_guidance(a)), None)


def _steps(a) -> list[dict]:
    texts = [s.get("text") for s in (a.recognized_steps or []) if isinstance(s, dict) and s.get("text")]
    bad, solved = a.error_step_index, a.student_state == "solved"
    return [
        {"text": t, "mark": "wrong" if bad is not None and i == bad else "pending" if bad is not None and i > bad
         else "ok" if solved or bad is None or i < bad else "pending"}
        for i, t in enumerate(texts)
    ]


def build_screen(progress: dict, attempts: list, question=None, note: str | None = None) -> dict:
    """
    Everything the device draws. attempts: this station's attempts on the open question, newest first.
    tone picks the colour: idle, working, good, check, retake, done, help. say is the text to read aloud.
    """
    total = progress.get("total") or 0
    screen = {
        "done": bool(progress.get("done")), "busy": bool(attempts) and attempts[0].status == "processing",
        "title": f"Question {progress.get('position')} of {total}" if total else (progress.get("homework_title") or ""),
        "question": progress.get("question_text") or "",
        "tone": "idle", "headline": "Your turn",
        "detail": "Work it out, then press Help to check it with me.",
        "ask": "", "hint": "", "note": note or "", "steps": [], "buttons": [],
    }
    if screen["done"]:
        screen.update(tone="done", headline="All done!", detail=f"You finished all {total} questions. Great work.", busy=False)
        return screen

    finished = [a for a in attempts if a.status != "processing"]
    latest = finished[0] if finished else None
    shown = shown_attempt(attempts)
    can_ask = False

    if latest is not None and latest.student_state == "revealed" and question is not None:
        graph = question.expected_solution_graph or []
        steps = [x.get("step") for x in (graph[0].get("steps") if graph else []) if x.get("step")]
        screen.update(
            tone="done", headline="Here's the answer", detail=((question.final_answer or {}).get("text") or "") + (
                "  (An AI worked this out, so please check it.)" if isinstance(question.final_answer, dict) and question.final_answer.get("verified") is False else ""),
            steps=[{"text": s, "mark": "ok"} for s in steps],
        )
    elif shown is not None:
        state, steps = shown.student_state, _steps(shown)
        if state == "solved":
            screen.update(tone="done", headline="You got it!", detail="Every step leads to the answer.", steps=steps)
        elif state == "progressing" and shown.validation_reason_code in _NOTHING_YET:
            screen.update(tone="working", headline="I can't see an answer yet", detail="Write what you know, even a little. Or tap Hint.", steps=steps)
        elif state == "progressing":
            screen.update(tone="good", headline="Looking good", detail="Keep going. Your steps make sense so far.", steps=steps)
        elif state == "revision":
            screen.update(tone="help", headline="Let's look at the answer together", detail=shown.hint_text or "", steps=steps)
        elif state in ("stuck", "misconception") and shown.hint_text and getattr(shown, "hint_level", None) and not shown.counter_question:
            screen.update(tone="check", headline="Let's work it out together", detail="", hint=shown.hint_text, steps=steps)
        elif state == "guardian_required":
            screen.update(tone="help", headline="Let's get a grown-up",
                          detail="This one needs a person. Ask your parent to sit with you.", steps=steps,
                          hint=shown.hint_text or "")
        elif shown.validation_reason_code == "non_answer":   # "I don't know": no praise, a small clue
            screen.update(tone="check", headline="That's okay, let's start together", detail="Not knowing is fine. Here is a small clue.",
                          hint=shown.hint_text or "", steps=steps)
        else:  # stuck, misconception
            can_ask = bool(shown.counter_question) and shown.explanation_outcome is None
            screen.update(
                tone="check", detail="",
                headline=f"Check step {shown.error_step_index + 1}." if shown.error_step_index is not None else "Check your last step.",
                ask=shown.counter_question if can_ask else "", hint=shown.hint_text or "", steps=steps,
            )
        if latest is not shown and not screen["note"]:
            screen["note"] = note_for(latest)
    elif latest is not None:
        screen.update(tone="retake", headline="Let me see that again", detail=note_for(latest))

    revealed = screen["headline"] == "Here's the answer"
    solved = screen["tone"] == "done"
    buttons = []
    if can_ask:
        buttons.append({"label": "Hint", "cmd": "hint", "primary": True})
    if progress.get("can_reveal") and not solved:
        buttons.append({"label": "Answer", "cmd": "reveal", "primary": False})
    if not solved:
        buttons.append({"label": "Check", "cmd": "check", "primary": False})  # handled on the device: look now
    buttons.append({"label": "Next" if solved or revealed else "Skip", "cmd": "next", "primary": solved})
    screen["buttons"] = buttons
    # What the device reads aloud: the question while the child starts, otherwise the guidance itself.
    if screen["tone"] == "idle":
        screen["say"] = screen["question"]
    else:
        hint = f"Hint: {screen['hint']}" if screen["hint"] else ""
        parts = (screen["headline"], screen["ask"] or screen["detail"], hint, screen["note"])
        # Full stops make the voice pause between the parts.
        screen["say"] = " ".join(x if x[-1] in ".!?" else x + "." for x in parts if x)
    return screen


async def _attempts(db, st: PracticeStation) -> list[PracticeAttempt]:
    if not st.active_question_id:
        return []
    return list((await db.execute(
        select(PracticeAttempt)
        .where(PracticeAttempt.station_id == st.id, PracticeAttempt.question_id == st.active_question_id)
        .order_by(PracticeAttempt.attempt_no.desc()).limit(10)
    )).scalars().all())


async def _screen(db, station_id: uuid.UUID, note: str | None = None) -> dict:
    st = await db.get(PracticeStation, station_id)
    progress = await family._progress_view(db, st)
    question = await db.get(PracticeQuestion, st.active_question_id) if st.active_question_id else None
    return build_screen(progress, await _attempts(db, st), question, note)


@router.get("/practice-stations/{station_id}/screen")
async def screen(station_id: uuid.UUID, db: DB, p: StationAny):
    """What the device should show now. Poll it while busy is true (a photo is being graded)."""
    return await _screen(db, station_id)


class TapIn(BaseModel):
    cmd: Literal["hint", "next", "reveal"]


@router.post("/practice-stations/{station_id}/tap")
async def tap(station_id: uuid.UUID, body: TapIn, db: DB, p: StationAny):
    """A button the screen offered was tapped. Returns the next screen; a refusal shows up as its note."""
    note = None
    try:
        if body.cmd == "next":
            await family.station_next(station_id, db, p)
        elif body.cmd == "reveal":
            await family.station_reveal(station_id, db, p)
        else:
            shown = shown_attempt(await _attempts(db, await db.get(PracticeStation, station_id)))
            if shown is None or not shown.counter_question or shown.explanation_outcome is not None:
                raise ACIError("NO_HINT", "No hint needed right now. Keep going!", 409)
            await practice.skip_explanation(shown.id, db, p)
    except ACIError as e:
        note = e.message
    return await _screen(db, station_id, note)


_speech_cache: dict[str, bytes] = {}  # ponytail: per process and unbounded-ish (trimmed at 200); Redis if several workers


class SpeechIn(BaseModel):
    text: str = Field(min_length=1, max_length=600)


@router.post("/practice-stations/{station_id}/speech")
async def speech(station_id: uuid.UUID, body: SpeechIn, p: StationAny, settings: Settings = Depends(get_settings)):
    """
    The text read aloud, as raw audio the ESP32 can play as it arrives: 16-bit little-endian mono PCM at 24 kHz
    (no WAV header). 503 when speech is not configured; the device then just shows the text.
    """
    if not settings.openai_api_key:
        raise ACIError("SPEECH_UNAVAILABLE", "Speech is not configured on this server", 503)
    key = f"{settings.practice_tts_model}|{settings.practice_tts_voice}|{body.text}"
    pcm = _speech_cache.get(key)
    if pcm is None:
        from app import llm_client

        try:
            resp = await llm_client.get_openai_client(settings.openai_api_key, settings=settings).audio.speech.create(
                model=settings.practice_tts_model, voice=settings.practice_tts_voice, input=body.text,
                response_format="pcm", timeout=20,
            )
        except Exception as exc:
            raise ACIError("SPEECH_FAILED", f"Speech failed: {exc}", 502) from exc
        pcm = resp.content
        if len(_speech_cache) >= 200:
            _speech_cache.pop(next(iter(_speech_cache)))
        _speech_cache[key] = pcm
    return Response(content=pcm, media_type="audio/L16; rate=24000; channels=1")
