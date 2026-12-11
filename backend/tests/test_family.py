"""Home flow: a guardian sets homework or a concept, a linked tablet lets a child start, progress is tracked."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.main import app
from app.models.practice_attempt import PracticeAttempt
from app.models.practice_station import PracticeStation
from app.models.teacher import Teacher
from app.security import create_device_token, create_guardian_token, hash_password

V1 = "/v1"


@pytest.fixture(autouse=True)
def real_auth():
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, skip_auth=False)
    yield
    app.dependency_overrides.pop(get_settings, None)


def H(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _parent(db: AsyncSession, email: str | None = None) -> Teacher:
    # The test DB is shared across tests (commits persist), so emails must be unique.
    email = email or f"{uuid.uuid4().hex[:8]}@example.com"
    t = Teacher(name="Mum", email=email, password_hash=hash_password("pw-long-enough"), is_active=True)
    db.add(t)
    await db.commit()
    return t


HW = {
    "title": "Maths p.12", "subject": "Maths", "grade": "5", "due_on": "2026-11-10",
    "questions": [
        {"text": "12 + 15 = ?", "solution_steps": ["12 + 15", "27"], "final_answer": "27",
         "common_mistakes": ["Forgets to carry"]},
        {"text": "20 - 8 = ?", "final_answer": "12"},
    ],
}


async def _setup(client, db, pin=None):
    mum = await _parent(db)
    P = H(create_guardian_token(mum.id))
    kid = (await client.post(f"{V1}/children", headers=P, json={"name": "Asha", "grade": "5", "pin": pin})).json()
    hw = (await client.post(f"{V1}/homework", headers=P, json={**HW, "child_id": kid["id"]})).json()
    return mum, P, kid, hw


@pytest.mark.asyncio
async def test_link_code_flow(client: AsyncClient, db: AsyncSession):
    mum = await _parent(db)
    P = H(create_guardian_token(mum.id))
    code = (await client.post(f"{V1}/family/link-code", headers=P)).json()["code"]
    assert len(code) == 8
    assert (await client.post(f"{V1}/auth/link", json={"code": "WRONGCODE"})).status_code == 401
    ok = await client.post(f"{V1}/auth/link", json={"code": code.lower()})
    assert ok.status_code == 200
    assert (await client.post(f"{V1}/auth/link", json={"code": code})).status_code == 401  # single use

    # the device token can list this family's children but not touch parent routes
    D = H(ok.json()["access_token"])
    await client.post(f"{V1}/children", headers=P, json={"name": "Ben"})
    assert [c["name"] for c in (await client.get(f"{V1}/children", headers=D)).json()] == ["Ben"]
    assert (await client.post(f"{V1}/children", headers=D, json={"name": "X"})).status_code == 403
    assert (await client.post(f"{V1}/family/link-code", headers=D)).status_code == 403
    assert (await client.post(f"{V1}/homework", headers=D, json=HW)).status_code == 403


@pytest.mark.asyncio
async def test_expired_link_code(client: AsyncClient, db: AsyncSession):
    mum = await _parent(db)
    P = H(create_guardian_token(mum.id))
    code = (await client.post(f"{V1}/family/link-code", headers=P)).json()["code"]
    mum.link_code_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    await db.commit()
    assert (await client.post(f"{V1}/auth/link", json={"code": code})).status_code == 401


@pytest.mark.asyncio
async def test_homework_to_solved_flow(client: AsyncClient, db: AsyncSession):
    mum, P, kid, hw = await _setup(client, db)
    D = H(create_device_token(mum.id))

    listing = (await client.get(f"{V1}/kid/children/{kid['id']}/homework", headers=D)).json()["homework"]
    assert [(h["title"], h["total"], h["solved"], h["status"]) for h in listing] == [("Maths p.12", 2, 0, "new")]

    start = await client.post(
        f"{V1}/kid/children/{kid['id']}/homework/{hw['homework_id']}/start", headers=D, json={}
    )
    assert start.status_code == 200 and start.json()["done"] is False
    S = H(start.json()["access_token"])
    sid = start.json()["station_id"]

    prog = (await client.get(f"{V1}/practice-stations/{sid}/progress", headers=S)).json()
    assert prog["question_text"] == "12 + 15 = ?" and prog["position"] == 1 and prog["total"] == 2

    # kid solves question 1 -> next moves on; solving 2 -> done
    st = await db.get(PracticeStation, uuid.UUID(sid))
    q1 = uuid.UUID(prog["question_id"])
    db.add(PracticeAttempt(question_id=q1, session_id=st.session_id, station_id=st.id, status="complete",
                           student_state="solved"))
    await db.commit()
    nxt = (await client.post(f"{V1}/practice-stations/{sid}/next", headers=S)).json()
    assert nxt["question_text"] == "20 - 8 = ?" and nxt["solved"] == 1 and nxt["done"] is False
    db.add(PracticeAttempt(question_id=uuid.UUID(nxt["question_id"]), session_id=st.session_id,
                           station_id=st.id, status="complete", student_state="solved"))
    await db.commit()
    fin = (await client.post(f"{V1}/practice-stations/{sid}/next", headers=S)).json()
    assert fin["done"] is True and fin["solved"] == 2

    # parent sees it
    pr = (await client.get(f"{V1}/children/{kid['id']}/progress", headers=P)).json()
    assert pr["homework"][0]["status"] == "done"
    assert [q["solved"] for q in pr["homework"][0]["questions"]] == [True, True]
    hl = (await client.get(f"{V1}/homework", headers=P)).json()["homework"][0]
    assert hl["children"][0]["status"] == "done"


@pytest.mark.asyncio
async def test_question_content_from_guardian(client: AsyncClient, db: AsyncSession):
    from app.models.practice_question import PracticeQuestion
    mum, P, kid, hw = await _setup(client, db)
    qs = (await db.execute(select(PracticeQuestion).where(
        PracticeQuestion.session_id == uuid.UUID(hw["homework_id"])).order_by(PracticeQuestion.created_at))).scalars().all()
    assert all(q.status == "approved" and q.source == "guardian" for q in qs)
    assert qs[0].final_answer == {"text": "27"}
    assert [s["step"] for s in qs[0].expected_solution_graph[0]["steps"]] == ["12 + 15", "27"]
    assert qs[0].known_misconceptions[0]["description"] == "Forgets to carry"


@pytest.mark.asyncio
async def test_pin_and_lockout(client: AsyncClient, db: AsyncSession):
    mum, P, kid, hw = await _setup(client, db, pin="1234")
    D = H(create_device_token(mum.id))
    url = f"{V1}/kid/children/{kid['id']}/homework/{hw['homework_id']}/start"
    assert (await client.get(f"{V1}/children", headers=D)).json()[0]["has_pin"] is True
    assert (await client.post(url, headers=D, json={})).status_code == 403
    assert (await client.post(url, headers=D, json={"pin": "1234"})).status_code == 200
    for _ in range(5):
        await client.post(url, headers=D, json={"pin": "0000"})
    assert (await client.post(url, headers=D, json={"pin": "1234"})).status_code == 429  # locked


@pytest.mark.asyncio
async def test_other_family_is_invisible(client: AsyncClient, db: AsyncSession):
    mum, P, kid, hw = await _setup(client, db)
    other = await _parent(db)
    O = H(create_device_token(other.id))
    OP = H(create_guardian_token(other.id))
    assert (await client.get(f"{V1}/children", headers=O)).json() == []
    assert (await client.get(f"{V1}/kid/children/{kid['id']}/homework", headers=O)).status_code == 404
    assert (await client.post(
        f"{V1}/kid/children/{kid['id']}/homework/{hw['homework_id']}/start", headers=O, json={})
    ).status_code == 404
    assert (await client.get(f"{V1}/children/{kid['id']}/progress", headers=OP)).status_code == 404
    assert (await client.post(f"{V1}/homework", headers=OP, json={**HW, "child_id": kid["id"]})).status_code == 404


@pytest.mark.asyncio
async def test_family_wide_homework_reaches_every_child(client: AsyncClient, db: AsyncSession):
    mum = await _parent(db)
    P = H(create_guardian_token(mum.id))
    a = (await client.post(f"{V1}/children", headers=P, json={"name": "A"})).json()
    b = (await client.post(f"{V1}/children", headers=P, json={"name": "B"})).json()
    await client.post(f"{V1}/homework", headers=P, json=HW)  # no child_id
    D = H(create_device_token(mum.id))
    for c in (a, b):
        assert len((await client.get(f"{V1}/kid/children/{c['id']}/homework", headers=D)).json()["homework"]) == 1


# ─── Intake auto-detect + evening summary ───────────────────────────────────

def test_guess_meta():
    from datetime import date
    from app.homework_text import guess_meta
    today = date(2026, 11, 6)  # a Friday
    t = "Science worksheet - states of matter. Due Monday.\n1. Name the states of matter."
    assert guess_meta(t, today) == ("Science worksheet - states of matter", "Science", date(2026, 11, 9))
    assert guess_meta("1. 2+2 by tomorrow", today)[2] == date(2026, 11, 7)
    assert guess_meta("Fractions sheet, submit on 12th Nov\n1. 1/2+1/3", today)[2] == date(2026, 11, 12)
    assert guess_meta("1. solve x", today)[:2] == ("Maths homework", "Maths")


@pytest.mark.asyncio
async def test_import_autodetects_and_photo_needs_ai(client: AsyncClient, db: AsyncSession):
    mum = await _parent(db)
    P = H(create_guardian_token(mum.id))
    r = await client.post(f"{V1}/homework/import", headers=P, data={"text": "Fractions sheet due tomorrow\n1. 1/2 + 1/3\n2. 3/4 - 1/4"})
    assert r.status_code == 201, r.text
    j = r.json()
    assert j["subject"] == "Maths" and j["due_on"] and j["questions"] == 2
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 20
    r = await client.post(f"{V1}/homework/import", headers=P, files={"file": ("w.png", png, "image/png")})
    assert r.status_code == 400 and r.json()["error"] == "PAGE_UNREADABLE"  # not a real picture
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, skip_auth=False, demo_mode=True, environment="test")
    r = await client.post(f"{V1}/homework/import", headers=P, files={"file": ("w.png", png, "image/png")})
    assert r.status_code == 201 and r.json()["subject"] == "Science" and r.json()["questions"] == 3


@pytest.mark.asyncio
async def test_tonight_levels(client: AsyncClient, db: AsyncSession):
    mum = await _parent(db)
    P = H(create_guardian_token(mum.id))
    a = (await client.post(f"{V1}/children", headers=P, json={"name": "Asha"})).json()
    b = (await client.post(f"{V1}/children", headers=P, json={"name": "Ben"})).json()
    tomorrow = (datetime.now().date() + timedelta(days=1)).isoformat()
    await client.post(f"{V1}/homework", headers=P, json={**HW, "child_id": b["id"], "due_on": tomorrow})
    out = {c["child"]["name"]: c for c in (await client.get(f"{V1}/family/tonight", headers=P)).json()["children"]}
    assert out["Asha"]["level"] == "ok" and "no homework" in out["Asha"]["message"]
    assert out["Ben"]["level"] == "nudge" and "Hasn't started Maths p.12 (due tomorrow)" in out["Ben"]["message"]


@pytest.mark.asyncio
async def test_reward_unlocks_when_soon_homework_done(client: AsyncClient, db: AsyncSession):
    mum = await _parent(db)
    P, D = H(create_guardian_token(mum.id)), H(create_device_token(mum.id))
    kid = (await client.post(f"{V1}/children", headers=P, json={"name": "Asha"})).json()
    url = f"{V1}/kid/children/{kid['id']}/homework"
    assert (await client.get(url, headers=D)).json()["reward"] is None  # off by default
    r = await client.patch(f"{V1}/children/{kid['id']}", headers=P, json={"reward_minutes": 30, "reward_label": "Drawing app"})
    assert r.json()["reward_minutes"] == 30
    assert (await client.patch(f"{V1}/children/{kid['id']}", headers=P, json={"reward_minutes": 999})).status_code == 422
    # nothing due soon -> nothing to earn
    assert (await client.get(url, headers=D)).json()["reward"] == {"minutes": 30, "label": "Drawing app", "left": 0, "earned": False, "ends_at": None}
    tomorrow = (datetime.now().date() + timedelta(days=1)).isoformat()
    hw = (await client.post(f"{V1}/homework", headers=P, json={**HW, "child_id": kid["id"], "due_on": tomorrow})).json()
    assert (await client.get(url, headers=D)).json()["reward"]["left"] == 1
    assert (await client.post(f"{V1}/kid/children/{kid['id']}/reward/claim", headers=D)).status_code == 403  # not earned yet
    start = (await client.post(f"{url}/{hw['homework_id']}/start", headers=D, json={})).json()
    st = await db.get(PracticeStation, uuid.UUID(start["station_id"]))
    qs = (await client.get(f"{V1}/practice-stations/{start['station_id']}/progress", headers=H(start["access_token"]))).json()
    for qid in [qs["question_id"], (await client.post(f"{V1}/practice-stations/{start['station_id']}/next", headers=H(start["access_token"]))).json().get("question_id")]:
        if qid:
            db.add(PracticeAttempt(question_id=uuid.UUID(qid), session_id=st.session_id, station_id=st.id, status="complete", student_state="solved"))
    await db.commit()
    rw = (await client.get(url, headers=D)).json()["reward"]
    assert rw["earned"] is True and rw["left"] == 0
    # claim once a day, on the server; a second claim does not restart the clock
    claim = f"{V1}/kid/children/{kid['id']}/reward/claim"
    first = (await client.post(claim, headers=D)).json()
    assert first["ends_at"]
    assert (await client.post(claim, headers=D)).json()["ends_at"] == first["ends_at"]
    assert (await client.get(url, headers=D)).json()["reward"]["ends_at"] == first["ends_at"]


@pytest.mark.asyncio
async def test_token_for_missing_or_inactive_account_is_rejected(client: AsyncClient, db: AsyncSession):
    ghost = uuid.uuid4()  # signed correctly, but no such family (e.g. the demo data was reset)
    for tok in (create_guardian_token(ghost), create_device_token(ghost)):
        r = await client.get(f"{V1}/children", headers=H(tok))
        assert r.status_code == 401 and r.json()["error"] == "INVALID_TOKEN"
    mum = await _parent(db)
    assert (await client.get(f"{V1}/children", headers=H(create_guardian_token(mum.id)))).status_code == 200
    mum.is_active = False
    await db.commit()
    assert (await client.get(f"{V1}/children", headers=H(create_guardian_token(mum.id)))).status_code == 401


# ─── Independence report, coach cards, answer policy ────────────────────────

def _att(st, q, state, **kw):
    return PracticeAttempt(question_id=q, session_id=st.session_id, station_id=st.id, status="complete",
                           capture_quality_status="ok", student_state=state, **kw)


async def _four_question_world(client, db):
    mum = await _parent(db)
    P, D = H(create_guardian_token(mum.id)), H(create_device_token(mum.id))
    kid = (await client.post(f"{V1}/children", headers=P, json={"name": "Asha"})).json()
    hw = {**HW, "questions": [{"text": f"Q{i}", "final_answer": f"A{i}", "solution_steps": ["s1", "s2"]} for i in range(4)]}
    h = (await client.post(f"{V1}/homework", headers=P, json={**hw, "child_id": kid["id"]})).json()
    start = (await client.post(f"{V1}/kid/children/{kid['id']}/homework/{h['homework_id']}/start", headers=D, json={})).json()
    st = await db.get(PracticeStation, uuid.UUID(start["station_id"]))
    qs = [uuid.UUID(x["question_id"]) for x in (await client.get(f"{V1}/children/{kid['id']}/progress", headers=P)).json()["homework"][0]["questions"]]
    return P, kid, st, qs, H(start["access_token"])


@pytest.mark.asyncio
async def test_independence_paths_and_coach(client: AsyncClient, db: AsyncSession):
    P, kid, st, qs, S = await _four_question_world(client, db)
    await client.patch(f"{V1}/children/{kid['id']}", headers=P, json={"answer_after_tries": 2})
    db.add_all([
        _att(st, qs[0], "solved"),                                                       # alone
        _att(st, qs[1], "misconception", misconception_code="M-FRAC-01"), _att(st, qs[1], "solved"),  # self-fixed
        _att(st, qs[2], "stuck", hint_level=1), _att(st, qs[2], "solved"),               # after a hint
        _att(st, qs[3], "stuck"), _att(st, qs[3], "stuck"),
    ])
    st.active_question_id = qs[3]
    await db.commit()
    assert (await client.post(f"{V1}/practice-stations/{st.id}/reveal", headers=S)).json()["answer"] == "A3"
    r = (await client.get(f"{V1}/children/{kid['id']}/independence", headers=P)).json()
    assert r["this_week"] == {"alone": 1, "self_fixed": 1, "after_hint": 1, "answer_shown": 1, "total": 4, "independent_pct": 50}
    assert r["last_week"]["total"] == 0 and r["last_week"]["independent_pct"] is None
    assert r["coach"][0]["code"] == "M-FRAC-01" and r["coach"][0]["ask"].startswith("Ask:") and r["coach"][0]["times"] == 1
    # the shown answer counts as finished, so the homework completes
    assert (await client.get(f"{V1}/children/{kid['id']}/progress", headers=P)).json()["homework"][0]["solved"] == 4


@pytest.mark.asyncio
async def test_answer_policy(client: AsyncClient, db: AsyncSession):
    P, kid, st, qs, S = await _four_question_world(client, db)
    url = f"{V1}/practice-stations/{st.id}/reveal"
    st.active_question_id = qs[0]
    await db.commit()
    r = await client.post(url, headers=S)
    assert r.status_code == 403 and r.json()["error"] == "ANSWER_LOCKED"          # default: never
    await client.patch(f"{V1}/children/{kid['id']}", headers=P, json={"answer_after_tries": 2})
    prog = lambda: client.get(f"{V1}/practice-stations/{st.id}/progress", headers=S)
    assert (await prog()).json()["can_reveal"] is False
    r = await client.post(url, headers=S)
    assert r.status_code == 403 and "2 more tries" in r.json()["message"]
    db.add_all([_att(st, qs[0], "stuck"), _att(st, qs[0], "stuck")])
    # a blurry retake is not an honest try
    db.add(PracticeAttempt(question_id=qs[0], session_id=st.session_id, station_id=st.id, status="complete",
                           capture_quality_status="rejected_blurry", student_state="ambiguous"))
    await db.commit()
    assert (await prog()).json() | {} and (await prog()).json()["can_reveal"] is True
    assert (await client.post(url, headers=S)).json() == {"answer": "A0", "steps": ["s1", "s2"]}
    assert (await client.post(url, headers=S)).status_code == 200                  # idempotent, recorded once
    n = (await db.execute(select(PracticeAttempt).where(PracticeAttempt.student_state == "revealed", PracticeAttempt.station_id == st.id))).scalars().all()
    assert len(n) == 1
    await client.patch(f"{V1}/children/{kid['id']}", headers=P, json={"answer_after_tries": 0})
    assert (await client.post(url, headers=S)).status_code == 403                   # parent turned it back off


@pytest.mark.asyncio
async def test_tonight_has_coach_card_when_stuck(client: AsyncClient, db: AsyncSession):
    P, kid, st, qs, S = await _four_question_world(client, db)
    db.add(_att(st, qs[0], "misconception", misconception_code="M-FRAC-01"))
    await db.commit()
    c = (await client.get(f"{V1}/family/tonight", headers=P)).json()["children"][0]
    assert c["level"] == "help" and c["coach"]["code"] == "M-FRAC-01" and c["coach"]["try_at_home"]
    db.add(_att(st, qs[0], "solved"))
    await db.commit()
    assert (await client.get(f"{V1}/family/tonight", headers=P)).json()["children"][0]["coach"] is None


@pytest.mark.asyncio
async def test_concept_lesson_then_practice(client: AsyncClient, db: AsyncSession, monkeypatch):
    """A guardian names a concept; the child gets a lesson at their grade, then the practice questions."""
    from app.services import practice_service

    seen = {}

    async def fake_generate(subject, topic, grade, count, api_key):
        seen.update(subject=subject, topic=topic, grade=grade, count=count)
        q = {"subject": subject, "topic": topic, "difficulty": "easy", "text": "What is 1/2 + 1/4?",
             "answer_domain": "numeric", "expected_solution_graph": [{"label": "x", "steps": [{"step": "3/4"}]}],
             "final_answer": {"text": "3/4"}, "known_misconceptions": []}
        return "A fraction is a part of a whole.", [q, {**q, "text": "What is 1/3 + 1/3?"}]

    monkeypatch.setattr(practice_service, "generate_concept", fake_generate)
    mum = await _parent(db)
    P, D = H(create_guardian_token(mum.id)), H(create_device_token(mum.id))
    kid = (await client.post(f"{V1}/children", headers=P, json={"name": "Asha", "grade": "Grade 4"})).json()

    r = await client.post(f"{V1}/concepts", headers=P, json={"child_id": kid["id"], "topic": "Adding fractions", "subject": "Maths", "count": 2})
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["kind"] == "concept" and c["questions"] == 2
    assert seen == {"subject": "Maths", "topic": "Adding fractions", "grade": 4, "count": 2}  # the child's grade

    mine = (await client.get(f"{V1}/kid/children/{kid['id']}/homework", headers=D)).json()["homework"]
    assert [(h["title"], h["kind"]) for h in mine] == [("Adding fractions", "concept")]
    st = (await client.post(f"{V1}/kid/children/{kid['id']}/homework/{c['homework_id']}/start", headers=D, json={})).json()
    prog = (await client.get(f"{V1}/practice-stations/{st['station_id']}/progress", headers=H(st["access_token"]))).json()
    assert prog["kind"] == "concept" and prog["lesson"] == "A fraction is a part of a whole."
    assert prog["question_text"] == "What is 1/2 + 1/4?"
    assert "3/4" not in str(prog)  # the answer key never reaches the tablet

    listed = (await client.get(f"{V1}/homework", headers=P)).json()["homework"]
    assert listed[0]["kind"] == "concept"


@pytest.mark.asyncio
async def test_concept_rules(client: AsyncClient, db: AsyncSession, monkeypatch):
    from app.services import practice_service

    async def nothing(*a, **k):
        return "", []

    monkeypatch.setattr(practice_service, "generate_concept", nothing)
    mum, other = await _parent(db), await _parent(db)
    P, D = H(create_guardian_token(mum.id)), H(create_device_token(mum.id))
    body = {"topic": "Photosynthesis", "subject": "Science"}
    assert (await client.post(f"{V1}/concepts", headers=P, json=body)).status_code == 502  # AI gave nothing: no empty task
    assert (await client.post(f"{V1}/concepts", headers=D, json=body)).status_code == 403  # a tablet can't set work
    theirs = (await client.post(f"{V1}/children", headers=H(create_guardian_token(other.id)), json={"name": "X"})).json()
    assert (await client.post(f"{V1}/concepts", headers=P, json={**body, "child_id": theirs["id"]})).status_code == 404


def _worksheet_png() -> bytes:
    import cv2
    import numpy as np

    img = np.full((700, 1100, 3), 235, np.uint8)
    for i in range(6):
        cv2.putText(img, f"line number {i} of the page", (40, 100 + 100 * i), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (30, 30, 30), 2, cv2.LINE_AA)
    return cv2.imencode(".png", img)[1].tobytes()


class _Reader:
    name = "fake"
    texts = ["Maths homework due Friday", "1. 12 + 15 = ?", "2. 20 - 8 = ?", "3. What is 3 x 4?", "Show your work.", "Good luck!"]

    def read(self, img):
        from app.ocr.scan_pipeline import RawLine

        return [RawLine(t, 0.99, (40, 60 + 100 * i, 900, 120 + 100 * i)) for i, t in enumerate(self.texts)]


@pytest.mark.asyncio
async def test_worksheet_photo_is_read_offline_and_can_be_checked_before_adding(client: AsyncClient, db: AsyncSession, monkeypatch):
    from app.ocr import scan_pipeline

    monkeypatch.setattr(scan_pipeline, "get_engine", lambda: _Reader())
    P = H(create_guardian_token((await _parent(db)).id))
    png = _worksheet_png()
    before = (await client.get(f"{V1}/homework", headers=P)).json()["homework"]
    r = await client.post(f"{V1}/homework/read", headers=P, files={"file": ("w.png", png, "image/png")})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["text"].splitlines()[1] == "1. 12 + 15 = ?" and j["scan"]["ai_calls"] == 0
    assert (await client.get(f"{V1}/homework", headers=P)).json()["homework"] == before, "reading adds nothing"
    # The same photo can also be imported straight away.
    r = await client.post(f"{V1}/homework/import", headers=P, files={"file": ("w.png", png, "image/png")})
    assert r.status_code == 201 and r.json()["questions"] == 3


@pytest.mark.asyncio
async def test_read_refuses_other_files_and_other_families(client: AsyncClient, db: AsyncSession):
    P = H(create_guardian_token((await _parent(db)).id))
    r = await client.post(f"{V1}/homework/read", headers=P, files={"file": ("w.txt", b"hello", "text/plain")})
    assert r.status_code == 400 and r.json()["error"] == "UNSUPPORTED_FILE"
    r = await client.post(f"{V1}/homework/read", files={"file": ("w.png", _worksheet_png(), "image/png")})
    assert r.status_code in (401, 403)
