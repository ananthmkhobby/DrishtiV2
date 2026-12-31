"""
Worksheets and practice papers the AI writes for a parent.

Two ways in:
  * from a textbook chapter the parent already uploaded: "make a worksheet for Science chapter 2, 15 questions";
  * from a model worksheet or question paper (image, PDF or Word file): a new paper of the same shape with different questions.

Every question is one of four kinds (objective, subjective, reasoning, application), carries a Bloom's taxonomy level and a few
skill tags, marks, and a model answer. The AI writes from the chapter's own text where there is one. It runs in the background
(a paper takes 20 to 60 seconds), so a WhatsApp reply never waits for it.
"""
from __future__ import annotations

import asyncio
import html
import io
import logging
import re
import uuid
import zipfile
from dataclasses import dataclass, field

from sqlalchemy import select

from app.models.child import Child
from app.models.worksheet import Worksheet
from app.school_note import Task

log = logging.getLogger(__name__)

TYPES = ("objective", "subjective", "reasoning", "application")
BLOOM = ("remember", "understand", "apply", "analyze", "evaluate", "create")
DEFAULT_COUNT = 10
MAX_COUNT = 30
MAX_SOURCE = 16000          # characters of the chapter or model paper given to the AI
_PENDING: set[asyncio.Task] = set()   # keeps a background task alive until it finishes

_SUBJECTS = {
    "science": "Science", "maths": "Maths", "math": "Maths", "mathematics": "Maths", "english": "English", "hindi": "Hindi",
    "social science": "Social Science", "social studies": "Social Science", "social": "Social Science", "sst": "Social Science",
    "history": "History", "geography": "Geography", "civics": "Civics", "physics": "Physics", "chemistry": "Chemistry",
    "biology": "Biology", "evs": "EVS", "computer": "Computer", "kannada": "Kannada",
}
_SUBJECT_RE = re.compile(r"\b(" + "|".join(sorted((re.escape(k) for k in _SUBJECTS), key=len, reverse=True)) + r")\b", re.IGNORECASE)
_KIND = re.compile(r"\b(?:work\s*sheets?|question\s+papers?|test\s+papers?|practice\s+(?:papers?|questions|sheets?)|mock\s+(?:tests?|papers?)|quiz(?:zes)?)\b", re.IGNORECASE)
_VERB = re.compile(r"\b(?:make|create|generate|prepare|build|write|set|give\s+me|need|want|send\s+me|can\s+you|could\s+you|please)\b", re.IGNORECASE)
_COUNT = re.compile(r"(\d{1,2})\s*(?:questions?|qs?\b)|(?:questions?|qs?)\s*[:=-]?\s*(\d{1,2})\b", re.IGNORECASE)
_CHAPTER_NO = re.compile(r"\bch(?:apter|\.)?\s*(?:no\.?)?\s*[-:.]?\s*(\d{1,2})\b", re.IGNORECASE)
_TOPIC_STOP = {"worksheet", "worksheets", "question", "questions", "paper", "papers", "test", "practice", "mock", "quiz", "make", "create",
               "generate", "prepare", "build", "write", "give", "need", "want", "send", "please", "could", "would", "chapter", "about", "with",
               "from", "that", "this", "these", "those", "using", "based", "kindly", "have", "some", "more", "also", "objective", "subjective",
               "reasoning", "application", "bloom", "blooms", "level", "types", "type", "mixed", "default", "the", "for", "and", "on", "of"}


@dataclass
class Request:
    subject: str = ""
    chapter: str | None = None       # a chapter number, when the parent gave one
    topic: str = ""                  # words naming the chapter or topic ("chemical reactions and equations")
    count: int = DEFAULT_COUNT
    child_name: str | None = None


def looks_like_request(text: str) -> bool:
    """A message asking for a worksheet, not a school note that happens to mention one ("Do worksheet 3 on page 12")."""
    return bool(_KIND.search(text) and _VERB.search(text))


def parse_request(text: str, child_names: list[str] | None = None) -> Request:
    req = Request()
    if (m := _COUNT.search(text)):
        req.count = max(1, min(MAX_COUNT, int(m.group(1) or m.group(2))))
    if (m := _SUBJECT_RE.search(text)):
        req.subject = _SUBJECTS[m.group(1).lower()]
    if (m := _CHAPTER_NO.search(text)):
        req.chapter = m.group(1)
    for n in child_names or []:
        if n and re.search(rf"\b{re.escape(n)}\b", text, re.IGNORECASE):
            req.child_name = n
    cleaned = _COUNT.sub(" ", _CHAPTER_NO.sub(" ", _SUBJECT_RE.sub(" ", text)))
    words = [w for w in re.findall(r"[A-Za-z]{3,}", cleaned.lower()) if w not in _TOPIC_STOP and w != (req.child_name or "").lower()]
    req.topic = " ".join(dict.fromkeys(words))
    return req


def blueprint(n: int) -> dict[str, int]:
    """How many questions of each kind: mostly objective, then equal parts subjective, reasoning and application."""
    if n < 4:
        order = list(TYPES)
        return {t: sum(1 for i in range(n) if order[i % 4] == t) for t in TYPES}
    obj = max(1, round(n * 0.4))
    rest = n - obj
    sub = max(1, round(rest / 3))
    rea = max(1, round(rest / 3))
    app = max(1, rest - sub - rea)
    plan = {"objective": obj, "subjective": sub, "reasoning": rea, "application": app}
    while sum(plan.values()) > n:
        plan[max(plan, key=plan.get)] -= 1
    while sum(plan.values()) < n:
        plan["objective"] += 1
    return plan


_SCHEMA = """Output ONLY a JSON object:
{"title": "<short title>", "questions": [
  {"type": "objective|subjective|reasoning|application",
   "section": "<optional heading such as Section A>",
   "text": "<the question, complete and self-contained>",
   "options": ["<A>", "<B>", "<C>", "<D>"],            // objective only: exactly four, one correct, no "all of the above" tricks
   "answer": "<model answer: for objective the correct option's letter and text; otherwise the key points a good answer covers>",
   "marks": <whole number>,
   "bloom": "remember|understand|apply|analyze|evaluate|create",
   "skills": ["<1 to 3 short skill tags, e.g. 'recall of definitions', 'balancing equations', 'reading data from a table'>"]}
]}"""

_RULES = """Question kinds:
- objective: a multiple-choice question with four options and one correct answer. 1 mark.
- subjective: a short or long written answer ("Define...", "Explain...", "Describe..."). 2 to 5 marks.
- reasoning: asks WHY or HOW, needs the child to explain a cause, compare, or justify. 3 marks.
- application: puts the idea in a new, real-life situation or a small problem the book did not state. 3 to 4 marks.
Bloom's levels: remember (recall), understand (explain in own words), apply (use in a new case), analyze (compare, break down),
evaluate (judge, justify), create (design, propose). Spread the levels sensibly: objective mostly remember and understand; reasoning mostly
understand and analyze; application mostly apply, analyze and evaluate. Tag every question.
Write for the stated grade: plain words, no trick questions, nothing ambiguous. Every answer must be correct. Do not copy a question word for
word from the source. Do not refer to a figure, page or box the child cannot see. Plain text only, no markdown."""


def _system_chapter() -> str:
    return ("You write school worksheets. You are given the text of a textbook chapter. Write questions ONLY on what the chapter covers, so a child who "
            "studied it can answer them.\n\n" + _RULES + "\n\n" + _SCHEMA)


def _system_model() -> str:
    return ("You write a NEW practice paper modelled on a worksheet or question paper a parent uploaded. Keep its shape: the same sections and headings, "
            "the same mix of question kinds and marks, the same level of difficulty and the same topics and style. Write different questions and "
            "different numbers or examples: never copy a question from the model. If the model gives a question count or total marks, match it.\n\n"
            + _RULES + "\n\n" + _SCHEMA)


_OPTION_LABEL = re.compile(r"^\(?[A-Ea-e][\).:]\s+")   # the AI often writes "A) Red": the page adds its own (A)


def _marks(kind: str) -> int:
    return {"objective": 1, "subjective": 3, "reasoning": 3, "application": 4}[kind]


def clean_questions(raw, limit: int) -> list[dict]:
    """The AI's questions, made safe: known kinds and Bloom levels, four options for an objective, sane marks, numbered from 1."""
    out: list[dict] = []
    for q in raw if isinstance(raw, list) else []:
        if not isinstance(q, dict):
            continue
        text = str(q.get("text") or "").strip()
        if len(text) < 8:
            continue
        kind = str(q.get("type") or "").lower().strip()
        kind = kind if kind in TYPES else "subjective"
        options = [_OPTION_LABEL.sub("", str(o).strip()) for o in (q.get("options") or []) if str(o).strip()] if isinstance(q.get("options"), list) else []
        if kind == "objective" and not 3 <= len(options) <= 5:
            kind, options = "subjective", []
        if kind != "objective":
            options = []
        bloom = str(q.get("bloom") or "").lower().strip()
        bloom = bloom if bloom in BLOOM else {"objective": "remember", "subjective": "understand", "reasoning": "analyze", "application": "apply"}[kind]
        skills = [re.sub(r"\s+", " ", str(s)).strip()[:40] for s in (q.get("skills") or []) if str(s).strip()][:3] if isinstance(q.get("skills"), list) else []
        try:
            marks = int(q.get("marks"))
        except (TypeError, ValueError):
            marks = _marks(kind)
        out.append({
            "n": len(out) + 1, "type": kind, "section": str(q.get("section") or "").strip()[:60], "text": text[:900], "options": options[:5],
            "answer": str(q.get("answer") or "").strip()[:900], "marks": marks if 1 <= marks <= 10 else _marks(kind), "bloom": bloom, "skills": skills,
        })
        if len(out) >= limit:
            break
    return out


async def _ask(system: str, user: str, api_key: str) -> dict:
    from app.services.practice_service import _call_generate_llm

    return await _call_generate_llm(system, user, api_key, 120)


async def from_chapter(text: str, req: Request, label: str, grade: str, api_key: str) -> tuple[str, list[dict]]:
    """(title, questions) for the chapter's text. Empty questions when the AI is unavailable or returned nothing usable."""
    plan = blueprint(req.count)
    mix = ", ".join(f"{n} {k}" for k, n in plan.items() if n)
    user = (f"Grade: {grade or 'school'}. Subject: {req.subject or 'school subject'}. Chapter: {label}.\n"
            f"Write exactly {req.count} questions: {mix}.\n\nCHAPTER TEXT:\n{text[:MAX_SOURCE]}")
    data = await _ask(_system_chapter(), user, api_key)
    return (str(data.get("title") or "").strip()[:120] if isinstance(data, dict) else ""), clean_questions(data.get("questions") if isinstance(data, dict) else None, req.count)


async def like_model(model_text: str, count: int | None, subject: str, grade: str, api_key: str) -> tuple[str, list[dict]]:
    ask = f"Write exactly {count} questions." if count else "Write about as many questions as the model paper has."
    user = f"Grade: {grade or 'school'}. Subject: {subject or 'as in the model'}. {ask}\n\nMODEL PAPER:\n{model_text[:MAX_SOURCE]}"
    data = await _ask(_system_model(), user, api_key)
    return (str(data.get("title") or "").strip()[:120] if isinstance(data, dict) else ""), clean_questions(data.get("questions") if isinstance(data, dict) else None, count or MAX_COUNT)


def docx_text(data: bytes) -> str:
    """The words of a .docx: it is a zip, and the text lives in word/document.xml."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml = z.read("word/document.xml").decode("utf-8", "ignore")
    xml = re.sub(r"</w:p>|<w:br\s*/?>|<w:tab\s*/?>", "\n", xml)
    return re.sub(r"\n{3,}", "\n\n", html.unescape(re.sub(r"<[^>]+>", "", xml))).strip()


async def model_paper_text(files: list[tuple[bytes, str]], scan_image) -> str:
    """The text of the uploaded model paper(s). `scan_image(bytes) -> str` reads a photo (the app's own OCR); a scanned PDF is read page by page."""
    from app.exceptions import ACIError
    from app.homework_text import pdf_text

    parts: list[str] = []
    for data, name in files:
        if data[:5] == b"%PDF-":
            text = await asyncio.to_thread(pdf_text, data)
            if len(text.strip()) < 40:        # a scan: no text layer, so read the first pages as pictures
                text = ""
                for img in await asyncio.to_thread(_pdf_page_images, data):
                    text += "\n" + await scan_image(img)
            parts.append(text)
        elif data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n":
            parts.append(await scan_image(data))
        elif data[:2] == b"PK" and (name.lower().endswith(".docx") or b"word/" in data[:4000]):
            parts.append(await asyncio.to_thread(docx_text, data))
        else:
            raise ACIError("UNSUPPORTED_FILE", "Upload a photo (JPG or PNG), a PDF or a Word .docx file. Older .doc files: save as .docx or PDF first.", 400)
    text = "\n\n".join(p.strip() for p in parts if p and p.strip())
    if len(text) < 40:
        raise ACIError("NO_TEXT", "I couldn't read any questions from that file. Try a clearer photo or a text PDF.", 400)
    return text


def _pdf_page_images(data: bytes, pages: int = 4) -> list[bytes]:
    import pdfplumber

    out: list[bytes] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages[:pages]:
            buf = io.BytesIO()
            page.to_image(resolution=150).original.convert("RGB").save(buf, "JPEG", quality=85)
            out.append(buf.getvalue())
    return out


# ---- storing and running --------------------------------------------------------------------------------------------------------------------------

def locate_chapter(books, req: Request):
    """(book, text, label) for the chapter the parent named; None when no uploaded book has it."""
    from app.homework_from_note import _span

    task = Task(subject=req.subject, text=req.topic, chapter=req.chapter)
    best = None
    for b in books:   # books arrive with the child's grade first, so a tie keeps the better-matching book
        hit = _span(b, task)
        if hit and (best is None or hit[4] > best[1][4]):
            best = (b, hit)
    if best is None:
        return None
    book, (a, z, chapter, title, _score, _alt) = best
    text = "\n".join((book.pages_text or [])[a:z + 1]).strip()
    if len(text) < 80:
        return None
    label = (f"Chapter {chapter}" if chapter else "Chapter") + (f": {title}" if title else "")
    if label == "Chapter" and req.topic:
        label = req.topic.title()
    return book, text, label


async def create_row(db, parent_id: uuid.UUID, title: str, subject: str, grade: str, source: str, chapter: str | None = None,
                     child_id: uuid.UUID | None = None) -> Worksheet:
    ws = Worksheet(parent_id=parent_id, child_id=child_id, title=title[:240], subject=subject, grade=grade, chapter=chapter, source=source, status="making", questions=[])
    db.add(ws)
    await db.commit()
    return ws


def run_in_background(ws_id: uuid.UUID, job, on_done=None) -> None:
    """Run `job() -> (title, questions)` and fill the worksheet row in; never raises. `on_done(worksheet)` runs afterwards (a WhatsApp ping)."""
    async def go():
        from app.database import _get_session_factory

        title, questions, error = "", [], None
        try:
            title, questions = await job()
        except Exception as exc:   # a worksheet that fails must say so, not stay "making" forever
            log.warning("worksheet %s failed: %s", ws_id, exc)
            error = "Something went wrong while writing it."
        async with _get_session_factory()() as db:
            ws = await db.get(Worksheet, ws_id)
            if ws is None:
                return
            if questions:
                ws.status, ws.questions, ws.question_count, ws.error = "ready", questions, len(questions), None
                if title and ws.source == "model_paper":
                    ws.title = title[:240]
            else:
                ws.status = "failed"
                ws.error = (error or "The AI could not write this one just now. Please try again in a minute.")[:300]
            await db.commit()
            if on_done:
                try:
                    await on_done(ws)
                except Exception as exc:
                    log.warning("worksheet %s notice failed: %s", ws_id, exc)

    task = asyncio.get_running_loop().create_task(go())
    _PENDING.add(task)
    task.add_done_callback(_PENDING.discard)


async def kids_of(db, parent_id: uuid.UUID) -> list[Child]:
    return list((await db.execute(select(Child).where(Child.parent_id == parent_id).order_by(Child.created_at))).scalars())


async def start_chapter(db, settings, parent_id: uuid.UUID, req: Request, child_id: uuid.UUID | None = None, on_done=None) -> Worksheet:
    """Find the chapter in the parent's uploaded books, make a 'making' row, and write the worksheet in the background."""
    from app.exceptions import ACIError
    from app.homework_from_note import books_for

    kids = await kids_of(db, parent_id)
    if child_id:
        kids = [k for k in kids if k.id == child_id] or kids
    elif req.child_name:
        kids = [k for k in kids if k.name.lower() == req.child_name.lower()] or kids
    if not req.chapter and not req.topic:
        raise ACIError("NEEDS_CHAPTER", "Tell me which chapter, for example: worksheet for Science chapter 2.", 400)
    books = await books_for(db, parent_id, kids, req.subject)
    found = locate_chapter(books, req)
    if found is None:
        raise ACIError("NO_CHAPTER", "I can't find that chapter in your uploaded books. Upload the textbook in Books first, then try again with the chapter number or its name.", 404)
    book, text, label = found
    subject = req.subject or book.subject
    grade = (kids[0].grade if len(kids) == 1 and kids[0].grade else book.grade) or ""
    req.subject = subject
    ws = await create_row(db, parent_id, f"{subject}: {label} worksheet", subject, grade, "chapter", label, kids[0].id if len(kids) == 1 else None)
    from app import llm_client

    api_key = llm_client.effective_chat_api_key(settings)

    async def job():
        return await from_chapter(text, req, label, grade, api_key)

    run_in_background(ws.id, job, on_done)
    return ws


async def start_model(db, settings, parent_id: uuid.UUID, files: list[tuple[bytes, str]], scan_image, subject: str, grade: str,
                      count: int | None, title: str, child_id: uuid.UUID | None = None, on_done=None) -> Worksheet:
    """Read the uploaded model paper now (a bad file should fail at once), then write the similar paper in the background."""
    model_text = await model_paper_text(files, scan_image)
    ws = await create_row(db, parent_id, title or "Practice paper", subject, grade, "model_paper", None, child_id)
    from app import llm_client

    api_key = llm_client.effective_chat_api_key(settings)

    async def job():
        return await like_model(model_text, count, subject, grade, api_key)

    run_in_background(ws.id, job, on_done)
    return ws
