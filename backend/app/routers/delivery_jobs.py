"""
Delivery jobs: orders that arrive as a notification, are collected at one place and handed over at another (see app/jobs).

  GET  /kid/children/{id}/jobs                       the current offer or job (where to, what stage, the question once there), and today's count
  POST /kid/children/{id}/jobs/quest                 today's Street Quest: a story mystery over four places (offered like an order, one a day)
  POST /kid/children/{id}/jobs/offer                 a new order arrives (or the open one is returned)
  POST /kid/children/{id}/jobs/{job}/accept          take it
  POST /kid/children/{id}/jobs/{job}/decline         leave it: no penalty
  POST /kid/children/{id}/jobs/{job}/reach           {"stage": 0}: "I am at this stage's place", which unlocks its question
  POST /kid/children/{id}/jobs/{job}/event           {"stage": 1, "choice": 0}: what to do about something that happens on the way
  POST /kid/children/{id}/jobs/{job}/abandon         give the job up: no penalty
A stage's question is answered, hinted and skipped through the Market Day endpoints: they are the same questions.
"""
import uuid

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app import ratelimit
from app.config import get_settings
from app.dependencies import DB, AnyPrincipal
from app.jobs import engine
from app.routers.adventure import _kid

router = APIRouter(tags=["Delivery jobs"])


class ReachIn(BaseModel):
    stage: int = Field(ge=0, le=9)


class EventIn(BaseModel):
    stage: int = Field(ge=0, le=9)
    choice: int = Field(ge=0, le=9)


async def _limit(child_id: uuid.UUID) -> None:
    await ratelimit.enforce(f"jobs:{child_id}", 120, 60, "Slow down a little. Take a breath and try again.")


@router.get("/kid/children/{child_id}/jobs")
async def get_jobs(child_id: uuid.UUID, db: DB, p: AnyPrincipal):
    return await engine.state(db, await _kid(db, child_id, p))


@router.post("/kid/children/{child_id}/jobs/offer")
async def post_offer(child_id: uuid.UUID, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await engine.offer(db, child)


@router.post("/kid/children/{child_id}/jobs/quest")
async def post_quest(child_id: uuid.UUID, db: DB, p: AnyPrincipal):
    """Today's Street Quest: a short mystery told across four places, offered like an order. One a day."""
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    from app import llm_client

    return await engine.start_quest(db, child, llm_client.effective_chat_api_key(get_settings()))


@router.post("/kid/children/{child_id}/jobs/{job_id}/accept")
async def post_accept(child_id: uuid.UUID, job_id: uuid.UUID, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await engine.accept(db, child, job_id)


@router.post("/kid/children/{child_id}/jobs/{job_id}/decline")
async def post_decline(child_id: uuid.UUID, job_id: uuid.UUID, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await engine.decline(db, child, job_id)


@router.post("/kid/children/{child_id}/jobs/{job_id}/reach")
async def post_reach(child_id: uuid.UUID, job_id: uuid.UUID, body: ReachIn, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await engine.reach(db, child, job_id, body.stage)


@router.post("/kid/children/{child_id}/jobs/{job_id}/event")
async def post_event(child_id: uuid.UUID, job_id: uuid.UUID, body: EventIn, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await engine.answer_event(db, child, job_id, body.stage, body.choice)


@router.post("/kid/children/{child_id}/jobs/{job_id}/abandon")
async def post_abandon(child_id: uuid.UUID, job_id: uuid.UUID, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await engine.abandon(db, child, job_id)
