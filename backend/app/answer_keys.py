"""
Answer keys for questions that came out of a textbook. A book's questions have no worked solutions, so the grader had nothing
to check a child's answer against and could pass a wrong but plausible one. Here the AI writes a key (steps, final answer,
common mistakes) FROM THE BOOK'S OWN CHAPTER TEXT, so the answer matches what the child was taught.

It runs after the homework exists (a WhatsApp reply must not wait for it): the child can start at once, and the key fills in
within a minute. A question that gets no key behaves exactly as before.
"""
import asyncio
import logging
import re
import uuid

from sqlalchemy import select

from app.models.practice_question import PracticeQuestion
from app.models.textbook import Textbook

log = logging.getLogger(__name__)

MAX_CONTEXT = 9000        # characters of the book given to the AI
_PENDING: set[asyncio.Task] = set()   # keeps a background task alive until it finishes

_SYSTEM = """You write the ANSWER KEY for school questions, for a tool that checks a child's handwritten work against it.
A separate system grades the child, so your key must be CORRECT. If you are not sure of an answer, leave it out rather than guess.

You are given the textbook's own text for the chapter. Answer from it, in the words and method the book teaches. Where the book
does not cover a question, use standard school knowledge for that grade and subject. Never contradict the book.

For each question give:
- "answer_domain": "numeric" or "algebraic" only when the answer is a specific number or expression; "conceptual" for explanations
  and reasons; "diagram" for drawings; "other" otherwise. Chemical equations are "other".
- "solution_steps": the ordered steps or key points a correct answer contains, each one short, as a child would write it.
  For a conceptual question these are the essential points (2 to 5). For an equation, the balanced equation with states if the book uses them.
- "final_answer": the short canonical answer in plain text.
- "common_mistakes": 0 to 3 typical wrong answers or misconceptions for this question.
When a question has parts (a), (b), (c)..., the key must cover EVERY part, one step per part, and the final answer must give each part.
If a question is unclear, incomplete, or refers to a figure you cannot see, return null for it.

Output ONLY a JSON object: {"keys": [ {"index": <number from the list>, "answer_domain": "...", "solution_steps": ["..."], "final_answer": "...", "common_mistakes": ["..."]} ]}
No markdown fences, no other text."""


def _prompt(questions: list[str], subject: str | None, grade: str | None, context: str) -> str:
    listing = "\n".join(f"{i}. {q}" for i, q in enumerate(questions, 1))
    return (f"Subject: {subject or 'general'}. Grade: {grade or 'school'}.\n\nTEXTBOOK TEXT:\n{context[:MAX_CONTEXT]}\n\n"
            f"QUESTIONS:\n{listing}\n\nWrite the answer key for each question.")


def clean_keys(raw: object, count: int) -> dict[int, dict]:
    """The AI's answer, checked and tidied: {question index (1-based): {domain, steps, final, mistakes}}. Unusable entries are dropped."""
    out: dict[int, dict] = {}
    entries = raw.get("keys") if isinstance(raw, dict) else None
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        i = e.get("index")
        final = str(e.get("final_answer") or "").strip()
        steps = [str(x).strip() for x in (e.get("solution_steps") or []) if str(x).strip()][:8]
        if not isinstance(i, int) or not 1 <= i <= count or i in out or not final or not steps:
            continue
        domain = e.get("answer_domain") if e.get("answer_domain") in ("numeric", "algebraic", "conceptual", "diagram", "other") else "other"
        out[i] = {"domain": domain, "steps": steps, "final": final[:500],
                  "mistakes": [str(x).strip() for x in (e.get("common_mistakes") or []) if str(x).strip()][:3]}
    return out


COMPETITIVE = ("JEE", "IIT", "NEET", "OLYMPIAD")
UNVERIFIED_NOTE = "This answer was worked out by an AI and may be wrong. Please check it with your teacher or an answer book."


def competitive(grade: str | None, subject: str | None = None) -> bool:
    """JEE-level work, where one AI pass is not trustworthy: an exam name in the grade, or class 11 and above."""
    g = (grade or "").upper()
    if any(x in g for x in COMPETITIVE):
        return True
    m = re.search(r"\d+", g)
    return bool(m and int(m.group()) >= 11)


def is_unverified(question) -> bool:
    return isinstance(question.final_answer, dict) and question.final_answer.get("verified") is False


def final_dict(k: dict, grade: str | None, subject: str | None) -> dict:
    """What to store as the question's final_answer. At competitive level an AI-made key is marked unverified, with how many runs agreed."""
    out: dict = {"text": k["final"]}
    if competitive(grade, subject):
        out["verified"] = False
        if k.get("agreement"):
            out["agreement"] = k["agreement"]
    return out


_NUM = re.compile(r"-?\d+(?:\.\d+)?(?:/\d+)?")


def _same(a: str, b: str) -> bool:
    na, nb = _NUM.findall(a), _NUM.findall(b)
    if na and nb:
        return na[:len(nb)] == nb[:len(na)]   # "13/5 (2.6)" and "13/5" are the same answer
    squash = lambda t: re.sub(r"[^a-z0-9]", "", t.lower())
    return squash(a) == squash(b)


async def generate_keys(questions: list[str], subject: str | None, grade: str | None, context: str, api_key: str, votes: int = 1) -> dict[int, dict]:
    """With votes > 1 the keys are made that many times and a question only keeps a key when a majority of runs gave the same final answer
    (recorded as k["agreement"], for example "2/3"). One AI pass is wrong on hard questions often enough that it must not stand alone."""
    from app.services.practice_service import _call_generate_llm

    if not questions or not api_key:
        return {}

    async def once() -> dict[int, dict]:
        data = await _call_generate_llm(_SYSTEM, _prompt(questions, subject, grade, context), api_key, 90)
        return clean_keys(data, len(questions))

    if votes <= 1:
        return await once()
    runs = [r for r in await asyncio.gather(*(once() for _ in range(votes)), return_exceptions=True) if isinstance(r, dict)]
    need = votes // 2 + 1
    out: dict[int, dict] = {}
    for i in range(1, len(questions) + 1):
        groups: list[list[dict]] = []
        for r in runs:
            k = r.get(i)
            if not k:
                continue
            for g in groups:
                if _same(g[0]["final"], k["final"]):
                    g.append(k)
                    break
            else:
                groups.append([k])
        best = max(groups, key=len, default=None)
        if best and len(best) >= need:
            out[i] = {**best[0], "agreement": f"{len(best)}/{votes}"}
    return out


async def fill_keys(homework_id: uuid.UUID, context: str, api_key: str, subject: str | None = None, grade: str | None = None) -> int:
    """Write keys onto the homework's questions that have none. Returns how many got one. Never raises: a failure leaves them as they were."""
    from app.database import _get_session_factory

    try:
        async with _get_session_factory()() as db:
            qs = list((await db.execute(
                select(PracticeQuestion).where(PracticeQuestion.session_id == homework_id)
                .order_by(PracticeQuestion.position)
            )).scalars())
            qs = [q for q in qs if not q.final_answer and not q.expected_solution_graph]   # filtered here: a JSON column's None can be stored as JSON null
            if not qs:
                return 0
            keys = await generate_keys([q.text for q in qs], subject, grade, context, api_key, votes=3 if competitive(grade, subject) else 1)
            for i, q in enumerate(qs, 1):
                k = keys.get(i)
                if not k:
                    continue
                q.answer_domain = k["domain"]
                q.expected_solution_graph = [{"label": "from the textbook", "steps": [{"step": s, "description": None} for s in k["steps"]]}]
                q.final_answer = final_dict(k, grade, subject)
                q.known_misconceptions = [{"code": f"key-{n + 1}", "description": m} for n, m in enumerate(k["mistakes"])]
            await db.commit()
            log.info("answer keys: %d of %d written for homework %s", len(keys), len(qs), homework_id)
            return len(keys)
    except Exception as exc:   # background work: log it, never break the homework
        log.warning("answer keys failed for homework %s: %s", homework_id, exc)
        return 0


def schedule(homework_id: uuid.UUID, context: str, api_key: str, subject: str | None = None, grade: str | None = None) -> None:
    """Fire and forget. Does nothing without an AI key or without book text to ground the answers in."""
    if not api_key or not context.strip():
        return
    task = asyncio.get_running_loop().create_task(fill_keys(homework_id, context, api_key, subject, grade))
    _PENDING.add(task)
    task.add_done_callback(_PENDING.discard)


# ─── A key found on demand, and an explanation that gets simpler each time it is asked for ────────────────────────

_WORDS = re.compile(r"[a-z]{4,}")


def book_context(books: list[Textbook], question_text: str, pages: int = 3) -> str:
    """The few book pages that share the most words with the question, in book order: what its answer is grounded in."""
    words = set(_WORDS.findall(question_text.lower()))
    best: tuple[int, Textbook, int] | None = None
    for b in books:
        for i, page in enumerate(b.pages_text or []):
            score = len(words & set(_WORDS.findall(page.lower())))
            if score and (best is None or score > best[0]):
                best = (score, b, i)
    if best is None:
        return ""
    _, b, i = best
    return "\n".join((b.pages_text or [])[max(0, i - 1):i + pages - 1])


async def ensure_key(db, question: PracticeQuestion, parent_id: uuid.UUID | None, api_key: str, grade: str | None = None) -> bool:
    """Make sure this question has an answer key, writing one now if it has none. True when it has a key afterwards.
    Used when the background job has not reached it yet, or the question did not come from a book at all."""
    if question.final_answer or question.expected_solution_graph:
        return True
    if not api_key:
        return False
    books = list((await db.execute(select(Textbook).where(Textbook.parent_id == parent_id))).scalars()) if parent_id else []
    books = [b for b in books if not question.subject or not b.subject or b.subject.lower()[:4] == question.subject.lower()[:4]]
    keys = await generate_keys([question.text], question.subject, grade, book_context(books, question.text), api_key,
                               votes=3 if competitive(grade, question.subject) else 1)
    k = keys.get(1)
    if not k:
        return False
    question.answer_domain = k["domain"]
    question.expected_solution_graph = [{"label": "worked out by the AI", "steps": [{"step": x, "description": None} for x in k["steps"]]}]
    question.final_answer = final_dict(k, grade, question.subject)
    question.known_misconceptions = [{"code": f"key-{n + 1}", "description": m} for n, m in enumerate(k["mistakes"])]
    await db.commit()
    return True


MAX_EXPLANATIONS = 4

_EXPLAIN_SYSTEM = """You are a kind teacher helping a school child who does not understand an answer. You are given the question, the
correct answer and steps (these are right: never change or contradict them), and the explanations the child has already been given.

Write ONE new explanation:
- Level 1 (no earlier explanation): say clearly WHY the answer is right, step by step, in words a child of that grade knows.
- Level 2 and later: the child did NOT understand the last explanation. Do not repeat it. Use simpler, shorter words, one idea at a
  time, and one everyday example or comparison from a child's life (food, play, school, home). Level 3 and 4: even simpler, as if
  to a much younger child, with a tiny picture-in-words.
Keep to 4 short sentences at most. Plain text, no lists, no markdown. Do not add new facts that are not needed.

Output ONLY JSON: {"explanation": "..."}"""


async def explain(question: PracticeQuestion, grade: str | None, previous: list[str], api_key: str) -> str | None:
    from app.services.practice_service import _call_generate_llm

    steps = [x.get("step") for g in (question.expected_solution_graph or [])[:1] for x in g.get("steps", []) if x.get("step")]
    earlier = "\n".join(f"Explanation {i}: {t}" for i, t in enumerate(previous[-3:], 1)) or "(none yet)"
    user = (f"Grade: {grade or 'school'}. Level: {len(previous) + 1}.\nQuestion: {question.text}\n"
            f"Correct answer: {(question.final_answer or {}).get('text', '')}\nSteps: {'; '.join(steps)}\n"
            f"Earlier explanations:\n{earlier}")
    data = await _call_generate_llm(_EXPLAIN_SYSTEM, user, api_key, 40)
    text = str(data.get("explanation") or "").strip() if isinstance(data, dict) else ""
    return text[:700] or None
