"""
Street Showdown: a live round a whole school plays together (see app/services/showdown_service.py).

  GET  /kid/children/{id}/showdown          the round (if any), the clock, the team bar, your own progress and the next customer
  POST /kid/children/{id}/showdown/start    start a round for the school, or join the one that is running
  POST /kid/children/{id}/showdown/join     join the running round
The customers are answered, hinted and skipped through the Market Day endpoints: they are the same orders.
Needs the parent's consent and classmates switched on, like the street's other shared parts.
"""
import uuid

from fastapi import APIRouter

from app import ratelimit
from app.dependencies import DB, AnyPrincipal
from app.routers.adventure import _kid
from app.services import showdown_service

router = APIRouter(tags=["Street Showdown"])


async def _limit(child_id: uuid.UUID) -> None:
    await ratelimit.enforce(f"showdown:{child_id}", 90, 60, "Slow down a little. Take a breath and try again.")


@router.get("/kid/children/{child_id}/showdown")
async def get_showdown(child_id: uuid.UUID, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await showdown_service.state(db, child)


@router.post("/kid/children/{child_id}/showdown/start")
async def post_start(child_id: uuid.UUID, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await showdown_service.start(db, child)


@router.post("/kid/children/{child_id}/showdown/join")
async def post_join(child_id: uuid.UUID, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await showdown_service.join(db, child)
