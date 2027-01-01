"""
The daily adventure (kid side) and the family's growth and privacy controls (parent side).

Kid (a linked tablet or the parent):
  GET  /kid/children/{id}/adventure                today's plan (made on first open from what the child has shown)
  GET  /kid/children/{id}/adventure/{item}         one activity (made once, shared, safety-checked)
  POST /kid/children/{id}/adventure/{item}/answer  one step: typed text, or a spoken answer
  POST /kid/children/{id}/adventure/{item}/finish  finish an activity: stars, and the skill moves on
  POST /kid/children/{id}/adventure/mood           the feelings check-in
  POST /kid/children/{id}/adventure/more           one more explore / brain-teaser / kindness activity (capped)

Parent:
  GET    /children/{id}/growth     skills by strand, streak, how they have been feeling, notes worth a look
  POST   /children/{id}/consent    {"agree": true|false}: record or withdraw the parent's yes
  GET    /children/{id}/export     everything held about the child, as JSON
  DELETE /children/{id}/data       erase what has been learned about the child (the profile stays)
  POST   /family/privacy/purge-photos   delete homework photos older than the retention period now
"""
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, File, Form, UploadFile
from pydantic import BaseModel, Field

from app.config import get_settings
from app.dependencies import DB, AnyPrincipal, CurrentGuardian
from app.exceptions import ACIError
from app.models.child import Child
from app.routers.family import _child_for
from app.services import adventure_service, privacy_service, practice_service, skills
from app.services.misconception_library import parse_grade
from app.uploads import read_audio

router = APIRouter(tags=["Adventure"])

_AUDIO_TYPES = {"audio/webm", "audio/ogg", "audio/mp4", "audio/wav", "audio/mpeg", "audio/x-m4a", "audio/m4a"}
_AUDIO_EXT = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "m4a", "audio/x-m4a": "m4a", "audio/m4a": "m4a", "audio/wav": "wav", "audio/mpeg": "mp3"}


def _consented(child: Child) -> Child:
    if child.consent_at is None:
        raise ACIError("CONSENT_REQUIRED", "A parent needs to say yes to your learning profile first. Ask a grown-up to open the Parent page.", 403)
    return child


async def _kid(db, child_id: uuid.UUID, p) -> Child:
    return _consented(await _child_for(db, child_id, p))


class MoodIn(BaseModel):
    mood: str = Field(min_length=1, max_length=20)


class MoreIn(BaseModel):
    type: str = Field(min_length=1, max_length=20)


class ConsentIn(BaseModel):
    agree: bool


@router.get("/kid/children/{child_id}/adventure")
async def get_adventure(child_id: uuid.UUID, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    plan = await adventure_service.build_plan(db, child)
    return await adventure_service.plan_view(db, child, plan)


@router.get("/kid/children/{child_id}/adventure/{item_id}")
async def get_activity(child_id: uuid.UUID, item_id: str, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    plan = await adventure_service.build_plan(db, child)
    _, item = adventure_service._find(plan, item_id)
    if item["type"] == "feeling":
        return {"id": item["id"], "type": "feeling", "title": adventure_service.TYPE_TITLES["feeling"], "moods": list(adventure_service.MOODS), "status": item["status"], "mood": plan.mood}
    band = skills.band_for(parse_grade(child.grade))
    from app import llm_client

    act = await adventure_service.activity_for(db, item, band, llm_client.effective_chat_api_key(get_settings()))
    return adventure_service.activity_view(item, act)


@router.post("/kid/children/{child_id}/adventure/mood")
async def post_mood(child_id: uuid.UUID, body: MoodIn, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    plan = await adventure_service.build_plan(db, child)
    return await adventure_service.set_mood(db, child, plan, body.mood)


@router.post("/kid/children/{child_id}/adventure/more")
async def post_more(child_id: uuid.UUID, body: MoreIn, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    plan = await adventure_service.build_plan(db, child)
    return await adventure_service.add_extra(db, child, plan, body.type)


@router.post("/kid/children/{child_id}/adventure/{item_id}/answer")
async def post_answer(
    child_id: uuid.UUID, item_id: str, db: DB, p: AnyPrincipal,
    step: int = Form(...), text: str = Form(""), audio: UploadFile | None = File(None),
):
    child = await _kid(db, child_id, p)
    plan = await adventure_service.build_plan(db, child)
    settings = get_settings()
    heard = text
    if audio is not None:
        kind = (audio.content_type or "").split(";")[0].strip().lower()
        if kind not in _AUDIO_TYPES:
            raise ACIError("INVALID_AUDIO_TYPE", "Unsupported audio format", 400)
        heard = (await practice_service.transcribe_tutor_audio(await read_audio(audio), f"answer.{_AUDIO_EXT[kind]}", settings)).strip()
        if not heard:
            raise ACIError("NO_SPEECH", "I didn't catch that. Try saying it again?", 422)
    from app import llm_client

    out = await adventure_service.answer_step(db, child, plan, item_id, step, heard[:1000], llm_client.effective_chat_api_key(settings))
    return {**out, "heard": heard if audio is not None else None}


@router.post("/kid/children/{child_id}/adventure/{item_id}/finish")
async def post_finish(child_id: uuid.UUID, item_id: str, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    plan = await adventure_service.build_plan(db, child)
    from app import llm_client

    return await adventure_service.complete_item(db, child, plan, item_id, llm_client.effective_chat_api_key(get_settings()))


# ─── parent ──────────────────────────────────────────────────────────────────

@router.get("/children/{child_id}/growth")
async def get_growth(child_id: uuid.UUID, db: DB, p: AnyPrincipal, _: CurrentGuardian):
    child = await _child_for(db, child_id, p)
    return await adventure_service.growth_view(db, child)


@router.post("/children/{child_id}/consent")
async def set_consent(child_id: uuid.UUID, body: ConsentIn, db: DB, p: AnyPrincipal, _: CurrentGuardian):
    child = await _child_for(db, child_id, p)
    if body.agree:
        child.consent_at, child.consent_version = datetime.now(timezone.utc), privacy_service.CONSENT_VERSION
    else:
        child.consent_at, child.consent_version = None, None
    await db.commit()
    return {"consented": body.agree, "version": child.consent_version}


@router.get("/children/{child_id}/export")
async def export_child(child_id: uuid.UUID, db: DB, p: AnyPrincipal, _: CurrentGuardian):
    child = await _child_for(db, child_id, p)
    return await privacy_service.export_child(db, child)


@router.delete("/children/{child_id}/data")
async def erase_child(child_id: uuid.UUID, db: DB, p: AnyPrincipal, _: CurrentGuardian):
    child = await _child_for(db, child_id, p)
    return await privacy_service.erase_child_data(db, child)


@router.post("/family/privacy/purge-photos")
async def purge_photos(db: DB, _: CurrentGuardian):
    days = get_settings().photo_retention_days
    return {"retention_days": days, "deleted": await privacy_service.purge_old_photos(db, days)}
