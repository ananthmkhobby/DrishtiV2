"""Real-auth (SKIP_AUTH off) login, tablet pairing and ownership checks."""
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.main import app
from app.models.practice_attempt import PracticeAttempt
from app.models.practice_question import PracticeQuestion
from app.models.practice_station import PracticeStation
from app.models.session import Session
from app.models.teacher import Teacher
from app.security import create_station_token, create_guardian_token, hash_password

V1 = "/v1"


@pytest.fixture(autouse=True)
def real_auth():
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, skip_auth=False)
    yield
    app.dependency_overrides.pop(get_settings, None)


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _world(db: AsyncSession):
    """Guardian A's homework with an approved + a draft question, two stations, one attempt each."""
    a, b = uuid.uuid4(), uuid.uuid4()
    for t in (a, b):  # tokens only count for accounts that exist
        db.add(Teacher(id=t, name="T", email=f"{t.hex[:12]}@example.com", password_hash="x", is_active=True))
    session = Session(teacher_id=a, status="active")
    db.add(session)
    await db.flush()
    approved = PracticeQuestion(
        session_id=session.id, text="2+2?", status="approved",
        expected_solution_graph=[{"label": "x", "steps": []}], final_answer={"text": "4"},
        known_misconceptions=[{"code": "m"}],
    )
    draft = PracticeQuestion(session_id=session.id, text="draft", status="pending_review")
    s1 = PracticeStation(session_id=session.id, label="Desk 1", teacher_note="private")
    s2 = PracticeStation(session_id=session.id, label="Desk 2")
    db.add_all([approved, draft, s1, s2])
    await db.flush()
    att1 = PracticeAttempt(question_id=approved.id, session_id=session.id, station_id=s1.id, status="complete")
    att2 = PracticeAttempt(question_id=approved.id, session_id=session.id, station_id=s2.id, status="complete")
    db.add_all([att1, att2])
    await db.commit()
    return dict(a=a, b=b, session=session, approved=approved, s1=s1, s2=s2, att1=att1, att2=att2)


@pytest.mark.asyncio
async def test_missing_token_is_401(client: AsyncClient, db: AsyncSession):
    w = await _world(db)
    r = await client.get(f"{V1}/practice-attempts/{w['att1'].id}")
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_other_guardian_cannot_reach_the_childs_work(client: AsyncClient, db: AsyncSession):
    w = await _world(db)
    other = auth(create_guardian_token(w["b"]))
    for method, path in (
        ("get", f"/practice-attempts/{w['att1'].id}"),
        ("post", f"/practice-attempts/{w['att1'].id}/skip-explanation"),
        ("get", f"/practice-stations/{w['s1'].id}/progress"),
        ("post", f"/practice-stations/{w['s1'].id}/next"),
        ("post", f"/practice-stations/{w['s1'].id}/reveal"),
    ):
        r = await getattr(client, method)(V1 + path, headers=other)
        assert r.status_code == 404, path


@pytest.mark.asyncio
async def test_login(client: AsyncClient, db: AsyncSession):
    t = Teacher(name="T", email="t@example.com", password_hash=hash_password("correct horse"))
    db.add(t)
    await db.commit()
    ok = await client.post(f"{V1}/auth/login", json={"email": "T@Example.com", "password": "correct horse"})
    assert ok.status_code == 200 and ok.json()["access_token"]
    for body in (
        {"email": "t@example.com", "password": "wrong"},
        {"email": "nobody@example.com", "password": "correct horse"},
    ):
        assert (await client.post(f"{V1}/auth/login", json=body)).status_code == 401


@pytest.mark.asyncio
async def test_station_token_scope(client: AsyncClient, db: AsyncSession):
    w = await _world(db)
    tablet = auth(create_station_token(w["s1"].id, w["session"].id))

    own = await client.get(f"{V1}/practice-stations/{w['s1'].id}/progress", headers=tablet)
    assert own.status_code == 200
    assert "final_answer" not in own.text and "teacher_note" not in own.text  # no answer key, no guardian note
    att = await client.get(f"{V1}/practice-attempts/{w['att1'].id}", headers=tablet)
    assert att.status_code == 200
    assert att.json()["image_path"] in (None, "stored")  # never a server path

    # sibling station / attempt hidden
    assert (await client.get(f"{V1}/practice-stations/{w['s2'].id}/progress", headers=tablet)).status_code == 404
    assert (await client.get(f"{V1}/practice-attempts/{w['att2'].id}", headers=tablet)).status_code == 404

    # guardian-only surface is closed to a station token
    assert (await client.get(f"{V1}/homework", headers=tablet)).status_code == 403
    assert (await client.get(f"{V1}/children", headers=tablet)).status_code == 403


@pytest.mark.asyncio
async def test_station_token_for_other_session_is_rejected(client: AsyncClient, db: AsyncSession):
    w = await _world(db)
    forged = auth(create_station_token(w["s1"].id, uuid.uuid4()))  # wrong session claim
    assert (await client.get(f"{V1}/practice-stations/{w['s1'].id}/progress", headers=forged)).status_code == 404
