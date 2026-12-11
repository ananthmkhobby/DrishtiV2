import io
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.homework_text import split_questions
from app.main import app
from app.models.teacher import Teacher
from app.security import create_guardian_token, hash_password


def test_numbered_with_continuation_and_header():
    text = "Maths homework\n1. What is 12 + 15?\nShow your working.\n2) Add 1/2 and 1/3\nQ3: Find the area of a 6 by 4 rectangle"
    assert split_questions(text) == [
        "What is 12 + 15? Show your working.", "Add 1/2 and 1/3", "Find the area of a 6 by 4 rectangle",
    ]


def test_whatsapp_prefix_is_stripped():
    text = "[12:30, 5/11/2026] Ms Rao: 1. Spell 'friend'\n[12:31, 5/11/2026] Ms Rao: 2. Spell 'which'"
    assert split_questions(text) == ["Spell 'friend'", "Spell 'which'"]


def test_paragraphs_then_lines_fallback():
    assert split_questions("Write about your pet.\n\nDraw a map of your room.") == [
        "Write about your pet.", "Draw a map of your room."]
    assert split_questions("Read page 12\nAnswer the questions") == ["Read page 12", "Answer the questions"]


def test_caps_and_junk():
    assert split_questions("") == [] and split_questions("   \n  ") == []
    assert len(split_questions("\n".join(f"{i}. question number {i}" for i in range(1, 99)))) == 50


@pytest.fixture
def real_auth():
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, skip_auth=False)
    yield
    app.dependency_overrides.pop(get_settings, None)


@pytest.mark.asyncio
async def test_import_endpoint_text_and_file(client: AsyncClient, db: AsyncSession, real_auth):
    t = Teacher(name="M", email=f"{uuid.uuid4().hex[:8]}@example.com", password_hash=hash_password("x" * 12), is_active=True)
    db.add(t)
    await db.commit()
    H = {"Authorization": f"Bearer {create_guardian_token(t.id)}"}
    r = await client.post("/v1/homework/import", headers=H, data={"title": "From chat", "subject": "Maths", "text": "1. 2+2\n2. 3+3"})
    assert r.status_code == 201 and r.json()["questions"] == 2
    r = await client.post("/v1/homework/import", headers=H, data={"title": "File", "subject": "Maths"},
                          files={"file": ("hw.txt", io.BytesIO(b"1. one thing\n2. another thing"), "text/plain")})
    assert r.status_code == 201 and r.json()["found"] == ["one thing", "another thing"]
    r = await client.post("/v1/homework/import", headers=H, data={"title": "Empty", "subject": "Maths", "text": " "})
    assert r.status_code == 400 and r.json()["error"] == "NO_QUESTIONS"
    r = await client.post("/v1/homework/import", headers=H, data={"title": "Bad", "subject": "Maths"},
                          files={"file": ("x.pdf", io.BytesIO(b"%PDF-1.4 not really"), "application/pdf")})
    assert r.status_code == 400 and r.json()["error"] == "PDF_UNREADABLE"


def test_forwarded_header_line_is_not_used_as_the_title():
    from app.homework_text import guess_meta

    title, subject, _ = guess_meta("*Message from School :*\n1. 3/4 + 1/8\n2. Solve 2x + 3 = 11")
    assert title == "Maths homework" and subject == "Maths"
    assert guess_meta("Fractions practice, due tomorrow\n1. 1/2 + 1/3\n2. 3/4 - 1/8")[0] == "Fractions practice"
