"""
Buddy Challenge: two buddies learn half a concept each and challenge each other (see app/services/duel_service.py).

  GET  /kid/children/{id}/duel            the challenge (if any): what step you are on, your card, the question you were sent
  POST /kid/children/{id}/duel/start      {"buddy_id": ..., "concept": ...}: invite a buddy and pick the concept
  POST /kid/children/{id}/duel/join       the invited buddy says yes
  POST /kid/children/{id}/duel/ready      you have read your card
  POST /kid/children/{id}/duel/send       {"level", "pick", "story", "cheer"}: send your buddy a challenge (small picks only, never text)
  POST /kid/children/{id}/duel/cancel     either child stops it
The question you were sent is answered, hinted and skipped through the Market Day endpoints, like a Race checkpoint.
Needs the parent's consent, a buddy the parents paired, and classmates switched on.
"""
import uuid

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from app import ratelimit
from app.dependencies import DB, AnyPrincipal
from app.routers.adventure import _kid
from app.services import duel_service

router = APIRouter(tags=["Buddy Challenge"])


class StartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    buddy_id: uuid.UUID
    concept: str


class SendIn(BaseModel):
    model_config = ConfigDict(extra="forbid")  # picks only: a field that is not on the menu is refused
    level: int
    pick: int
    story: int
    cheer: int = 0


async def _limit(child_id: uuid.UUID) -> None:
    await ratelimit.enforce(f"duel:{child_id}", 90, 60, "Slow down a little. Take a breath and try again.")


@router.get("/kid/children/{child_id}/duel")
async def get_duel(child_id: uuid.UUID, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await duel_service.state(db, child)


@router.post("/kid/children/{child_id}/duel/start")
async def start_duel(child_id: uuid.UUID, body: StartIn, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await duel_service.start(db, child, body.buddy_id, body.concept)


@router.post("/kid/children/{child_id}/duel/join")
async def join_duel(child_id: uuid.UUID, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await duel_service.join(db, child)


@router.post("/kid/children/{child_id}/duel/ready")
async def ready_duel(child_id: uuid.UUID, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await duel_service.ready(db, child)


@router.post("/kid/children/{child_id}/duel/send")
async def send_duel(child_id: uuid.UUID, body: SendIn, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await duel_service.send(db, child, body.model_dump())


@router.post("/kid/children/{child_id}/duel/cancel")
async def cancel_duel(child_id: uuid.UUID, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    return await duel_service.cancel(db, child)
