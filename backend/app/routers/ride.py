"""
Ride fares: a maths question before a metro or auto ride (see app/services/fare_service.py).

  POST /kid/children/{id}/ride/fare    {"kind": "metro" | "auto", "to": "Lake Road"}: the fare question for that ride (or null when today's are used up)
The question is answered, hinted and skipped through the Market Day endpoints, like every other order. A ride never waits on it.
Needs the parent's consent, like the rest of the neighbourhood.
"""
import uuid

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app import ratelimit
from app.dependencies import DB, AnyPrincipal
from app.routers.adventure import _kid
from app.services import fare_service

router = APIRouter(tags=["Ride fares"])


class FareIn(BaseModel):
    kind: str = Field(min_length=1, max_length=8)
    to: str = Field(min_length=1, max_length=20)


@router.post("/kid/children/{child_id}/ride/fare")
async def post_fare(child_id: uuid.UUID, body: FareIn, db: DB, p: AnyPrincipal):
    child = await _kid(db, child_id, p)
    await ratelimit.enforce(f"ride:{child_id}", 60, 60, "Slow down a little. Take a breath and try again.")
    return await fare_service.fare(db, child, body.kind, body.to)
