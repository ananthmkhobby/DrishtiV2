"""
Buddy Race: a car two buddies drive together (see app/services/race_service.py).

  GET  /kid/children/{id}/race            the race (if any): clock, how far the car got, your next customer, what is waiting for your buddy
  POST /kid/children/{id}/race/start      {"buddy_id": ...}: invite a buddy to a race
  POST /kid/children/{id}/race/join       the invited buddy joins: the clock starts
  POST /kid/children/{id}/race/cancel     either child stops a waiting or running race
The customers are answered, hinted and skipped through the Market Day endpoints: they are the same orders.
Needs the parent's consent, a buddy the parents paired, and classmates switched on.
"""
import uuid

from fastapi import APIRouter
from pydantic import BaseModel

from app import ratelimit
from app.dependencies import DB, AnyPrincipal
from app.routers.adventure import _kid
from app.services import race_service

router = APIRouter(tags=["Buddy Race"])


class StartIn(BaseModel):
    buddy_id: uuid.UUID


async def _limit(child_id: uuid.UUID) -> None:
    await ratelimit.enforce(f"race:{child_id}", 90, 60, "Slow down a little. Take a breath and try again.")


@router.get("/kid/children/{child_id}/race")
async def get_race(child_id: uuid.UUID, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await race_service.state(db, child)


@router.post("/kid/children/{child_id}/race/start")
async def start_race(child_id: uuid.UUID, body: StartIn, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await race_service.start(db, child, body.buddy_id)


@router.post("/kid/children/{child_id}/race/join")
async def join_race(child_id: uuid.UUID, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await race_service.join(db, child)


@router.post("/kid/children/{child_id}/race/cancel")
async def cancel_race(child_id: uuid.UUID, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    return await race_service.cancel(db, child)
