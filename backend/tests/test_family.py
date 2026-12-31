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


# ─── No answer key: the AI works one out, and explains it again, simpler each time ───────────────────────────────

async def _keyless_world(client, db):
    mum = await _parent(db)
    P, D = H(create_guardian_token(mum.id)), H(create_device_token(mum.id))
    kid = (await client.post(f"{V1}/children", headers=P, json={"name": "Asha", "grade": "6"})).json()
    hw = {**HW, "questions": [{"text": "Why do we apply paint on iron articles?"}]}
    h = (await client.post(f"{V1}/homework", headers=P, json={**hw, "child_id": kid["id"]})).json()
    start = (await client.post(f"{V1}/kid/children/{kid['id']}/homework/{h['homework_id']}/start", headers=D, json={})).json()
    st = await db.get(PracticeStation, uuid.UUID(start["station_id"]))
    q = (await client.get(f"{V1}/children/{kid['id']}/progress", headers=P)).json()["homework"][0]["questions"][0]["question_id"]
    await client.patch(f"{V1}/children/{kid['id']}", headers=P, json={"answer_after_tries": 1})
    db.add(_att(st, uuid.UUID(q), "stuck"))
    st.active_question_id = uuid.UUID(q)
    await db.commit()
    return P, kid, st, H(start["access_token"])


@pytest.mark.asyncio
async def test_answer_with_no_key_is_worked_out_by_the_ai_and_explained_simpler_each_time(client: AsyncClient, db: AsyncSession, monkeypatch):
    from app.config import Settings, get_settings
    from app.main import app

    P, kid, st, S = await _keyless_world(client, db)
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, skip_auth=False, openai_api_key="sk-test")
    calls = []

    async def fake(system, user, key, timeout, **_):
        calls.append(user)
        if "ANSWER KEY" in system:
            return {"keys": [{"index": 1, "answer_domain": "conceptual", "solution_steps": ["Paint blocks air", "Paint blocks water"],
                              "final_answer": "Paint stops iron touching air and water, so it cannot rust", "common_mistakes": ["It looks nicer"]}]}
        return {"explanation": f"explained at level {user.split('Level: ')[1].split('.')[0]}"}

    monkeypatch.setattr("app.services.practice_service._call_generate_llm", fake)
    r = await client.post(f"{V1}/practice-stations/{st.id}/reveal", headers=S)
    assert r.status_code == 200 and "cannot rust" in r.json()["answer"] and r.json()["steps"] == ["Paint blocks air", "Paint blocks water"]

    said = []
    for n in range(1, 5):
        e = await client.post(f"{V1}/practice-stations/{st.id}/explain", headers=S, json={"previous": said})
        assert e.status_code == 200 and e.json() == {"text": f"explained at level {n}", "level": n}
        said.append(e.json()["text"])
    assert "Earlier explanations:\nExplanation 1: explained at level 1" in calls[-1]      # each call carries what was already said
    assert (await client.post(f"{V1}/practice-stations/{st.id}/explain", headers=S, json={"previous": said})).status_code == 409


@pytest.mark.asyncio
async def test_explaining_waits_for_the_answer_and_a_missing_key_is_said_kindly(client: AsyncClient, db: AsyncSession):
    P, kid, st, S = await _keyless_world(client, db)
    assert (await client.post(f"{V1}/practice-stations/{st.id}/explain", headers=S, json={"previous": []})).status_code == 403   # answer not shown yet
    r = await client.post(f"{V1}/practice-stations/{st.id}/reveal", headers=S)          # no AI key in tests: cannot be worked out
    assert r.status_code == 404 and "couldn't work out" in r.text


# ─── Guided help: four rounds, then the answer, marked for revision ──────────────────────────────────────────────

@pytest.mark.asyncio
async def test_help_leads_in_four_rounds_then_hands_over_the_answer_and_marks_it_for_revision(client: AsyncClient, db: AsyncSession, monkeypatch):
    from app.config import Settings, get_settings
    from app.main import app

    P, kid, st, S = await _keyless_world(client, db)
    # no parent setting allowing answers, and no earlier tries: the hand-over must still show the answer
    from app.models.child import Child
    child = await db.get(Child, uuid.UUID(kid["id"]))
    child.answer_after_tries = None
    await db.commit()
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, skip_auth=False, openai_api_key="sk-test")
    prompts = []

    async def fake(system, user, key, timeout, **_):
        prompts.append(user)
        if "ANSWER KEY" in system:
            return {"keys": [{"index": 1, "answer_domain": "conceptual", "solution_steps": ["Paint blocks air", "Paint blocks water"],
                              "final_answer": "Paint stops iron touching air and water", "common_mistakes": []}]}
        return {"understood": "You asked for help, and that is fine.", "teach": "The book says rust needs air and water.", "ask": f"Question for round {len(prompts)}?"}

    monkeypatch.setattr("app.services.practice_service._call_generate_llm", fake)
    texts = []
    for rnd in range(1, 5):
        r = await client.post(f"{V1}/practice-stations/{st.id}/help", headers=S)
        assert r.status_code == 200, r.text
        a = r.json()
        assert a["student_state"] == "stuck" and a["hint_level"] == rnd and "The book says rust needs air and water." in a["hint_text"]
        texts.append(a["hint_text"])
    assert "ROUND 1 of 4" in prompts[0] and "ROUND 4 of 4" in prompts[-1] and "(nothing yet; they asked for help)" in prompts[0]
    assert "WHAT YOU ALREADY SAID (oldest first):\n- " in prompts[-1]                  # later rounds know what was said before
    assert (await client.post(f"{V1}/practice-stations/{st.id}/reveal", headers=S)).status_code == 403   # still locked while guiding

    fifth = (await client.post(f"{V1}/practice-stations/{st.id}/help", headers=S)).json()
    assert fifth["student_state"] == "revision" and fifth["hint_level"] == 5 and "answer together" in fifth["hint_text"]
    r = await client.post(f"{V1}/practice-stations/{st.id}/reveal", headers=S)
    assert r.status_code == 200 and "touching air and water" in r.json()["answer"]
    assert (await client.post(f"{V1}/practice-stations/{st.id}/help", headers=S)).status_code == 409   # finished
    app.dependency_overrides.pop(get_settings, None)


def test_only_real_tries_count_towards_the_hand_over():
    from types import SimpleNamespace as N

    from app.tutor import count_help

    def a(**kw): return N(**{"validation_status": "incomplete", "validation_reason_code": None, "input_type": "image", "latency_ms_breakdown": {},
                          "student_state": None, "hint_text": None, "hint_level": None, **kw})

    mistake = a(validation_status="conceptual_misconception")
    carried = a(validation_status="conceptual_misconception", validation_reason_code="no_new_work_since_last_capture")
    idk = a(validation_reason_code="non_answer", latency_ms_breakdown={"gate_d_ms": 1})
    idk_again_same_page = a(validation_reason_code="non_answer")          # the same page seen again: not a new try
    tapped = a(validation_reason_code="asked_for_help", input_type="text")
    solved = a(validation_status="valid_progress")
    assert count_help([mistake, carried, idk, idk_again_same_page, tapped]) == 3
    assert count_help([mistake, solved, mistake, mistake]) == 1             # counting stops at the last real progress
    assert count_help([]) == 0


@pytest.mark.asyncio
async def test_a_spoken_reply_is_judged_and_a_correct_one_finishes_the_question(client: AsyncClient, db: AsyncSession, monkeypatch):
    from app.config import Settings, get_settings
    from app.main import app

    P, kid, st, S = await _keyless_world(client, db)
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, skip_auth=False, openai_api_key="sk-test")
    seen = []

    async def fake(system, user, key, timeout, **_):
        if "ANSWER KEY" in system:
            return {"keys": [{"index": 1, "answer_domain": "conceptual", "solution_steps": ["Paint blocks air and water"],
                              "final_answer": "Paint stops air and water reaching the iron", "common_mistakes": []}]}
        seen.append(user)
        said = user.split("SAID ALOUD (speech to text, may have small errors): ")[1].split("\n")[0]
        if "air" in said:
            return {"understood": "Yes!", "teach": "Paint keeps air and water away, so iron cannot rust.", "ask": "", "verdict": "correct"}
        return {"understood": "Good try.", "teach": "Think about what rust needs.", "ask": "What two things does iron need to rust?", "verdict": "not_yet"}

    monkeypatch.setattr("app.services.practice_service._call_generate_llm", fake)
    r1 = (await client.post(f"{V1}/practice-stations/{st.id}/help", headers=S, json={"said": "because it looks nice"})).json()
    assert r1["student_state"] == "stuck" and "What two things" in r1["hint_text"] and r1["hint_level"] == 1
    r2 = (await client.post(f"{V1}/practice-stations/{st.id}/help", headers=S, json={"said": "it keeps air and water away"})).json()
    assert r2["student_state"] == "solved" and "cannot rust" in r2["hint_text"]
    assert "WHAT YOU ALREADY SAID (oldest first):\n- Good try." in seen[1]            # the second answer was judged knowing the first exchange
    app.dependency_overrides.pop(get_settings, None)


@pytest.mark.asyncio
async def test_independence_report_counts_handover_help_and_gates_evidence(client: AsyncClient, db: AsyncSession):
    P, kid, st, qs, S = await _four_question_world(client, db)
    db.add_all([
        _att(st, qs[0], "solved"),                                                                    # alone
        _att(st, qs[1], "stuck", hint_level=1), _att(st, qs[1], "stuck", hint_level=2), _att(st, qs[1], "solved"),  # two help rounds, then solved
        _att(st, qs[2], "stuck", hint_level=1), _att(st, qs[2], "revision", hint_level=5),            # handed over: never opened with /reveal
        _att(st, qs[2], "stuck", hint_level=1, validation_reason_code="no_new_work_since_last_capture"),  # a page seen again is not help
    ])
    await db.commit()
    r = (await client.get(f"{V1}/children/{kid['id']}/independence", headers=P)).json()
    # the hand-over counts as the answer being shown even though /reveal was never called
    assert r["this_week"] == {"alone": 1, "self_fixed": 0, "after_hint": 1, "answer_shown": 1, "total": 3, "independent_pct": 33}
    assert r["help_rounds"] == 3                                    # 2 on q1 + 1 on q2; the hand-over (round 5) and the repeat page are not help rounds
    assert r["enough_evidence"] is False and r["min_evidence"] == 8
    assert "got 1 of 3 questions on their own" in r["summary"] and "early days" in r["summary"] and "marked for revision" in r["summary"]
    assert "cannot see help from a person" in r["summary"]
    assert [x["question"] for x in r["revision"]] == ["Q2"]
    assert len(r["trend"]) == 4 and r["trend"][-1]["total"] == 3 and r["trend"][-1]["help_per_question"] == 1.0
    assert all(t["total"] == 0 and t["independent_pct"] is None for t in r["trend"][:3])


@pytest.mark.asyncio
async def test_independence_summary_firms_up_with_enough_questions(client: AsyncClient, db: AsyncSession):
    from app.routers.family import _summary
    t = {"alone": 5, "self_fixed": 1, "after_hint": 2, "answer_shown": 0, "total": 8, "independent_pct": 75}
    last = {"alone": 2, "self_fixed": 1, "after_hint": 1, "answer_shown": 0, "total": 4, "independent_pct": 75}
    s = _summary("Meera", t, last, 3)
    assert "got 6 of 8 questions on their own (last week 3 of 4)" in s and "A hint was needed on 2" in s and "early days" not in s
    assert "rests on 8 questions" in s


@pytest.mark.asyncio
async def test_official_answer_keys_are_verified_and_private(client: AsyncClient, db: AsyncSession):
    from app.models.practice_question import PracticeQuestion

    mum, P, kid, hw = await _setup(client, db)
    url = f"{V1}/family/homework/{hw['homework_id']}/answer-keys"
    r = await client.put(url, headers=P, json={"answers": {"1": "B", "2": "2.6 x 10^3", "9": "x", "0": "y", "3": " "}})
    assert r.status_code == 200 and r.json()["updated"] == [1, 2] and sorted(r.json()["skipped"]) == ["0", "3", "9"]
    qs = (await db.execute(select(PracticeQuestion).where(PracticeQuestion.session_id == uuid.UUID(hw["homework_id"]))
                           .order_by(PracticeQuestion.position))).scalars().all()
    await db.refresh(qs[0]); await db.refresh(qs[1])
    assert qs[0].final_answer == {"text": "B", "verified": True, "source": "official"}
    assert qs[1].final_answer["verified"] is True and qs[1].answer_domain == "numeric"
    # another family cannot touch it
    other = await _parent(db)
    assert (await client.put(url, headers=H(create_guardian_token(other.id)), json={"answers": {"1": "Z"}})).status_code == 404
    # a tablet cannot either
    assert (await client.put(url, headers=H(create_device_token(mum.id)), json={"answers": {"1": "Z"}})).status_code in (401, 403)
