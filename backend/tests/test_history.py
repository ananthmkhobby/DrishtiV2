"""The child's history screen: past homework and concepts, with their own work, kept for revision."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.main import app
from app.models.misconception import Misconception
from app.models.practice_attempt import PracticeAttempt
from app.models.practice_attempt_summary import PracticeAttemptSummary
from app.models.practice_question import PracticeQuestion
from app.models.practice_station import PracticeStation
from app.models.session import Session
from app.models.teacher import Teacher
from app.security import create_device_token, create_guardian_token, hash_password

V1 = "/v1"
T0 = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def real_auth():
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, skip_auth=False)
    yield
    app.dependency_overrides.pop(get_settings, None)


def H(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def parent(db: AsyncSession) -> Teacher:
    t = Teacher(name="Mum", email=f"{uuid.uuid4().hex[:8]}@example.com", password_hash=hash_password("pw-long-enough"), is_active=True)
    db.add(t)
    await db.commit()
    return t


def hw_body(n=3, title="Maths p.12", child_id=None):
    return {"title": title, "subject": "Maths", "grade": "5", "child_id": child_id,
            "questions": [{"text": f"Question {i}", "final_answer": f"Answer {i}", "solution_steps": ["s1", "s2"]} for i in range(n)]}


class World:
    """A family with one child, a homework, and a started station for it."""

    def __init__(self, client, db):
        self.client, self.db = client, db

    async def build(self, n=3, title="Maths p.12"):
        self.mum = await parent(self.db)
        self.P, self.D = H(create_guardian_token(self.mum.id)), H(create_device_token(self.mum.id))
        self.kid = (await self.client.post(f"{V1}/children", headers=self.P, json={"name": "Asha"})).json()
        await self.add_homework(n, title)
        return self

    async def add_homework(self, n=3, title="Maths p.12", start=True):
        hw = (await self.client.post(f"{V1}/homework", headers=self.P, json=hw_body(n, title, self.kid["id"]))).json()
        self.hw_id = hw["homework_id"]
        self.q = list((await self.db.execute(select(PracticeQuestion).where(
            PracticeQuestion.session_id == uuid.UUID(self.hw_id)).order_by(PracticeQuestion.position))).scalars().all())
        if start:
            r = await self.client.post(f"{V1}/kid/children/{self.kid['id']}/homework/{self.hw_id}/start", headers=self.D, json={})
            self.station = await self.db.get(PracticeStation, uuid.UUID(r.json()["station_id"]))
        return self

    async def attempt(self, qi, state, minutes=0, steps=None, hint=None, code=None, review=None):
        self.db.add(PracticeAttempt(
            question_id=self.q[qi].id, session_id=self.station.session_id, station_id=self.station.id, status="complete",
            student_state=state, hint_level=hint, misconception_code=code, review=review, created_at=T0 + timedelta(minutes=minutes),
            recognized_steps=[{"text": t} for t in steps] if steps else None))
        await self.db.commit()

    def url(self, tail="", child=None):
        return f"{V1}/kid/children/{child or self.kid['id']}/history{tail}"

    async def list(self):
        return (await self.client.get(self.url(), headers=self.D)).json()

    async def detail(self, hw=None):
        return await self.client.get(self.url(f"/{hw or self.hw_id}"), headers=self.D)


@pytest.mark.asyncio
async def test_a_child_with_no_work_has_empty_history(client: AsyncClient, db: AsyncSession):
    w = World(client, db)
    w.mum = await parent(db)
    w.P, w.D = H(create_guardian_token(w.mum.id)), H(create_device_token(w.mum.id))
    w.kid = (await client.post(f"{V1}/children", headers=w.P, json={"name": "Asha"})).json()
    assert await w.list() == {"total": 0, "items": []}


@pytest.mark.asyncio
async def test_homework_never_started_is_not_history(client: AsyncClient, db: AsyncSession):
    w = await World(client, db).build(1)
    await w.attempt(0, "solved", 1)
    started = w.hw_id
    await w.add_homework(2, "Untouched", start=False)
    assert [i["title"] for i in (await w.list())["items"]] == ["Maths p.12"]
    assert (await w.detail(started)).status_code == 200
    assert (await w.detail(w.hw_id)).status_code == 404, "a homework with no station for this child is not theirs to revise"


@pytest.mark.asyncio
async def test_started_but_no_attempts_yet_is_not_history_either(client: AsyncClient, db: AsyncSession):
    w = await World(client, db).build()
    assert (await w.list())["total"] == 0


@pytest.mark.asyncio
async def test_list_summarises_each_homework(client: AsyncClient, db: AsyncSession):
    w = await World(client, db).build(3)
    await w.attempt(0, "solved", 1)                                   # alone
    await w.attempt(1, "misconception", 2)
    await w.attempt(1, "solved", 3)                                   # fixed it themselves
    await w.attempt(2, "stuck", 4, hint=2)                            # started, not finished
    item = (await w.list())["items"][0]
    assert (item["title"], item["total"], item["solved"], item["status"]) == ("Maths p.12", 3, 2, "in_progress")
    assert item["revisit"] == 1
    assert item["summary"] == "You finished 2 of 3 questions, 2 on your own. 1 is worth another look."
    assert item["last_worked"].startswith("2026-11-01T09:04")


@pytest.mark.asyncio
async def test_a_completed_homework_says_so(client: AsyncClient, db: AsyncSession):
    w = await World(client, db).build(2)
    await w.attempt(0, "solved", 1)
    await w.attempt(1, "solved", 2)
    item = (await w.list())["items"][0]
    assert item["status"] == "done" and item["revisit"] == 0
    assert item["summary"] == "You finished 2 of 2 questions, 2 on your own."


@pytest.mark.asyncio
async def test_detail_shows_own_work_and_how_each_question_ended(client: AsyncClient, db: AsyncSession):
    w = await World(client, db).build(4)
    await w.attempt(0, "solved", 1, steps=["12 + 15", "= 27"])                           # alone
    await w.attempt(1, "misconception", 2, steps=["20 - 8 = 13"], code="M-NUM-02")
    await w.attempt(1, "solved", 3, steps=["20 - 8 = 12"])                               # self fixed
    await w.attempt(2, "stuck", 4, hint=1)
    await w.attempt(2, "solved", 5, steps=["3 x 4 = 12"], hint=None)                     # after a hint
    await w.attempt(3, "revealed", 6)                                                    # looked at the answer
    r = (await w.detail()).json()
    qs = {q["text"]: q for q in r["questions"]}
    assert [(q["state"], q["how"]) for q in r["questions"]] == [
        ("solved", "alone"), ("solved", "self_fixed"), ("solved", "after_hint"), ("answer_shown", "answer_shown")]
    assert qs["Question 0"]["my_steps"] == ["12 + 15", "= 27"]
    assert qs["Question 1"]["my_steps"] == ["20 - 8 = 12"], "the working that solved it, not the earlier slip"
    assert qs["Question 1"]["tries"] == 2 and qs["Question 1"]["struggled_with"]
    assert r["solved"] == 4 and r["total"] == 4
    assert "worth another look" in r["summary"]


@pytest.mark.asyncio
async def test_misconception_titles_are_used_when_known(client: AsyncClient, db: AsyncSession):
    code = f"T-{uuid.uuid4().hex[:6]}"
    db.add(Misconception(code=code, subject_key="math", grade_min=1, grade_max=5, topic="Addition", title="Forgetting to carry",
                         description="d", typical_work="w", source_citation="test"))
    await db.commit()
    w = await World(client, db).build(1)
    await w.attempt(0, "misconception", 1, code=code)
    await w.attempt(0, "solved", 2)
    assert (await w.detail()).json()["questions"][0]["struggled_with"] == ["Forgetting to carry"]


@pytest.mark.asyncio
async def test_answers_are_only_shown_for_finished_questions(client: AsyncClient, db: AsyncSession):
    w = await World(client, db).build(3)
    await w.attempt(0, "solved", 1)
    await w.attempt(1, "stuck", 2, hint=3, steps=["something"])
    qs = (await w.detail()).json()["questions"]
    assert [q["answer"] for q in qs] == ["Answer 0", None, None]
    assert qs[1]["state"] == "working" and qs[1]["my_steps"] == ["something"]
    assert qs[2]["state"] == "not_started"
    assert "Answer 1" not in (await w.detail()).text and "Answer 2" not in (await w.detail()).text


@pytest.mark.asyncio
async def test_review_is_shown_only_once_the_question_is_finished(client: AsyncClient, db: AsyncSession):
    review = {"conceptual_error": "Mixed up tens", "perfect_answer": ["20 - 8", "12"], "tip": "Borrow a ten"}
    w = await World(client, db).build(2)
    await w.attempt(0, "solved", 1, review=review)
    await w.attempt(1, "stuck", 2, review=review)
    qs = (await w.detail()).json()["questions"]
    assert qs[0]["review"] == {"mistake": "Mixed up tens", "full_answer": ["20 - 8", "12"], "tip": "Borrow a ten"}
    assert qs[1]["review"] is None


@pytest.mark.asyncio
async def test_older_pruned_attempts_still_count_as_tries(client: AsyncClient, db: AsyncSession):
    w = await World(client, db).build(1)
    db.add(PracticeAttemptSummary(question_id=w.q[0].id, station_id=w.station.id, attempts_summarized=7,
                                  first_attempt_at=T0, last_attempt_at=T0 + timedelta(minutes=5), solved=False, revision_required=True))
    await db.commit()
    await w.attempt(0, "solved", 30, steps=["done"])
    q = (await w.detail()).json()["questions"][0]
    assert q["tries"] == 8 and q["state"] == "solved"


@pytest.mark.asyncio
async def test_only_pruned_history_is_a_work_in_progress(client: AsyncClient, db: AsyncSession):
    w = await World(client, db).build(1)
    db.add(PracticeAttemptSummary(question_id=w.q[0].id, station_id=w.station.id, attempts_summarized=3,
                                  first_attempt_at=T0, last_attempt_at=T0, solved=False, revision_required=True))
    await db.commit()
    item = (await w.list())["items"][0]
    assert item["status"] == "in_progress" or item["status"] == "new"
    assert item["revisit"] == 1
    assert (await w.detail()).json()["questions"][0]["state"] == "working"


@pytest.mark.asyncio
async def test_newest_first_and_paged(client: AsyncClient, db: AsyncSession):
    w = await World(client, db).build(1, "Oldest")
    await w.attempt(0, "solved", 1)
    for i, title in enumerate(["Middle", "Newest"]):
        await w.add_homework(1, title)
        await w.attempt(0, "solved", 10 * (i + 1))
    r = await w.list()
    assert [i["title"] for i in r["items"]] == ["Newest", "Middle", "Oldest"] and r["total"] == 3
    page = (await w.client.get(w.url() + "?limit=1&offset=1", headers=w.D)).json()
    assert [i["title"] for i in page["items"]] == ["Middle"] and page["total"] == 3
    assert (await w.client.get(w.url() + "?limit=0", headers=w.D)).status_code == 422


@pytest.mark.asyncio
async def test_a_concept_keeps_its_lesson_for_revision(client: AsyncClient, db: AsyncSession):
    w = await World(client, db).build(1)
    hw = await db.get(Session, uuid.UUID(w.hw_id))
    hw.kind, hw.lesson = "concept", "Plants make food from sunlight, water and air."
    await db.commit()
    await w.attempt(0, "solved", 1)
    d = (await w.detail()).json()
    assert d["kind"] == "concept" and d["lesson"].startswith("Plants make food")
    homework = await World(client, db).build(1, "Other")
    await homework.attempt(0, "solved", 1)
    assert (await homework.detail()).json()["lesson"] is None, "only a concept carries a lesson"


@pytest.mark.asyncio
async def test_deleted_homework_disappears(client: AsyncClient, db: AsyncSession):
    w = await World(client, db).build(1)
    await w.attempt(0, "solved", 1)
    hw = await db.get(Session, uuid.UUID(w.hw_id))
    hw.deleted_at = datetime.now(timezone.utc)
    await db.commit()
    assert (await w.list())["total"] == 0 and (await w.detail()).status_code == 404


@pytest.mark.asyncio
async def test_one_childs_history_is_not_anothers(client: AsyncClient, db: AsyncSession):
    w = await World(client, db).build(1)
    await w.attempt(0, "solved", 1)
    other = (await client.post(f"{V1}/children", headers=w.P, json={"name": "Ravi"})).json()
    assert (await client.get(w.url(child=other["id"]), headers=w.D)).json() == {"total": 0, "items": []}
    assert (await client.get(w.url(f"/{w.hw_id}", child=other["id"]), headers=w.D)).status_code == 404


@pytest.mark.asyncio
async def test_another_family_cannot_look(client: AsyncClient, db: AsyncSession):
    w = await World(client, db).build(1)
    await w.attempt(0, "solved", 1)
    stranger = H(create_device_token((await parent(db)).id))
    assert (await client.get(w.url(), headers=stranger)).status_code == 404
    assert (await client.get(w.url(f"/{w.hw_id}"), headers=stranger)).status_code == 404


@pytest.mark.asyncio
async def test_history_needs_a_token_and_a_real_homework(client: AsyncClient, db: AsyncSession):
    w = await World(client, db).build(1)
    assert (await client.get(w.url())).status_code == 401
    assert (await client.get(w.url(f"/{w.hw_id}"))).status_code == 401
    assert (await w.detail(uuid.uuid4())).status_code == 404
    assert (await client.get(w.url("/not-a-uuid"), headers=w.D)).status_code == 422


@pytest.mark.asyncio
async def test_steps_that_are_blank_or_odd_are_tidied(client: AsyncClient, db: AsyncSession):
    w = await World(client, db).build(1)
    db.add(PracticeAttempt(question_id=w.q[0].id, session_id=w.station.session_id, station_id=w.station.id, status="complete",
                           student_state="solved", created_at=T0, recognized_steps=[{"text": " 2 + 2 "}, {"text": ""}, {"text": None}, {}, "= 4"]))
    await db.commit()
    assert (await w.detail()).json()["questions"][0]["my_steps"] == ["2 + 2", "= 4"]
