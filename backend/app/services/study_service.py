"""
"Read this page" mode and on-demand hints.

A child scans a textbook or notebook page; we read all of it once and keep it as context. Then the child
asks questions (typed or spoken) and the tutor NEVER states the answer. It guides with questions until the
child reasons their way there. Two independent calls enforce that: one writes the reply, a second (separate)
one checks whether the reply gave the answer away, and a leak is rewritten once and then replaced by a safe
generic nudge. (Same "never trust one pass" rule the homework hints follow.)

Storage reuses PracticeTutorMessage (append-only) with these roles, so no schema change is needed:
  page    JSON of what was read from one scanned page
  student / tutor   the conversation
  reset   everything before this row is a previous study session
  hint    one "ask for a hint" request on a homework question (counted to step the hint up)
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone

import cv2
import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import ai_usage
from app.exceptions import ACIError
from app.services import answer_guard, subject_profiles
from app.models.practice_tutor_message import PracticeTutorMessage
from app.ocr import practice_engine

logger = logging.getLogger(__name__)

_JSON = re.compile(r"\{.*\}", re.DOTALL)
MAX_CONTEXT_CHARS = 14000
MAX_HISTORY_TURNS = 14
MIN_PAGE_CHARS = 25

_SAFE_NUDGE = "Let's think it through together. Tell me how you're thinking about it so far, and what you notice on the page."


def _json(content: str) -> dict | None:
    m = _JSON.search(content or "")
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except (json.JSONDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ─── reading a page ─────────────────────────────────────────────────────────

_PAGE_PROMPT = """You are reading ONE page a student is studying, photographed by a camera \
(a textbook, notebook or worksheet page). Read ALL of it, in reading order.

Output ONLY a JSON object:
{
  "title": "<the page's heading, or a short descriptive title>",
  "subject": "<Maths | Science | English | Social Studies | ... or null>",
  "summary": "<2-3 plain sentences saying what this page teaches, for a child>",
  "content": "<the page's full text, in reading order. Keep headings, definitions, examples, questions and formulas, written in plain text. Do not summarise here: transcribe.>",
  "key_terms": [{"term": "<word or idea>", "meaning": "<what the page says it means>"}],
  "figures": ["<one short factual description of each diagram, table, graph or picture, with its labels>"]
}

RULES:
- Transcribe only what is on the page. Never add facts that are not there.
- Put at most 8 items in key_terms. Use an empty list when there are none.
- If a part is unreadable (blur, glare, cut off), skip it. Do not guess.
- If there is no readable text at all, return "content": "".
- Output ONLY the JSON object."""


async def extract_page(image_bgr: np.ndarray, api_key: str, timeout_sec: int = 60) -> dict:
    """What is on the page, or raises ACIError. Never returns an empty page."""
    if not api_key:
        raise ACIError("AI_UNAVAILABLE", "The AI connection isn't set up, so I can't read pages yet.", 503)
    try:
        from app import llm_client

        b64 = practice_engine.encode_for_vision(image_bgr)
        client = llm_client.get_chat_client(api_key)
        model = llm_client.resolve_chat_model("gpt-4o", vision=True)
        resp = await client.chat.completions.create(
            model=model, temperature=0, timeout=timeout_sec, max_tokens=4000,
            response_format={"type": "json_object"},
            messages=[{"role": "user", "content": [
                {"type": "text", "text": _PAGE_PROMPT},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}", "detail": "high"}},
            ]}],
        )
        ai_usage.record("read_page", model, resp)
        data = _json(resp.choices[0].message.content or "")
    except ACIError:
        raise
    except Exception as exc:
        logger.warning("extract_page failed: %s", exc)
        raise ACIError("AI_UNAVAILABLE", "I couldn't reach my AI helper to read that page. Try again in a moment.", 503) from exc

    content = str((data or {}).get("content") or "").strip()
    if len(content) < MIN_PAGE_CHARS:
        raise ACIError("PAGE_UNREADABLE", "I couldn't read a page there. Hold it flat, close and well lit, and try again.", 422)
    terms = [
        {"term": str(t.get("term", "")).strip(), "meaning": str(t.get("meaning", "")).strip()}
        for t in ((data or {}).get("key_terms") or []) if isinstance(t, dict) and t.get("term")
    ][:8]
    return {
        "title": str((data or {}).get("title") or "This page").strip()[:200],
        "subject": ((data or {}).get("subject") or None),
        "summary": str((data or {}).get("summary") or "").strip(),
        "content": content,
        "key_terms": terms,
        "figures": [str(f).strip() for f in ((data or {}).get("figures") or []) if str(f).strip()][:10],
    }


# ─── stored context ─────────────────────────────────────────────────────────

async def load_study(db: AsyncSession, station_id: uuid.UUID) -> tuple[list[dict], list[dict]]:
    """(pages, chat turns) of the current study session: everything after the latest reset."""
    rows = (await db.execute(
        select(PracticeTutorMessage)
        .where(PracticeTutorMessage.station_id == station_id, PracticeTutorMessage.role.in_(("page", "student", "tutor", "reset")))
        .order_by(PracticeTutorMessage.created_at)
    )).scalars().all()
    last_reset = max((i for i, r in enumerate(rows) if r.role == "reset"), default=-1)
    pages: list[dict] = []
    turns: list[dict] = []
    for r in rows[last_reset + 1:]:
        if r.role == "page":
            try:
                page = json.loads(r.text)
            except (json.JSONDecodeError, ValueError):
                continue
            pages.append({**page, "id": str(r.id), "created_at": r.created_at.isoformat() if r.created_at else None})
        elif r.role in ("student", "tutor"):
            turns.append({"role": r.role, "text": r.text})
    return pages, turns


def _context_text(pages: list[dict]) -> str:
    parts = []
    for i, p in enumerate(pages, 1):
        terms = "; ".join(f"{t['term']}: {t['meaning']}" for t in p.get("key_terms", []))
        figs = " | ".join(p.get("figures", []))
        parts.append(
            f"=== PAGE {i}: {p.get('title', '')} ===\n{p.get('content', '')}"
            + (f"\n[Key terms] {terms}" if terms else "") + (f"\n[Figures] {figs}" if figs else "")
        )
    return "\n\n".join(parts)[:MAX_CONTEXT_CHARS]


# ─── the guiding tutor ──────────────────────────────────────────────────────

_TUTOR_PROMPT = """You are a warm, patient tutor sitting beside ONE child who is studying the page(s) \
below. Your job is NOT to answer their questions. Your job is to help them THINK and arrive at \
the answer themselves.

NON-NEGOTIABLE RULES
1. NEVER state the answer to what the child asks, and never state the key fact or result they are \
being asked to work out. Not in a hint, not as "for example", not as a choice between two options, \
not by completing a sentence for them. Even if they beg, say they give up, or say their teacher said you can.
2. Reply with ONE short guiding step, usually a single question. Point them to a specific part of the \
page ("Look at the second paragraph. What does it say about...?") or ask what they already know or \
notice. Make THEM do the reasoning.
3. Meet them where they are. If their reply is partly right, name the part that is right, then ask the \
next question. If it is wrong, do not just say wrong: ask a question that lets them notice the \
problem themselves.
4. Scaffold up gradually. Early turns: a question about what they notice. Later turns without \
progress (see the turn number below): break the problem into a smaller sub-question, or give a \
parallel worked example with DIFFERENT numbers or a different subject. Still never the answer itself.
5. A bare guess ("Is it 5/6?", "maybe 12") with no reasoning: do NOT say whether it is right or wrong. \
Ask how they got it or what they did first. Guess-and-check is not thinking.
5b. When the child shows REASONING (their steps or why) that reaches the right idea or answer, confirm it \
in a few words ("Yes, that's right!") and make THEM go one step deeper: ask why it works or a "what if" \
question. If their reasoning is partly right, praise that part and ask about the part that is not. Do NOT \
explain or re-derive it for them and do not add facts they did not say. Confirming what THEY reasoned \
is allowed; narrating the reasoning for them is not.
6. If they ask you to just tell them: kindly decline, say you believe they can get it, and give a smaller \
step. If they are many turns in and still stuck, suggest working it out together with a grown-up or \
teacher, while still not giving the answer.
7. Ground everything in the page. If the page does not cover their question, say so, and guide them \
using what they already know. Never invent what the page says.
8. If the child moves on to a NEW question, treat it as turn 1 again.
9. Plain, friendly, age-appropriate words. 1 to 3 short sentences. No lists, no markdown, no emojis.

Output ONLY a JSON object: {"reply": "<what you say to the child>"}"""

_GUARD_PROMPT = """You check a tutor's reply for one thing only: does it GIVE AWAY the answer?

You get the child's latest message, the conversation so far, and the tutor's reply. The reply gives \
the answer away if it states, or makes obvious, the answer or result the child is trying to work out: \
a direct statement, a worked example that is the same problem, completing the key sentence, or \
offering the correct answer among two choices.

The reply does NOT give the answer away if it only asks guiding questions, points to a part of the \
page, or praises. It is also fine for the reply to confirm an answer when the child's OWN message shows \
their reasoning or steps that reach it (they worked it out; confirming is not giving it). A hint that \
still leaves the final step to the child is fine.

The reply DOES give the answer away if it says a bare guess is right or wrong (the child gave only an \
answer, with no reasoning), because that lets them guess and check. It also does if it adds the answer, \
a key fact or the working that the child had not said.

Output ONLY JSON: {"gives_answer": true | false}. If you are unsure, say true."""


async def _chat(api_key: str, system: str, messages: list[dict], model: str, temperature: float, timeout: int = 40, purpose: str = "study", max_tokens: int = 400) -> str:
    from app import llm_client

    client = llm_client.get_chat_client(api_key)
    resolved_model = llm_client.resolve_chat_model(model, vision=False)
    resp = await client.chat.completions.create(
        model=resolved_model, temperature=temperature, timeout=timeout, max_tokens=max_tokens,
        response_format={"type": "json_object"},  # without it the model sometimes answers in plain prose
        messages=[{"role": "system", "content": system}, *messages],
    )
    ai_usage.record(purpose, resolved_model, resp)
    return resp.choices[0].message.content or ""


async def write_reply(context: str, turns: list[dict], question: str, api_key: str, *, stricter: bool = False, subject: str | None = None) -> str:
    n = sum(1 for t in turns if t["role"] == "student") + 1
    p = subject_profiles.profile_for(subject)
    system = (
        _TUTOR_PROMPT
        + f"\n\nSUBJECT: {p.label}. How to question here: {p.tutor_style}"
        + "\n\nTHE PAGE(S) THE CHILD IS STUDYING:\n" + context
        # Per-turn details go LAST: everything above is identical on every turn of a session, so the provider can cache it.
        + f"\n\nThis is the child's message number {n} in this conversation."
        + ("\n\nYOUR PREVIOUS REPLY GAVE THE ANSWER AWAY. Rewrite it as guiding QUESTIONS ONLY, with no answer in it."
           if stricter else "")
    )
    history = [{"role": "assistant" if t["role"] == "tutor" else "user", "content": t["text"]} for t in turns[-MAX_HISTORY_TURNS:]]
    content = await _chat(api_key, system, [*history, {"role": "user", "content": question}], "gpt-4o", 0.3, purpose="tutor_reply")
    data = _json(content)
    if data is not None:
        return str(data.get("reply") or "").strip()
    return content.strip().strip('"')  # plain prose despite JSON mode: still a usable reply


async def gives_answer_away(turns: list[dict], question: str, reply: str, context: str, api_key: str) -> bool:
    """Fails closed: any doubt or error counts as a leak."""
    convo = "\n".join(f"{'Tutor' if t['role'] == 'tutor' else 'Child'}: {t['text']}" for t in turns[-8:])
    user = f"PAGE CONTENT (for reference):\n{context[:6000]}\n\nCONVERSATION SO FAR:\n{convo}\n\nCHILD'S LATEST MESSAGE: {question}\n\nTUTOR'S REPLY: {reply}"
    try:
        out = _json(await _chat(api_key, _GUARD_PROMPT, [{"role": "user", "content": user}], "gpt-4o-mini", 0, timeout=25, purpose="tutor_leak_check"))
    except Exception as exc:
        logger.warning("answer-leak guard unavailable (%s): failing closed", exc)
        return True
    return True if out is None else bool(out.get("gives_answer", True))


async def guided_reply(context: str, turns: list[dict], question: str, api_key: str, subject: str | None = None) -> str:
    """A guiding reply that has passed the leak check. Rewrites once, then falls back to a generic nudge."""
    try:
        reply = await write_reply(context, turns, question, api_key, subject=subject)
        if reply and not await gives_answer_away(turns, question, reply, context, api_key):
            return reply
        reply = await write_reply(context, turns, question, api_key, stricter=True, subject=subject)
        if reply and not await gives_answer_away(turns, question, reply, context, api_key):
            return reply
    except Exception as exc:
        logger.warning("guided_reply failed: %s", exc)
    return _SAFE_NUDGE


async def scan_page(db: AsyncSession, station, image_bytes: bytes, *, api_key: str, replace: bool) -> dict:
    arr = np.frombuffer(image_bytes, np.uint8)
    image = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if image is None:
        raise ACIError("INVALID_IMAGE_TYPE", "That picture couldn't be opened", 400)
    oriented = await practice_engine.orient_page(image, api_key, kind="page")
    page = await extract_page(oriented, api_key)

    from app.services import storage_service

    msg_id = uuid.uuid4()
    image_path = None
    ok, buf = cv2.imencode(".jpg", oriented, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if ok:
        try:
            image_path = await storage_service.save_practice_tutor_image(station.session_id, str(msg_id), buf.tobytes())
        except Exception:
            logger.exception("study: could not keep the scanned page picture, continuing without it")
    t = _now()
    if replace:
        db.add(PracticeTutorMessage(id=uuid.uuid4(), station_id=station.id, role="reset", text="", created_at=t))
        t += timedelta(microseconds=1)
    db.add(PracticeTutorMessage(
        id=msg_id, station_id=station.id, role="page", text=json.dumps(page), image_path=image_path,
        had_image=image_path is not None, created_at=t,
    ))
    await db.commit()
    return {**page, "id": str(msg_id)}


async def ask_about_page(db: AsyncSession, station, question: str, *, api_key: str) -> str:
    pages, turns = await load_study(db, station.id)
    if not pages:
        raise ACIError("NO_PAGE", "Scan a page first, then ask me about it.", 409)
    if not api_key:
        reply = "I can't think right now. The AI connection isn't set up."
    else:
        reply = await guided_reply(_context_text(pages), turns, question, api_key, subject=next((p.get("subject") for p in pages if p.get("subject")), None))
    t = _now()
    db.add(PracticeTutorMessage(id=uuid.uuid4(), station_id=station.id, role="student", text=question, created_at=t))
    db.add(PracticeTutorMessage(id=uuid.uuid4(), station_id=station.id, role="tutor", text=reply, created_at=t + timedelta(microseconds=1)))
    await db.commit()
    return reply


async def reset_study(db: AsyncSession, station_id: uuid.UUID) -> None:
    db.add(PracticeTutorMessage(id=uuid.uuid4(), station_id=station_id, role="reset", text="", created_at=_now()))
    await db.commit()


# ─── "ask for a hint" on a homework question ────────────────────────────────

MAX_HINT_LEVEL = 3  # the button never goes as far as a worked example: after three nudges the child writes something
HINT_COOLDOWN_SEC = 30  # asking again sooner than this just repeats the last hint, so the child tries it first


async def hints_asked(db: AsyncSession, station_id: uuid.UUID, question_id: uuid.UUID) -> int:
    rows = (await db.execute(
        select(PracticeTutorMessage.id).where(
            PracticeTutorMessage.station_id == station_id, PracticeTutorMessage.question_id == question_id,
            PracticeTutorMessage.role == "hint",
        )
    )).scalars().all()
    return len(rows)


async def record_hint(db: AsyncSession, station_id: uuid.UUID, question_id: uuid.UUID, text: str) -> None:
    db.add(PracticeTutorMessage(
        id=uuid.uuid4(), station_id=station_id, question_id=question_id, role="hint", text=text, created_at=_now(),
    ))
    await db.commit()


async def last_hint(db: AsyncSession, station_id: uuid.UUID, question_id: uuid.UUID) -> PracticeTutorMessage | None:
    return (await db.execute(
        select(PracticeTutorMessage).where(
            PracticeTutorMessage.station_id == station_id, PracticeTutorMessage.question_id == question_id,
            PracticeTutorMessage.role == "hint",
        ).order_by(PracticeTutorMessage.created_at.desc()).limit(1)
    )).scalars().first()


# ═══ Shared per-question cache ═══════════════════════════════════════════════
# Same question + same situation = the same answer for every child, produced once.

from sqlalchemy.exc import IntegrityError  # noqa: E402

from app.models.practice_question import PracticeQuestion  # noqa: E402
from app.models.question_ai_cache import QuestionAICache  # noqa: E402


async def cache_get(db: AsyncSession, question_id: uuid.UUID, kind: str, key: str) -> dict | None:
    row = (await db.execute(
        select(QuestionAICache).where(
            QuestionAICache.question_id == question_id, QuestionAICache.kind == kind, QuestionAICache.key == key
        )
    )).scalars().first()
    return row.payload if row else None


async def cache_put(db: AsyncSession, question_id: uuid.UUID, kind: str, key: str, payload: dict) -> None:
    try:
        async with db.begin_nested():  # a savepoint: losing a race to another request must not undo the caller's work
            db.add(QuestionAICache(question_id=question_id, kind=kind, key=key, payload=payload))
        await db.commit()
    except IntegrityError:
        pass  # someone else cached it first; theirs is just as good


def grade_band(grade: int | None) -> str:
    return "any" if grade is None else "young" if grade <= 2 else "middle" if grade <= 5 else "upper" if grade <= 8 else "senior"


_REFERENCE_PROMPT = """Give the correct answer to this homework question, for a hidden answer key. Output ONLY JSON:
{"answer": "<the final answer or key idea, at most 40 words>", "confident": true | false}
Set confident to false if the question is open-ended, has no single right answer, depends on a figure or text you cannot see, or you are not sure."""


async def reference_answer(db: AsyncSession, question: PracticeQuestion, api_key: str) -> str | None:
    """
    The answer to check hints against. The parent's own answer key when there is one; otherwise one the model works
    out ONCE and caches (only when it is confident). Used for leak-checking only, never shown to anyone.
    """
    given = (question.final_answer or {}).get("text") if question.final_answer else None
    if given:
        return str(given)
    hit = await cache_get(db, question.id, "reference_answer", "v1")
    if hit is not None:
        return hit.get("answer") if hit.get("confident") else None
    if not api_key:
        return None
    try:
        out = _json(await _chat(
            api_key, _REFERENCE_PROMPT, [{"role": "user", "content": f"Subject: {question.subject or 'unknown'}\nQuestion: {question.text}"}],
            "gpt-4o", 0, timeout=30, purpose="reference_answer",
        )) or {}
    except Exception as exc:
        logger.warning("reference_answer failed: %s", exc)
        return None
    payload = {"answer": str(out.get("answer") or "").strip(), "confident": bool(out.get("confident")) and bool(out.get("answer"))}
    await cache_put(db, question.id, "reference_answer", "v1", payload)
    return payload["answer"] if payload["confident"] else None


async def hint_for(db: AsyncSession, question: PracticeQuestion, level: int, validation: dict, grade: int | None, settings) -> tuple[str, int]:
    """
    A safe hint, shared: the first request for this (question, level, situation, grade band) pays for it; everyone
    after gets the identical text. A generic fallback hint is never cached, so a later try can do better.
    """
    from app.services import practice_service

    key = f"L{level}|{validation.get('validation_status') or '-'}|{validation.get('misconception_code') or '-'}|{grade_band(grade)}"
    hit = await cache_get(db, question.id, "hint", key)
    if hit:
        return hit["hint"], int(hit.get("level", level))
    from app import llm_client

    chat_key = llm_client.effective_chat_api_key(settings)
    reference = await reference_answer(db, question, chat_key)
    text, effective = await practice_service.generate_safe_hint(
        question, level, validation, grade=grade,
        ollama_base_url=settings.ollama_base_url, ollama_model=settings.ollama_brain_model,
        openai_api_key=chat_key, local_enabled=settings.practice_local_llm_enabled,
        reference=reference,
    )
    if text and text != practice_service.GENERIC_HINT:
        await cache_put(db, question.id, "hint", key, {"hint": text, "level": effective})
    return text, effective


# ═══ Building blocks: go back one step, check the basics, climb back up ═══════

MAX_CHAIN = 3

_PREREQ_PROMPT = """You map the BUILDING BLOCKS under ONE homework question, for a child who is stuck. Output ONLY JSON:
{"skill": "<the main skill this question tests, at most 12 words>",
 "chain": [
  {"skill": "<a prerequisite skill, at most 12 words>",
   "why": "<one friendly sentence: why this block matters for the question>",
   "teach": "<1-2 plain sentences that remind the child of this prerequisite>",
   "check": {"question": "<ONE short question about this prerequisite alone>",
             "kind": "short" | "choice" | "free",
             "answers": ["<accepted answer>", "..."],
             "choices": ["<option>", "..."]}}
 ]}

RULES
- chain[0] is the IMMEDIATE prerequisite: the one skill the child needs, already in hand, to take the first step of the homework question. chain[1] is the prerequisite OF chain[0], and chain[2] of chain[1]. Give 2 or 3 entries, each clearly simpler than the one before.
- A check tests the prerequisite on its own. It must NOT be the homework question, must not contain or imply the homework answer, and must use different numbers, words or examples from the question.
- kind "short": the answer is a number, a word or a short phrase; list 1 to 4 accepted answers in the forms a child might write (for example "5/6", "five sixths"). kind "choice": 3 or 4 choices; answers holds the one correct choice, copied exactly. kind "free": only for language or social-studies items where the child explains in a sentence; answers lists the key ideas.
- "teach" reminds the child of the prerequisite. It never teaches or reveals the answer to the homework question.
- Prefer a prerequisite CONCEPT or TERM the question depends on, tested in this topic's own setting, over an analogy from some other topic. Use a different example only for skills such as a computation or a grammar rule.
- A check that is just the homework question with smaller numbers is NOT a prerequisite: it tests the whole skill again. A prerequisite is something the child must know BEFORE they could start.
- Stay inside the same curriculum, country and topic family as the question. Never borrow an example from another country or period (for an Indian history question, do not ask about American history), and do not ask about a different object than the topic needs.
- Plain words a child of the stated grade can read. Use the subject guidance for what a good building block looks like in this subject.
- If the question needs no real prerequisite (a plain recall question), give a single entry about the one fact or term it depends on.

EXAMPLES OF GOOD AND BAD BLOCKS (for illustration; never copy them)
- Question "Add 2/5 and 1/4". GOOD chain[0]: "finding a common denominator", check "What is a number that both 3 and 4 divide into?"; chain[1]: "equivalent fractions", check "What is 1/2 written with a denominator of 6?". BAD: "Add 1/3 and 1/6" (the same skill again).
- Question "Why do ships float but a steel ball sinks?". GOOD chain[0]: "what density means", check "Which is denser: a stone or a cork?". BAD: "Why does a boat float?" (the question again).
- Question "Why was the Nile important to Egypt?". GOOD chain[0]: "why farming needs a reliable water supply", check "Why can't crops grow well in a very dry desert?". BAD: "Where is the Amazon River?" (a different river, tests nothing the question needs).
- Question "Correct: She go to school". GOOD chain[0]: "what a verb is", check "Which word is the verb: 'The dog runs fast'?". BAD: "Correct: He walk to work" (the same fix again)."""


def _word_overlap(a: str, b: str) -> float:
    ta, tb = set(re.findall(r"[a-z0-9]+", a.lower())), set(re.findall(r"[a-z0-9]+", b.lower()))
    return len(ta & tb) / len(ta | tb) if ta | tb else 0.0


def _clean_chain(data: dict | None, question_text: str = "") -> dict | None:
    """Keep only well-formed building blocks; None when nothing usable came back."""
    if not data or not isinstance(data.get("chain"), list):
        return None
    chain = []
    for b in data["chain"]:
        if len(chain) >= MAX_CHAIN:
            break  # the first MAX_CHAIN USABLE blocks: a malformed early entry does not use up a slot
        if not isinstance(b, dict):
            continue
        chk = b.get("check") if isinstance(b.get("check"), dict) else {}
        q = str(chk.get("question") or "").strip()
        kind = chk.get("kind") if chk.get("kind") in ("short", "choice", "free") else "short"
        answers = [str(a).strip() for a in (chk.get("answers") or []) if str(a).strip()][:4]
        choices = [str(c).strip() for c in (chk.get("choices") or []) if str(c).strip()][:4]
        if not q or not answers or not str(b.get("skill") or "").strip():
            continue
        if question_text and _word_overlap(q, question_text) >= 0.55:
            continue  # a smaller copy of the homework question, not a prerequisite
        if kind == "choice" and (len(choices) < 2 or not any(a.lower() in {c.lower() for c in choices} for a in answers)):
            kind = "short"  # a malformed multiple choice becomes a plain short answer
        chain.append({
            "skill": str(b["skill"]).strip()[:120], "why": str(b.get("why") or "").strip(), "teach": str(b.get("teach") or "").strip(),
            "check": {"question": q, "kind": kind, "answers": answers, "choices": choices if kind == "choice" else []},
        })
    return {"skill": str(data.get("skill") or "").strip()[:160], "chain": chain} if chain else None


async def prereq_map(db: AsyncSession, question: PracticeQuestion, grade: int | None, api_key: str) -> dict:
    """The building blocks under a question: generated once, then shared by every child."""
    key = f"v1|{grade_band(grade)}"
    hit = await cache_get(db, question.id, "prereq_map", key)
    if hit and hit.get("chain"):
        return hit
    if not api_key:
        raise ACIError("AI_UNAVAILABLE", "The AI connection isn't set up, so I can't check building blocks yet.", 503)
    answer = (question.final_answer or {}).get("text") if question.final_answer else None
    user = (
        f"Grade: {grade if grade is not None else 'unknown'}\n"
        f"Question: {question.text}\n"
        + (f"The homework answer (never reveal it or build a check around it): {answer}\n" if answer else "")
        + "\n" + subject_profiles.guidance(question.subject, topic=question.topic)
        + f"\n- A building-block check here looks like: {subject_profiles.profile_for(question.subject).probe_style}"
    )
    ref = answer or await reference_answer(db, question, api_key)
    phrases = answer_guard.answer_phrases(ref, question.text)
    cleaned = None
    for attempt in (0, 1):
        ask = user
        if attempt == 1:  # every block was rejected for naming the answer or copying the homework: say so, once
            ask += ("\n\nYOUR PREVIOUS ATTEMPT WAS REJECTED because its blocks mentioned the answer or repeated the homework."
                    + (f" Do NOT use any of these words anywhere in a block: {', '.join(phrases[:6])}." if phrases else "")
                    + " Choose prerequisites that stay clear of them (for example the idea underneath, not the fact the question asks for).")
        try:
            data = _json(await _chat(api_key, _PREREQ_PROMPT, [{"role": "user", "content": ask}], "gpt-4o", 0, timeout=45, purpose="building_blocks"))
        except Exception as exc:
            logger.warning("prereq_map failed: %s", exc)
            data = None
        cleaned = _clean_chain(data, question.text)
        if cleaned is not None and phrases:
            def clean(b: dict) -> bool:
                blob = " ".join([b["why"], b["teach"], b["check"]["question"], *b["check"]["answers"], *b["check"]["choices"]])
                return not answer_guard.mentions(blob, phrases)  # hard rule: no block may contain the homework answer
            kept = [b for b in cleaned["chain"] if clean(b)]
            cleaned = {**cleaned, "chain": kept} if kept else None
        if cleaned is not None:
            break
    if cleaned is None:
        raise ACIError("AI_UNAVAILABLE", "I couldn't work out the building blocks for this one. Try again in a moment.", 503)
    await cache_put(db, question.id, "prereq_map", key, cleaned)
    return cleaned


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9/.\-]+", "", (text or "").lower())


def _as_number(text: str):
    from fractions import Fraction

    t = (text or "").strip().replace(",", "")
    try:
        return Fraction(t)
    except (ValueError, ZeroDivisionError):
        return None


_JUDGE_PROMPT = """You mark a child's short answer to a check question. Output ONLY JSON: {"correct": true | false}
Be lenient about spelling, capital letters, units written out, and phrasing. Be strict about meaning: the answer must contain the key idea
from the accepted answers. An empty, off-topic or wrong answer is false."""


async def judge_answer(check: dict, answer: str, subject: str | None, api_key: str) -> bool:
    """Mark a building-block answer. Numbers and exact matches are decided with no AI call at all."""
    given = (answer or "").strip()
    accepted = check["answers"]
    kind = check["kind"]
    if kind == "choice":
        choices = check["choices"]
        letter = given[:1].upper() if len(given) == 1 and given.isalpha() else None
        if letter and "ABCD".find(letter) in range(len(choices)):
            given = choices[("ABCD".index(letter))]
    if any(_norm(given) == _norm(a) for a in accepted):
        return True
    g_num = _as_number(given)
    if g_num is not None:
        nums = [n for n in (_as_number(a) for a in accepted) if n is not None]
        if nums:
            return any(g_num == n for n in nums)  # both are numbers: equal or not, no AI needed
    if kind == "choice":
        return False
    if not api_key:
        raise ACIError("AI_UNAVAILABLE", "I can't mark that answer right now. Try again in a moment.", 503)
    p = subject_profiles.profile_for(subject)
    user = f"Subject: {p.label}\nCheck question: {check['question']}\nAccepted answers / key ideas: {'; '.join(accepted)}\nChild's answer: {given[:300]}"
    try:
        out = _json(await _chat(api_key, _JUDGE_PROMPT, [{"role": "user", "content": user}], "gpt-4o-mini", 0, timeout=25, purpose="judge_answer")) or {}
    except Exception as exc:
        logger.warning("judge_answer failed: %s", exc)
        raise ACIError("AI_UNAVAILABLE", "I can't mark that answer right now. Try again in a moment.", 503) from exc
    return bool(out.get("correct"))


def _probe(pm: dict, level: int) -> dict:
    b = pm["chain"][level]
    c = b["check"]
    return {
        "level": level + 1, "of": len(pm["chain"]), "skill": b["skill"], "why": b["why"],
        "question": c["question"], "kind": c["kind"], "choices": c["choices"],
    }


async def _prereq_rows(db: AsyncSession, station_id: uuid.UUID, question_id: uuid.UUID) -> list[dict]:
    rows = (await db.execute(
        select(PracticeTutorMessage).where(
            PracticeTutorMessage.station_id == station_id, PracticeTutorMessage.question_id == question_id,
            PracticeTutorMessage.role == "prereq",
        ).order_by(PracticeTutorMessage.created_at)
    )).scalars().all()
    out = []
    for r in rows:
        try:
            out.append(json.loads(r.text))
        except (json.JSONDecodeError, ValueError):
            continue
    return out


def _current_session(events: list[dict]) -> list[dict]:
    last = max((i for i, e in enumerate(events) if e.get("event") == "result"), default=-1)
    return events[last + 1:]


async def _log(db: AsyncSession, station_id: uuid.UUID, question_id: uuid.UUID, event: dict) -> None:
    db.add(PracticeTutorMessage(
        id=uuid.uuid4(), station_id=station_id, question_id=question_id, role="prereq", text=json.dumps(event), created_at=_now(),
    ))
    await db.commit()


def _open_probe(session: list[dict]) -> int | None:
    """The level of a probe that was asked and not yet answered, else None."""
    asked = [i for i, e in enumerate(session) if e.get("event") == "asked"]
    if not asked:
        return None
    i = asked[-1]
    return None if any(e.get("event") == "answered" for e in session[i + 1:]) else session[i]["level"]


async def step_back_start(db: AsyncSession, station, question: PracticeQuestion, grade: int | None, api_key: str) -> dict:
    pm = await prereq_map(db, question, grade, api_key)
    session = _current_session(await _prereq_rows(db, station.id, question.id))
    open_level = _open_probe(session)
    if open_level is not None and open_level < len(pm["chain"]):
        return {"status": "asked", **_probe(pm, open_level), "message": None}  # idempotent: same probe, no new work
    await _log(db, station.id, question.id, {"event": "asked", "level": 0, "skill": pm["chain"][0]["skill"]})
    return {"status": "asked", **_probe(pm, 0), "message": "Let's check one building block first. It's quick."}


async def step_back_answer(db: AsyncSession, station, question: PracticeQuestion, answer: str, grade: int | None, api_key: str) -> dict:
    pm = await prereq_map(db, question, grade, api_key)
    session = _current_session(await _prereq_rows(db, station.id, question.id))
    level = _open_probe(session)
    if level is None or level >= len(pm["chain"]):
        raise ACIError("NO_PROBE", "There's no building-block question waiting. Tap Check a building block to start one.", 409)
    block = pm["chain"][level]
    correct = await judge_answer(block["check"], answer, question.subject, api_key)
    await _log(db, station.id, question.id, {"event": "answered", "level": level, "skill": block["skill"], "correct": correct, "answer": answer[:200]})
    session = _current_session(await _prereq_rows(db, station.id, question.id))
    checked = [{"skill": e["skill"], "ok": e["correct"]} for e in session if e.get("event") == "answered"]

    if correct:
        if level == 0:  # the immediate prerequisite is in hand: back to the question
            missed = [c["skill"] for c in checked if not c["ok"]]
            await _log(db, station.id, question.id, {"event": "result", "outcome": "refreshed" if missed else "solid", "checked": checked})
            skill = block["skill"][:1].lower() + block["skill"][1:]
            msg = (
                f"You've got {skill}. That's the building block this question uses. "
                f"Now go back to your question: where could you use it in the first step?"
            )
            return {"status": "understood", "correct": True, "message": msg, "teach": None, "checked": checked}
        up = level - 1  # climb back up one step: the deeper block is solid, so re-check the one that builds on it
        await _log(db, station.id, question.id, {"event": "asked", "level": up, "skill": pm["chain"][up]["skill"]})
        return {"status": "asked", "correct": True, "message": "Good. Now the next step up.", "teach": None, "checked": checked, **_probe(pm, up)}

    if level + 1 < len(pm["chain"]):  # not yet: remind them, and step one level further back
        deeper = level + 1
        await _log(db, station.id, question.id, {"event": "asked", "level": deeper, "skill": pm["chain"][deeper]["skill"]})
        return {"status": "asked", "correct": False, "message": "Not quite. Let's go one step further back.", "teach": block["teach"], "checked": checked, **_probe(pm, deeper)}

    await _log(db, station.id, question.id, {"event": "result", "outcome": "gap", "skill": block["skill"], "checked": checked})
    return {
        "status": "gap", "correct": False, "teach": block["teach"], "checked": checked,
        "message": f"{block['skill'][:1].upper()}{block['skill'][1:]} is the part to practise. This is a good one to go through with a grown-up.",
    }


async def building_blocks_for_child(db: AsyncSession, station_ids: list[uuid.UUID]) -> list[dict]:
    """For the parent: which building blocks were checked, and how it went (gap, refreshed, solid)."""
    if not station_ids:
        return []
    rows = (await db.execute(
        select(PracticeTutorMessage, PracticeQuestion.text)
        .join(PracticeQuestion, PracticeQuestion.id == PracticeTutorMessage.question_id, isouter=True)
        .where(PracticeTutorMessage.station_id.in_(station_ids), PracticeTutorMessage.role == "prereq")
        .order_by(PracticeTutorMessage.created_at)
    )).all()
    agg: dict[tuple[str, str], dict] = {}
    for msg, qtext in rows:
        try:
            e = json.loads(msg.text)
        except (json.JSONDecodeError, ValueError):
            continue
        if e.get("event") != "result":
            continue
        outcome = e.get("outcome")
        if outcome == "gap":
            skills = [(e.get("skill") or "", "gap")]
        else:
            first = (e.get("checked") or [{}])[0].get("skill") if e.get("checked") else None
            missed = [c["skill"] for c in (e.get("checked") or []) if not c.get("ok")]
            skills = [(s, "refreshed") for s in missed] or ([(first, "solid")] if first else [])
        for skill, status in skills:
            if not skill:
                continue
            a = agg.setdefault((skill, status), {"skill": skill, "status": status, "times": 0, "question": qtext})
            a["times"] += 1
            a["question"] = qtext
    order = {"gap": 0, "refreshed": 1, "solid": 2}
    return sorted(agg.values(), key=lambda a: (order[a["status"]], -a["times"]))
