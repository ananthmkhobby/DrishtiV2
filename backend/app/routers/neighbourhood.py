"""
The neighbourhood: a street of pretend friends (see app/services/friends_service.py).

  GET  /kid/children/{id}/neighbourhood                      the street, the friends, how many chats are left today
  GET  /kid/children/{id}/neighbourhood/{friend}/scene       "listen in": a short scene to watch while still invisible
  POST /kid/children/{id}/neighbourhood/{friend}/start       {"mode": "ask" | "help"}: ask a senior, or help a junior
  POST /kid/children/{id}/neighbourhood/chat/{chat}/say      the child's turn, typed or spoken
  POST /kid/children/{id}/neighbourhood/chat/{chat}/finish   finish: stars for explaining, and the skill moves on
Needs the parent's consent, like the daily adventure.
"""
import uuid

from fastapi import APIRouter, File, Form, UploadFile
from pydantic import BaseModel, Field

from app.config import get_settings
from app.dependencies import DB, AnyPrincipal
from app.exceptions import ACIError
from app.routers.adventure import _AUDIO_EXT, _AUDIO_TYPES, _kid
from app.services import adventure_service, friends_cast, friends_service, personalise, practice_service
from app.uploads import read_audio

router = APIRouter(tags=["Neighbourhood"])


class StartIn(BaseModel):
    mode: str = Field(min_length=1, max_length=6)


@router.get("/kid/children/{child_id}/neighbourhood")
async def get_world(child_id: uuid.UUID, db: DB, p: AnyPrincipal):
    return await friends_service.world(db, await _kid(db, child_id, p))


@router.get("/kid/children/{child_id}/neighbourhood/{friend_id}/scene")
async def get_scene(child_id: uuid.UUID, friend_id: str, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    friend = friends_cast.BY_ID.get(friend_id)
    if friend is None:
        raise ACIError("FRIEND_NOT_FOUND", "I couldn't find that friend on this street.", 404)
    on = adventure_service.today()
    from app import llm_client

    return await friends_service.scene_for(db, friend, on, llm_client.effective_chat_api_key(get_settings()), personalise.flavour_for(child.interests, on.toordinal() + len(friend.id)))


@router.post("/kid/children/{child_id}/neighbourhood/{friend_id}/start")
async def start(child_id: uuid.UUID, friend_id: str, body: StartIn, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    from app import llm_client

    return await friends_service.start_chat(db, child, friend_id, body.mode, llm_client.effective_chat_api_key(get_settings()))


@router.post("/kid/children/{child_id}/neighbourhood/chat/{chat_id}/say")
async def say(child_id: uuid.UUID, chat_id: uuid.UUID, db: DB, p: AnyPrincipal, text: str = Form(""), audio: UploadFile | None = File(None)):
    child = await _kid(db, child_id, p)
    settings = get_settings()
    heard = text
    if audio is not None:
        kind = (audio.content_type or "").split(";")[0].strip().lower()
        if kind not in _AUDIO_TYPES:
            raise ACIError("INVALID_AUDIO_TYPE", "Unsupported audio format", 400)
        heard = (await practice_service.transcribe_tutor_audio(await read_audio(audio), f"say.{_AUDIO_EXT[kind]}", settings)).strip()
        if not heard:
            raise ACIError("NO_SPEECH", "I didn't catch that. Try saying it again?", 422)
    from app import llm_client

    out = await friends_service.say(db, child, chat_id, heard, llm_client.effective_chat_api_key(settings))
    return {**out, "heard": heard if audio is not None else None}


@router.post("/kid/children/{child_id}/neighbourhood/chat/{chat_id}/finish")
async def finish(child_id: uuid.UUID, chat_id: uuid.UUID, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    from app import llm_client

    return await friends_service.finish(db, child, chat_id, llm_client.effective_chat_api_key(get_settings()))
