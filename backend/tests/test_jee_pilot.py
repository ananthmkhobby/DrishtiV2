"""The JEE pilot set: well-formed, and a parent can add it for a child (only for their own child)."""
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import jee_pilot
from app.models.session import Session
from app.config import Settings, get_settings
from app.main import app
from tests.test_town import fam


@pytest.fixture(autouse=True)
def real_auth():
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, skip_auth=False)
    yield
    app.dependency_overrides.pop(get_settings, None)


def test_the_set_is_complete_and_every_question_can_be_marked():
    assert set(jee_pilot.PILOT) == set(jee_pilot.SUBJECTS)
    for subject, qs in jee_pilot.PILOT.items():
        assert len(qs) == 10
        assert {q["difficulty"] for q in qs} == {"easy", "medium", "hard"}
        for q in qs:
            assert q["final_answer"] and q["solution_steps"] and q["common_mistakes"], (subject, q["text"])
        assert len({q["text"] for q in qs}) == 10


async def test_a_parent_adds_the_set_for_one_child(client: AsyncClient, db: AsyncSession):
    f = await fam(client, db, "Aarav")
    r = await client.post("/v1/homework/jee-pilot", headers=f.G, json={"child_id": f.cid, "subjects": ["maths", "physics"]})
    assert r.status_code == 201, r.text
    assert [a["title"] for a in r.json()["added"]] == ["JEE pilot: Maths", "JEE pilot: Physics"]
    assert all(a["questions"] == 10 for a in r.json()["added"])
    rows = (await db.execute(select(Session).where(Session.child_id == uuid.UUID(f.cid)))).scalars().all()
    assert sorted(s.subject for s in rows) == ["Maths", "Physics"]


async def test_another_familys_child_is_not_found(client: AsyncClient, db: AsyncSession):
    a, b = await fam(client, db, "Aarav"), await fam(client, db, "Diya")
    r = await client.post("/v1/homework/jee-pilot", headers=a.G, json={"child_id": b.cid})
    assert r.status_code in (403, 404)
