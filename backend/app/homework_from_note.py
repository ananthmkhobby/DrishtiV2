"""
Turn a school note's tasks into homework, using the family's uploaded textbooks.

  "Maths: solve the odd numbers from questions 2, 3, 5 and 6 of exercise 12 B"
     -> find "Exercise 12 B" in the child's Maths book, take questions 3 and 5 as written there,
        then add a couple of the exercise's other questions as optional extra practice.
  "Biology: read chapter 7 (pg 85-86)"  -> a reading task that says which book and pages.

If no book or exercise matches, the child still gets the school's instruction as written, and the parent is told why.
No AI: everything is read from the book's own text.
"""
import re
import uuid
from dataclasses import dataclass, field

from sqlalchemy import or_, select

from app.models.child import Child
from app.models.textbook import Textbook
from app.school_note import ENHANCE, Task, exercise_label, task_text, task_title

EXTRA_PRACTICE = 2  # other questions from the same exercise, added after the ones the school asked for

_ALIASES = [{"maths", "math", "mathematics"}, {"science", "biology", "physics", "chemistry", "evs"},
            {"english", "grammar", "literature"}, {"social studies", "social science", "sst", "history", "geography", "civics"},
            {"hindi"}, {"computer", "computers", "computer science", "it"}]
_QNUM = re.compile(r"^\s*(?:Q\.?\s*)?(\d{1,3})\s*[.)]\s+(\S.*)$", re.IGNORECASE)
_HEADING = re.compile(r"\bexercise\s*[-:.]?\s*\d{1,2}(?:\.\d+)?\s*[-.]?\s*[A-Za-z]?\b", re.IGNORECASE)


@dataclass
class Found:
    book: Textbook
    page: int                                   # 1-based page where the exercise starts
    asked: list[tuple[int, str]] = field(default_factory=list)   # (number, text) the school asked for
    extra: list[tuple[int, str]] = field(default_factory=list)   # other questions from the same exercise
    missing: list[int] = field(default_factory=list)             # asked for, but not in the book


def same_subject(a: str, b: str) -> bool:
    a, b = a.strip().lower(), b.strip().lower()
    return a == b or a in b or b in a or any(a in g and b in g for g in _ALIASES)


def _exercise_pattern(ex: str) -> re.Pattern:
    if ex == ENHANCE:
        return re.compile(r"let\s+us\s+enhance\s+our\s+learning|end[\s-]+of[\s-]+chapter\s+questions|review\s+questions", re.IGNORECASE)
    m = re.fullmatch(r"(\d{1,2}(?:\.\d+)?)\s*([A-Z]?)", ex.strip().upper())
    num, letter = (m.group(1), m.group(2)) if m else (ex, "")
    tail = rf"\s*[-.]?\s*{letter}\b" if letter else r"\b"
    return re.compile(rf"\bexercise\s*[-:.]?\s*{re.escape(num)}{tail}", re.IGNORECASE)


def _numbered(section: str) -> dict[int, str]:
    out: dict[int, list[str]] = {}
    cur = None
    for ln in section.splitlines():
        if (m := _QNUM.match(ln)):
            cur = int(m.group(1))
            if cur not in out:
                out[cur] = [m.group(2).strip()]
            else:
                cur = None
        elif cur is not None and ln.strip():
            out[cur].append(ln.strip())
    return {n: " ".join(parts)[:4000] for n, parts in out.items()}


def find_exercise(book: Textbook, task: Task) -> Found | None:
    if not task.exercise:
        return None
    pat = _exercise_pattern(task.exercise)
    pages = book.pages_text or []
    for i, text in enumerate(pages):
        m = pat.search(text)
        if not m:
            continue
        section = text[m.end():]
        if (nxt := _HEADING.search(section)):
            section = section[:nxt.start()]
        else:  # the exercise may run on to the next pages, until another exercise starts
            for later in pages[i + 1:i + 4]:
                if (nxt := _HEADING.search(later)):
                    section += "\n" + later[:nxt.start()]
                    break
                section += "\n" + later
        qs = _numbered(section)
        if not qs:
            continue
        want = task.chosen or task.questions
        asked = [(n, qs[n]) for n in want if n in qs] if want else sorted(qs.items())
        rest = [(n, t) for n, t in sorted(qs.items()) if (n, t) not in asked]
        return Found(book, i + 1, asked, rest[:EXTRA_PRACTICE] if want else [], [n for n in want if n not in qs])
    return None


# ─── A chapter or a topic, not a named exercise ───────────────────────────────

CHAPTER_QUESTIONS = 8    # how many of a chapter's questions one homework takes
MAX_CHAPTER_PAGES = 15   # a chapter with no visible end stops here
_CHAPTER_HEAD = re.compile(r"^\s*(?:chapter|unit|lesson)\s*[-:.]?\s*(\d{1,2})\b", re.IGNORECASE | re.MULTILINE)
_SECTION = re.compile(r"\b(?:exercise\s*[-:.]?\s*\d|let\s+us\s+enhance|review\s+questions|end[\s-]+of[\s-]+chapter|questions?\s*:|test\s+yourself|practice\s+questions)", re.IGNORECASE)
_ASKING = re.compile(r"^(?:find|solve|write|what|why|how|name|explain|define|list|calculate|simplify|add|subtract|multiply|divide|compare|"
                     r"describe|give|state|draw|complete|fill|match|identify|convert|express|arrange|round|order|put|choose|circle|underline|label|use|show|make|tell|rewrite|form|count|measure|mark|tick|predict|observe|collect|check|think|discuss|prove|verify|evaluate|determine|differentiate|integrate|factorise|expand|which|who|where|when|is|are|do|does|can)\b|\?$",
                     re.IGNORECASE)
_STOP = {"read", "learn", "solve", "chapter", "unit", "lesson", "the", "and", "from", "page", "pages", "revise", "revision", "write", "complete",
         "exercise", "question", "questions", "prepare", "study", "homework", "your", "this", "that", "with", "about", "also", "number", "topic"}


@dataclass
class ChapterFound:
    book: Textbook
    first: int                     # 1-based first and last page of the chapter
    last: int
    chapter: str | None
    questions: list[tuple[int, str]] = field(default_factory=list)


def _top(text: str) -> str:
    return text[:300]


def _topic_words(t: Task) -> list[str]:
    words = re.findall(r"[A-Za-z]{4,}", t.text.lower())
    return [w for w in dict.fromkeys(words) if w not in _STOP and w != t.subject.lower()]


def _spread(items: list, n: int) -> list:
    """n items spread evenly across the list, in order."""
    if len(items) <= n:
        return items
    return [items[round(i * (len(items) - 1) / (n - 1))] for i in range(n)] if n > 1 else items[:1]


def _span(book: Textbook, task: Task) -> tuple[int, int, str | None] | None:
    """(first page index, last page index, chapter number) for this task, 0-based; None when the book has no such chapter or topic."""
    pages = book.pages_text or []
    if not any(p.strip() for p in pages):
        return None
    start = chapter = None
    if task.chapter:
        want = re.compile(rf"^\s*(?:chapter|unit|lesson)\s*[-:.]?\s*{int(task.chapter)}\b", re.IGNORECASE | re.MULTILINE)
        start = next((i for i, t in enumerate(pages) if want.search(_top(t))), None)
        chapter = task.chapter
    if start is None and task.pages:
        a, b = task.pages
        if 1 <= a <= len(pages):
            return a - 1, min(b, len(pages)) - 1, task.chapter
    if start is None and not task.chapter:
        words = _topic_words(task)

        def score(i: int, t: str) -> tuple[int, int, int, int]:
            head = _CHAPTER_HEAD.search(_top(t))
            line = t[head.start():].split("\n", 1)[0].lower() if head else ""
            return (sum(w in line for w in words), sum(w in _top(t).lower() for w in words), sum(t.lower().count(w) for w in words), -i)

        best = max(((score(i, t), i) for i, t in enumerate(pages)), default=((0, 0, 0, 0), 0)) if words else ((0, 0, 0, 0), 0)
        if best[0][1] >= 1:
            start = best[1]
            if (m := _CHAPTER_HEAD.search(_top(pages[start]))):
                chapter = m.group(1)
    if start is None:
        return None
    end = start
    for j in range(start + 1, min(len(pages), start + MAX_CHAPTER_PAGES)):
        if _CHAPTER_HEAD.search(_top(pages[j])):
            break
        end = j
    return start, end, chapter


def find_chapter(book: Textbook, task: Task) -> ChapterFound | None:
    """The chapter (or topic) a note names, and a spread of its own questions. None when the book has no questions there."""
    span = _span(book, task)
    if span is None:
        return None
    a, b, chapter = span
    text = "\n".join((book.pages_text or [])[a:b + 1])
    parts = _SECTION.split(text)[1:] or [text]      # question sections after an exercise/review heading, else the whole chapter
    qs: dict[int, str] = {}
    for part in parts:
        for n, q in _numbered(part).items():
            if len(q) >= 12 and _ASKING.search(q) and n not in qs:
                qs[n] = q
    if not qs:
        return None
    chosen = _spread(sorted(qs.items()), CHAPTER_QUESTIONS)
    return ChapterFound(book, a + 1, b + 1, chapter, chosen)


async def books_for(db, parent_id: uuid.UUID, kids: list[Child], subject: str) -> list[Textbook]:
    """Books that could hold this subject's homework: the child's own and shared ones, their grade first."""
    ids = [k.id for k in kids]
    q = select(Textbook).where(Textbook.parent_id == parent_id, or_(Textbook.child_id.is_(None), Textbook.child_id.in_(ids)))
    books = [b for b in (await db.execute(q)).scalars() if same_subject(subject, b.subject)]
    grades = {k.grade for k in kids if k.grade}
    return sorted(books, key=lambda b: (b.grade not in grades, b.child_id is None))


@dataclass
class Built:
    homework_ids: list[uuid.UUID] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)   # one human sentence per task, for the reply


async def build(db, parent_id: uuid.UUID, kids: list[Child], tasks: list[Task], due, family) -> Built:
    """Create one homework per task. `family` is the family router module (its HomeworkIn / _create_homework)."""
    child_id = kids[0].id if len(kids) == 1 else None
    built = Built()
    for t in tasks:
        books = await books_for(db, parent_id, kids, t.subject)
        found = next((f for b in books if (f := find_exercise(b, t))), None)
        title = task_title(t)
        chapter = None
        if not t.exercise and not found:
            chapter = next((c for b in books if (c := find_chapter(b, t))), None)
        if chapter:
            label = f"Chapter {chapter.chapter}" if chapter.chapter else " ".join(_topic_words(t)[:3]).title() or "Chapter"
            title = f"{t.subject}: {label}"
            where = f" Open your {chapter.book.title} book, page{'s' if chapter.first != chapter.last else ''} {chapter.first}" + (f" to {chapter.last}" if chapter.first != chapter.last else "") + "."
            qs = [family.QuestionIn(text=task_text(t) + where)] if re.search(r"\b(?:read|learn|revise|study)\b", t.text, re.IGNORECASE) else []
            qs += [family.QuestionIn(text=txt, topic=f"{label}, question {n}") for n, txt in chapter.questions]
            msg = f"{t.subject}: {label}, {len(chapter.questions)} practice questions from {chapter.book.title}, pages {chapter.first}-{chapter.last}"
        elif found:
            qs = [family.QuestionIn(text=txt, topic=f"{exercise_label(t)}, question {n}") for n, txt in found.asked]
            qs += [family.QuestionIn(text=txt, topic=f"Extra practice: {exercise_label(t)}, question {n}") for n, txt in found.extra]
            if not qs:
                found = None
        if chapter:
            pass
        elif found:
            nums = ", ".join(str(n) for n, _ in found.asked)
            msg = f"{t.subject}: {exercise_label(t)}, question{'s' if len(found.asked) > 1 else ''} {nums} (from {found.book.title}, page {found.page})"
            if found.extra:
                msg += f", plus {len(found.extra)} extra practice"
            if found.missing:
                msg += f". Couldn't find question{'s' if len(found.missing) > 1 else ''} {', '.join(map(str, found.missing))} in the book"
        else:
            where = ""
            if t.pages and books:
                where = f" Open your {books[0].title} book, page{'s' if t.pages[0] != t.pages[1] else ''} {t.pages[0]}" + (f" to {t.pages[1]}" if t.pages[0] != t.pages[1] else "") + "."
            elif t.chapter and books:
                where = f" It is in your {books[0].title} book."
            qs = [family.QuestionIn(text=task_text(t) + where)]
            why = (exercise_label(t) + " isn't in " + books[0].title) if t.exercise and books else \
                  (f"no {t.subject} book uploaded yet" if t.exercise else "")
            msg = f"{t.subject}: {title.split(': ', 1)[-1]}" + (f" ({why}: showing the school's words)" if why else "")
        s = await family._create_homework(db, parent_id, family.HomeworkIn(child_id=child_id, title=title, subject=t.subject, due_on=due, questions=qs))
        built.homework_ids.append(s.id)
        built.lines.append(msg)
    return built
