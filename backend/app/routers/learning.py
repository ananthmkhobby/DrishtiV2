"""
How a child is learning, for their parent: plain sentences about what is going well, what is being built, and how they like to learn.

  GET /children/{id}/learning        needs the parent's sign-in (a child's tablet cannot read it)
"""
import uuid

from fastapi import APIRouter

from app.dependencies import DB, AnyPrincipal, CurrentGuardian
from app.learner import insights
from app.routers.family import _child_for

router = APIRouter(tags=["Learning"])


@router.get("/children/{child_id}/learning")
async def get_learning(child_id: uuid.UUID, db: DB, p: AnyPrincipal, _: CurrentGuardian):
    return await insights.view(db, await _child_for(db, child_id, p))
