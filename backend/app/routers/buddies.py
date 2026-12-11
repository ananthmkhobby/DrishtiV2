"""
Buddies on Neighbourhood Lane (see app/services/buddy_service.py). Pairing is done by two grown-ups, never by a child.

  POST   /children/{id}/buddy-invites        parent: a 6-character code for this child, valid 24 hours, one use
  POST   /buddy-invites/accept               parent: {"code": "...", "child_id": "..."}: pair that code's child with this one
  GET    /children/{id}/buddies              parent: this child's buddies (avatar and made-up nickname) and any open code
  DELETE /buddies/{buddy_id}                 parent: end a pair (either family can)
  GET    /kid/children/{id}/buddies          child: who their buddies are and whether they are on the street now
"""
import uuid

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.dependencies import DB, AnyPrincipal, CurrentGuardian
from app.routers.adventure import _kid
from app.routers.family import _child_for
from app.services import buddy_service

router = APIRouter(tags=["Buddies"])


class AcceptIn(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    child_id: uuid.UUID


@router.post("/children/{child_id}/buddy-invites", status_code=201)
async def make_invite(child_id: uuid.UUID, db: DB, p: AnyPrincipal, _: CurrentGuardian):
    return await buddy_service.create_invite(db, await _child_for(db, child_id, p))


@router.post("/buddy-invites/accept", status_code=201)
async def accept_invite(body: AcceptIn, db: DB, p: AnyPrincipal, tid: CurrentGuardian):
    return await buddy_service.accept(db, tid, await _child_for(db, body.child_id, p), body.code)


@router.get("/children/{child_id}/buddies")
async def parent_buddies(child_id: uuid.UUID, db: DB, p: AnyPrincipal, _: CurrentGuardian):
    return await buddy_service.list_for_parent(db, await _child_for(db, child_id, p))


@router.delete("/buddies/{buddy_id}", status_code=204)
async def end_buddy(buddy_id: uuid.UUID, db: DB, tid: CurrentGuardian):
    await buddy_service.end(db, tid, buddy_id)


@router.get("/kid/children/{child_id}/buddies")
async def kid_buddies(child_id: uuid.UUID, db: DB, p: AnyPrincipal):
    return {"buddies": await buddy_service.list_for_kid(db, await _kid(db, child_id, p))}
