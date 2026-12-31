"""Worksheets from a textbook chapter or a model paper: the request, the question mix, the clean-up, and the API."""
import asyncio
import io
import uuid
import zipfile

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app import worksheet as ws
from app.config import Settings, get_settings
from app.main import app
from tests.test_textbooks import V1, family, make_pdf, upload


@pytest.fixture(autouse=True)
def real_auth(tmp_path):
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, skip_auth=False, upload_dir=str(tmp_path), openai_api_key="k")
    yield
    app.dependency_overrides.pop(get_settings, None)


def test_a_worksheet_request_is_told_apart_from_a_school_note():
    assert ws.looks_like_request("Please make a worksheet for Science chapter 2")
    assert ws.looks_like_request("can you generate a question paper on fractions, 15 questions")
    assert not ws.looks_like_request("Do worksheet 3 on page 12 for tomorrow")      # a school note that mentions one
    assert not ws.looks_like_request("Hi")


def test_the_request_gives_subject_chapter_count_and_topic():
    r = ws.parse_request("Make a worksheet for Science chapter 2 with 15 questions", ["Advika"])
    assert (r.subject, r.chapter, r.count) == ("Science", "2", 15)
    r = ws.parse_request("generate worksheet on Chemical Reactions and Equations for Advika", ["Advika"])
    assert r.count == ws.DEFAULT_COUNT and r.chapter is None and r.child_name == "Advika"
    assert "chemical" in r.topic and "equations" in r.topic and "advika" not in r.topic
    assert ws.parse_request("worksheet science 99 questions").count == ws.MAX_COUNT      # capped


def test_the_blueprint_always_adds_up_and_has_every_kind():
    for n in (1, 2, 3, 4, 5, 10, 15, 30):
        plan = ws.blueprint(n)
        assert sum(plan.values()) == n and all(v >= 0 for v in plan.values())
        if n >= 4:
            assert all(plan[t] >= 1 for t in ws.TYPES)
    assert ws.blueprint(10) == {"objective": 4, "subjective": 2, "reasoning": 2, "application": 2}


def test_the_ai_output_is_made_safe():
    raw = [
        {"type": "objective", "text": "Which gas is released?", "options": ["H2", "O2", "CO2", "N2"], "answer": "A. H2", "marks": 1, "bloom": "Remember", "skills": ["recall"]},
        {"type": "objective", "text": "An objective with no options at all", "options": [], "answer": "x"},          # becomes a written question
        {"type": "weird", "text": "Explain why iron rusts in moist air", "bloom": "nonsense", "marks": 99, "skills": ["a", "b", "c", "d"]},
        {"type": "reasoning", "text": "short"},                                                                         # too short: dropped
        "not a dict",
    ]
    out = ws.clean_questions(raw, 10)
    assert [q["n"] for q in out] == [1, 2, 3] and out[0]["bloom"] == "remember" and out[0]["options"] == ["H2", "O2", "CO2", "N2"]
    assert out[1]["type"] == "subjective" and out[1]["options"] == []
    assert out[2]["type"] == "subjective" and out[2]["bloom"] == "understand" and out[2]["marks"] == 3 and len(out[2]["skills"]) == 3
    lettered = ws.clean_questions([{"type": "objective", "text": "Which colour does litmus turn?", "options": ["A) Red", "B. Blue", "(C) Green", "D) Pink"]}], 5)
    assert lettered[0]["options"] == ["Red", "Blue", "Green", "Pink"]       # the page adds its own (A), (B)...
    assert len(ws.clean_questions(raw, 1)) == 1                                                                       # limit respected


def test_a_word_file_is_read():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", "<w:document><w:p><w:r><w:t>Q1. Define a mixture.</w:t></w:r></w:p><w:p><w:r><w:t>Q2. Name two alloys &amp; their uses.</w:t></w:r></w:p></w:document>")
    text = ws.docx_text(buf.getvalue())
    assert "Q1. Define a mixture." in text and "Q2. Name two alloys & their uses." in text


async def _book(client, P, kid):
    pages = ["Chapter 1 Matter in our surroundings", "Matter is anything that occupies space and has mass. It exists as solid, liquid and gas.",
             "Chapter 2 Acids and bases", "Acids turn blue litmus red and taste sour. Bases turn red litmus blue and feel soapy. A neutral solution does not change litmus.",
             "Acids react with metals to release hydrogen gas. Bases react with acids to form salt and water in a neutralisation reaction."]
    r = await upload(client, P, pdf=make_pdf(pages), title="Science 6", subject="science", child_id=kid["id"])
    assert r.status_code == 201, r.text


async def _done():
    await asyncio.gather(*list(ws._PENDING))


AI = {"title": "Acids and bases worksheet", "questions": [
    {"type": "objective", "text": "Which colour does blue litmus turn in an acid?", "options": ["Red", "Green", "Yellow", "Stays blue"], "answer": "A. Red", "marks": 1, "bloom": "remember", "skills": ["recall of indicators"]},
    {"type": "reasoning", "text": "Why does a neutral solution not change the colour of litmus?", "answer": "It is neither acidic nor basic", "marks": 3, "bloom": "analyze", "skills": ["cause and effect"]},
]}


@pytest.mark.asyncio
async def test_a_worksheet_is_written_from_the_named_chapter(client: AsyncClient, db: AsyncSession, monkeypatch):
    _, P, kid, T = await family(client, db)
    await _book(client, P, kid)
    seen = {}

    async def fake(system, user, key, timeout):
        seen["user"], seen["system"] = user, system
        return AI

    monkeypatch.setattr("app.services.practice_service._call_generate_llm", fake)
    r = await client.post(f"{V1}/worksheets/chapter", headers=P, json={"query": "worksheet for science chapter 2, 6 questions"})
    assert r.status_code == 202, r.text
    wid = r.json()["id"]
    assert r.json()["status"] == "making" and r.json()["subject"] == "Science" and r.json()["grade"] == "6"
    await _done()
    assert "Acids turn blue litmus red" in seen["user"] and "Matter is anything" not in seen["user"]       # only chapter 2's text
    assert "exactly 6 questions" in seen["user"] and "Bloom" in seen["system"]
    got = (await client.get(f"{V1}/worksheets/{wid}", headers=P)).json()
    assert got["status"] == "ready" and got["question_count"] == 2 and got["questions"][0]["bloom"] == "remember"
    assert got["questions"][1]["skills"] == ["cause and effect"] and "Acids" in got["chapter"]
    assert [w["id"] for w in (await client.get(f"{V1}/worksheets", headers=P)).json()] == [wid]


@pytest.mark.asyncio
async def test_the_default_is_ten_questions_and_a_chapter_can_be_named(client: AsyncClient, db: AsyncSession, monkeypatch):
    _, P, kid, _ = await family(client, db)
    await _book(client, P, kid)
    seen = {}

    async def fake(system, user, key, timeout):
        seen["user"] = user
        return AI

    monkeypatch.setattr("app.services.practice_service._call_generate_llm", fake)
    r = await client.post(f"{V1}/worksheets/chapter", headers=P, json={"subject": "science", "chapter": "acids and bases"})
    assert r.status_code == 202, r.text
    await _done()
    assert "exactly 10 questions: 4 objective, 2 subjective, 2 reasoning, 2 application" in seen["user"]


@pytest.mark.asyncio
async def test_a_missing_book_or_chapter_is_explained(client: AsyncClient, db: AsyncSession):
    _, P, kid, _ = await family(client, db)
    r = await client.post(f"{V1}/worksheets/chapter", headers=P, json={"query": "worksheet for science chapter 2"})
    assert r.status_code == 404 and r.json()["error"] == "NO_CHAPTER" and "Upload the textbook" in r.json()["message"]
    await _book(client, P, kid)
    r = await client.post(f"{V1}/worksheets/chapter", headers=P, json={"subject": "science", "chapter": "9"})
    assert r.status_code == 404
    assert (await client.post(f"{V1}/worksheets/chapter", headers=P, json={"subject": "science"})).json()["error"] == "NEEDS_CHAPTER"


@pytest.mark.asyncio
async def test_an_ai_failure_is_shown_not_left_making(client: AsyncClient, db: AsyncSession, monkeypatch):
    _, P, kid, _ = await family(client, db)
    await _book(client, P, kid)

    async def fake(system, user, key, timeout):
        return {}

    monkeypatch.setattr("app.services.practice_service._call_generate_llm", fake)
    wid = (await client.post(f"{V1}/worksheets/chapter", headers=P, json={"query": "worksheet science chapter 2"})).json()["id"]
    await _done()
    got = (await client.get(f"{V1}/worksheets/{wid}", headers=P)).json()
    assert got["status"] == "failed" and "try again" in got["error"].lower()


@pytest.mark.asyncio
async def test_a_similar_paper_is_written_from_an_uploaded_pdf_and_a_word_file(client: AsyncClient, db: AsyncSession, monkeypatch):
    _, P, _, _ = await family(client, db)
    seen = []

    async def fake(system, user, key, timeout):
        seen.append((system, user))
        return {"title": "Practice paper: Unit test", "questions": AI["questions"]}

    monkeypatch.setattr("app.services.practice_service._call_generate_llm", fake)
    pdf = make_pdf(["Section A. Q1. Name the process by which plants make food. 1 mark. Q2. State two uses of acids in daily life."])
    r = await client.post(f"{V1}/worksheets/model", headers=P, data={"subject": "science", "grade": "6", "count": "8"}, files=[("files", ("paper.pdf", pdf, "application/pdf"))])
    assert r.status_code == 202, r.text
    await _done()
    assert "plants make food" in seen[0][1] and "exactly 8 questions" in seen[0][1] and "different questions" in seen[0][0]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", "<w:document><w:p><w:r><w:t>Q1. Define evaporation and give one example from daily life. (2 marks)</w:t></w:r></w:p></w:document>")
    r = await client.post(f"{V1}/worksheets/model", headers=P, data={"subject": "science"}, files=[("files", ("p.docx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))])
    assert r.status_code == 202, r.text
    await _done()
    assert "about as many questions as the model paper has" in seen[1][1]
    got = (await client.get(f"{V1}/worksheets/{r.json()['id']}", headers=P)).json()
    assert got["status"] == "ready" and got["source"] == "model_paper" and got["title"] == "Practice paper: Unit test"


@pytest.mark.asyncio
async def test_a_bad_model_file_fails_at_once(client: AsyncClient, db: AsyncSession):
    _, P, _, _ = await family(client, db)
    r = await client.post(f"{V1}/worksheets/model", headers=P, files=[("files", ("x.doc", b"\xd0\xcf\x11\xe0 old word", "application/msword"))])
    assert r.status_code == 400 and r.json()["error"] == "UNSUPPORTED_FILE"


@pytest.mark.asyncio
async def test_worksheets_belong_to_one_family_and_only_a_guardian_makes_them(client: AsyncClient, db: AsyncSession, monkeypatch):
    _, P1, kid, T1 = await family(client, db)
    _, P2, _, _ = await family(client, db)
    await _book(client, P1, kid)

    async def fake(system, user, key, timeout):
        return AI

    monkeypatch.setattr("app.services.practice_service._call_generate_llm", fake)
    assert (await client.post(f"{V1}/worksheets/chapter", headers=T1, json={"query": "worksheet science chapter 2"})).status_code == 403
    wid = (await client.post(f"{V1}/worksheets/chapter", headers=P1, json={"query": "worksheet science chapter 2"})).json()["id"]
    await _done()
    assert (await client.get(f"{V1}/worksheets/{wid}", headers=P2)).status_code == 404
    assert (await client.get(f"{V1}/worksheets", headers=P2)).json() == []
    assert (await client.delete(f"{V1}/worksheets/{wid}", headers=P2)).status_code == 404
    assert (await client.delete(f"{V1}/worksheets/{wid}", headers=P1)).status_code == 204


@pytest.mark.asyncio
async def test_a_whatsapp_request_starts_a_worksheet_and_pings_back(client: AsyncClient, db: AsyncSession, monkeypatch, tmp_path):
    from sqlalchemy import select

    from app.models.worksheet import Worksheet
    from tests.test_onboarding import TW_TOKEN, TW_URL, auth, twilio_call, use_settings, verified_parent

    sender, token = await verified_parent(client)
    use_settings(twilio_auth_token=TW_TOKEN, twilio_webhook_url=TW_URL, upload_dir=str(tmp_path), openai_api_key="k", twilio_account_sid="AC1")
    from app.models.teacher import Teacher
    from app.security import create_guardian_token

    mum = (await db.execute(select(Teacher).where(Teacher.phone == sender))).scalar_one()
    kid = (await client.get(f"{V1}/children", headers=auth(token))).json()[0]
    r = await client.post(f"{V1}/textbooks", headers=auth(create_guardian_token(mum.id)), data={"title": "Science 6", "subject": "science", "grade": kid["grade"] or "6", "child_id": kid["id"]},
                          files={"file": ("b.pdf", make_pdf(["Chapter 2 Acids and bases", "Acids turn blue litmus red and taste sour. Bases turn red litmus blue and feel soapy. A neutral solution does not change litmus.",
                                                             "Acids react with metals to release hydrogen gas. Bases react with acids to form salt and water."]), "application/pdf")})
    assert r.status_code == 201, r.text
    sent = []

    async def fake_ai(system, user, key, timeout):
        return AI

    async def fake_send(settings, phone, body):
        sent.append((phone, body))
        return True

    monkeypatch.setattr("app.services.practice_service._call_generate_llm", fake_ai)
    monkeypatch.setattr("app.whatsapp_out.send_whatsapp", fake_send)
    form, headers = twilio_call(sender, text="Please make a worksheet for science chapter 2, 12 questions")
    reply = await client.post(f"{V1}/whatsapp/twilio", data=form, headers=headers)
    assert reply.status_code == 200 and "12 questions" in reply.text and "message you when it" in reply.text
    await _done()
    row = (await db.execute(select(Worksheet).where(Worksheet.parent_id == mum.id))).scalars().one()
    await db.refresh(row)
    assert row.status == "ready" and row.question_count == 2
    assert sent and "is ready" in sent[0][1] and sent[0][0].endswith(sender[-6:])
    # no book for another chapter: told so, nothing half-made
    form, headers = twilio_call(sender, text="make a worksheet for science chapter 7")
    assert "Upload the textbook" in (await client.post(f"{V1}/whatsapp/twilio", data=form, headers=headers)).text
