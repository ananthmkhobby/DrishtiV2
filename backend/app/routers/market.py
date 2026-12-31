"""
Market Day: a stall on the lane where customers bring maths orders (see app/services/market_service.py).

  GET  /kid/children/{id}/market                         today's order, progress, the stall's level and the school's street-fair meter
  POST /kid/children/{id}/market/order/{order}/answer    {"answer": "24"}
  POST /kid/children/{id}/market/order/{order}/hint      the next hint (the third shows the way through)
  POST /kid/children/{id}/market/order/{order}/shown     "the screen is showing it": starts the clock for how long the child takes
  POST /kid/children/{id}/market/order/{order}/skip      no penalty
Needs the parent's consent, like the rest of the neighbourhood.
"""
import uuid

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app import ratelimit
from app.dependencies import DB, AnyPrincipal
from app.routers.adventure import _kid
from app.services import market_service

router = APIRouter(tags=["Market Day"])


class AnswerIn(BaseModel):
    answer: str = Field(min_length=1, max_length=24)


async def _limit(child_id: uuid.UUID) -> None:
    await ratelimit.enforce(f"market:{child_id}", 90, 60, "Slow down a little. Take a breath and try again.")


@router.get("/kid/children/{child_id}/market")
async def get_market(child_id: uuid.UUID, db: DB, p: AnyPrincipal):
    return await market_service.state(db, await _kid(db, child_id, p))


@router.post("/kid/children/{child_id}/market/order/{order_id}/answer")
async def post_answer(child_id: uuid.UUID, order_id: uuid.UUID, body: AnswerIn, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await market_service.answer(db, child, order_id, body.answer)


@router.post("/kid/children/{child_id}/market/order/{order_id}/hint")
async def post_hint(child_id: uuid.UUID, order_id: uuid.UUID, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await market_service.hint(db, child, order_id)


@router.post("/kid/children/{child_id}/market/order/{order_id}/shown")
async def post_shown(child_id: uuid.UUID, order_id: uuid.UUID, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await market_service.shown(db, child, order_id)


@router.post("/kid/children/{child_id}/market/order/{order_id}/skip")
async def post_skip(child_id: uuid.UUID, order_id: uuid.UUID, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await _limit(child_id)
    return await market_service.skip(db, child, order_id)
