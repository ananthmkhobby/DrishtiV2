"""
Turn a school note's tasks into homework, using the family's uploaded textbooks.

  "Maths: solve the odd numbers from questions 2, 3, 5 and 6 of exercise 12 B"
     -> find "Exercise 12 B" in the child's Maths book, take questions 3 and 5 as written there,
        then add a couple of the exercise's other questions as optional extra practice.
  "Biology: read chapter 7 (pg 85-86)"  -> a reading task that says which book and pages.

If no book or exercise matches, the child still gets the school's instruction as written, and the parent is told why.
No AI: everything is read from the book's own text.
"""
import math
import re
import uuid
from dataclasses import dataclass, field

from sqlalchemy import or_, select

from app import answer_keys
from app.config import get_settings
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
MAX_CHAPTER_PAGES = 40   # a chapter with no visible end stops here
_CHAPTER_ANY = re.compile(r"^\s*(?:chapter|unit|lesson)\b", re.IGNORECASE | re.MULTILINE)
_CHAPTER_HEAD = re.compile(r"^\s*(?:chapter|unit|lesson)\s*[-:.]?\s*(\d{1,2})\b", re.IGNORECASE | re.MULTILINE)
# Where a chapter's own questions begin. In-text "Questions" boxes are numbered from 1 too, so when an end-of-chapter section exists only it is used.
_STRONG = r"exercises?\s*[-:.]?\s*\d|^\s*exercises?\s*$|let\s+us\s+enhance|review\s+questions|end[\s-]+of[\s-]+chapter|what\s+you\s+have\s+learn[t|ed]+|test\s+yourself|practice\s+questions"
_SECTION = re.compile(rf"\b(?:{_STRONG})", re.IGNORECASE | re.MULTILINE)
_RUN_ON = re.compile(r"\s+(?:Group\s+Activity|Activity\s*\d|Let\s+us\s+(?:recall|explore|enhance)|Figure\s+\d|Fig\.\s*\d|What\s+you\s+have\s+learn)", re.IGNORECASE)
_WEAK_SECTION = re.compile(r"\bquestions?\s*:", re.IGNORECASE)
_ASKING = re.compile(r"^(?:find|solve|write|what|why|how|name|explain|define|list|calculate|simplify|add|subtract|multiply|divide|compare|"
                     r"describe|give|state|draw|complete|fill|match|identify|convert|express|arrange|round|order|put|choose|circle|underline|label|use|show|make|tell|rewrite|form|count|measure|mark|tick|predict|observe|collect|check|think|discuss|prove|verify|evaluate|determine|differentiate|integrate|factorise|expand|which|who|where|when|is|are|do|does|can)\b|\?$",
                     re.IGNORECASE)
_STOP = {"read", "learn", "solve", "chapter", "unit", "lesson", "the", "and", "from", "page", "pages", "revise", "revision", "write", "complete",
         "exercise", "question", "questions", "prepare", "study", "homework", "your", "this", "that", "with", "about", "also", "number", "topic",
         "please", "kindly", "tomorrow", "today", "class", "notebook", "answer", "answers", "have", "will", "make", "they", "them", "then", "what",
         "when", "which", "while", "pages", "done", "carefully", "properly", "neatly", "dear", "parent", "ward", "school", "regards"}


@dataclass
class ChapterFound:
    book: Textbook
    first: int                     # 1-based first and last page of the chapter
    last: int
    chapter: str | None
    questions: list[tuple[int, str]] = field(default_factory=list)
    title: str | None = None       # the chapter's own title when the book shows one: "Chemical Reactions and Equations"
    score: float = 0.0             # how well the keywords matched (higher is better), to choose between books
    alt: str | None = None         # another chapter that matched almost as well, so the parent can be told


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


_WORD = re.compile(r"[a-z]{3,}")
_SECTION_NO = re.compile(r"^\s*(\d{1,2})\.\d+(?:\.\d+)*\s+\S", re.MULTILINE)


def _key(word: str) -> str:
    """A word reduced so that plural, tense and a longer form match: reaction/reactions/reacts all become "reacti"/"react"... by prefix."""
    w = word.lower()
    for suf in ("ations", "ation", "ments", "ment", "ings", "ing", "ies", "es", "s", "ed", "ly"):
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            w = w[: -len(suf)] + ("y" if suf == "ies" else "")
            break
    return w[:6]


def _heading_lines(page: str) -> list[str]:
    """Lines that read like titles: numbered sections ("1.2.2 Decomposition Reaction") and short capitalised lines near the top."""
    out = [ln.strip() for ln in page.splitlines() if re.match(r"^\s*\d{1,2}(?:\.\d+)+\s+[A-Z]", ln)]
    out += [ln.strip() for ln in _top(page).splitlines() if 3 <= len(ln.strip()) <= 50 and not re.search(r"[.?:,]$", ln.strip()) and ln.strip()[:1].isupper()]
    return out


def _segments(pages: list[str]) -> list[tuple[int, int]]:
    """(first, last) page of each chapter, 0-based: a new chapter starts at a "CHAPTER/Unit/Lesson" page or when the section numbers move on."""
    starts, last_no = [0], None
    for i, t in enumerate(pages):
        m = _SECTION_NO.search(t)
        no = m.group(1) if m else None
        if i and (_CHAPTER_ANY.search(_top(t)) or (no and last_no and no != last_no and starts[-1] < i - 1)):   # a new number right after a chapter page is that chapter's own
            starts.append(i)
        if no:
            last_no = no
    return [(a, (starts[j + 1] - 1) if j + 1 < len(starts) else len(pages) - 1) for j, a in enumerate(starts)]


def _chapter_title(first_page: str) -> str | None:
    lines = [ln.strip() for ln in first_page.splitlines() if ln.strip()]
    for i, ln in enumerate(lines[:12]):
        if re.match(r"^(?:chapter|unit|lesson)\b\s*[-:.]?\s*\d{0,2}\s*$", ln, re.IGNORECASE):
            title = []
            for nxt in lines[i + 1:i + 4]:
                if len(nxt) > 45 or re.search(r"[.?:;,]$", nxt):
                    break
                title.append(nxt)
            if title:
                return " ".join(title)
        m = re.match(r"^(?:chapter|unit|lesson)\s*[-:.]?\s*\d{1,2}\s*[-:.]?\s*(\S.{2,45})$", ln, re.IGNORECASE)
        if m:
            return m.group(1).strip()
    return None


def _locate_by_keywords(book: Textbook, words: list[str]) -> tuple[int, int, str | None, str | None, float, str | None] | None:
    """Rank the book's chapters by the keywords: rare words weigh more, a word in a heading counts triple, and a chapter must
    cover at least half of the keywords. Returns (first page, last page, chapter number, title, score, runner-up title)."""
    pages = book.pages_text or []
    keys = list(dict.fromkeys(_key(w) for w in words))
    if not keys or not any(p.strip() for p in pages):
        return None
    toks = [[_key(w) for w in _WORD.findall(p.lower())] for p in pages]
    n = len(pages)
    idf = {k: math.log(1 + n / (1 + sum(k in set(t) for t in toks))) for k in keys}
    heads = [{_key(w) for h in _heading_lines(p) for w in _WORD.findall(h.lower())} for p in pages]
    page_score = [sum(idf[k] * (1 + math.log(t.count(k))) * (3 if k in heads[i] else 1) for k in keys if k in t) for i, t in enumerate(toks)]
    ranked = []
    for a, b in _segments(pages):
        present = {k for i in range(a, b + 1) for k in keys if k in toks[i]}
        if len(present) / len(keys) < 0.5:
            continue
        top = sorted(page_score[a:b + 1], reverse=True)
        ranked.append((top[0] + 0.25 * sum(top[1:3]) + 2 * len(present) / len(keys), a, b))
    if not ranked:
        return None
    ranked.sort(reverse=True)
    score, a, b = ranked[0]
    if score <= 0:
        return None
    chapter = None
    if (m := _CHAPTER_HEAD.search(_top(pages[a]))):
        chapter = m.group(1)
    elif (m := _SECTION_NO.search(pages[min(a + 2, b)])):
        chapter = m.group(1)
    alt = None
    if len(ranked) > 1 and ranked[1][0] >= 0.85 * score:
        alt = _chapter_title(pages[ranked[1][1]]) or f"pages {ranked[1][1] + 1}-{ranked[1][2] + 1}"
    return a, b, chapter, _chapter_title(pages[a]), score, alt


def _span(book: Textbook, task: Task) -> tuple[int, int, str | None, str | None, float, str | None] | None:
    """(first page, last page, chapter number, title, keyword score, runner-up title), pages 0-based; None when the book has no such
    chapter, topic or page range. A chapter number or page range is trusted first; keywords find the chapter when there is neither
    (or when the number cannot be found in the book)."""
    pages = book.pages_text or []
    if not any(p.strip() for p in pages):
        return None
    start = chapter = None
    if task.chapter:
        want = re.compile(rf"^\s*(?:chapter|unit|lesson)\s*[-:.]?\s*{int(task.chapter)}\b", re.IGNORECASE | re.MULTILINE)
        start = next((i for i, t in enumerate(pages) if want.search(_top(t))), None)
        if start is None:   # the number is often a picture in the PDF: look for its sections instead ("1.1 ...", "1.2.2 ...")
            sect = re.compile(rf"^\s*{int(task.chapter)}\.\d+(?:\.\d+)*\s+[A-Z]", re.MULTILINE)
            hit = next((i for i, t in enumerate(pages) if sect.search(t)), None)
            if hit is not None:
                start = 0 if hit <= 2 else hit
        chapter = task.chapter
    if start is None and task.pages:
        a, b = task.pages
        if 1 <= a <= len(pages):
            return a - 1, min(b, len(pages)) - 1, task.chapter, None, 0.0, None
    if start is None:   # no usable number or pages: find the chapter by what the note is about
        if (hit := _locate_by_keywords(book, _topic_words(task))):
            return hit
        return None
    end = start
    for j in range(start + 1, min(len(pages), start + MAX_CHAPTER_PAGES)):
        if _CHAPTER_ANY.search(_top(pages[j])):
            break
        end = j
    return start, end, chapter, _chapter_title(pages[start]), 0.0, None


def find_chapter(book: Textbook, task: Task) -> ChapterFound | None:
    """The chapter (or topic) a note names, and a spread of its own questions. None when the book has no questions there."""
    span = _span(book, task)
    if span is None:
        return None
    a, b, chapter, title, score, alt = span
    text = "\n".join((book.pages_text or [])[a:b + 1])
    parts = _SECTION.split(text)[1:] or _WEAK_SECTION.split(text)[1:] or [text]   # after an exercise/review heading, else the whole chapter
    qs: dict[int, str] = {}
    for part in parts:
        for n, q in _numbered(part).items():
            q = _RUN_ON.split(q)[0].strip()    # a question ends where the book's next box begins ("Group Activity ...")
            if len(q) >= 12 and _ASKING.search(q) and n not in qs:
                qs[n] = q
    if not qs:
        return None
    chosen = _spread(sorted(qs.items()), CHAPTER_QUESTIONS)
    return ChapterFound(book, a + 1, b + 1, chapter, chosen, title, score, alt)


async def books_for(db, parent_id: uuid.UUID, kids: list[Child], subject: str) -> list[Textbook]:
    """Books that could hold this subject's homework: the child's own and shared ones, their grade first."""
    ids = [k.id for k in kids]
    q = select(Textbook).where(Textbook.parent_id == parent_id, or_(Textbook.child_id.is_(None), Textbook.child_id.in_(ids)))
    books = [b for b in (await db.execute(q)).scalars() if not subject or same_subject(subject, b.subject)]
    grades = {k.grade for k in kids if k.grade}
    return sorted(books, key=lambda b: (b.grade not in grades, b.child_id is None))


@dataclass
class Built:
    homework_ids: list[uuid.UUID] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)   # one human sentence per task, for the reply


def _book_text(book: Textbook, first: int, last: int) -> str:
    """The book's own words for pages first..last (1-based), what the answer keys are written from."""
    return "\n".join((book.pages_text or [])[max(0, first - 1):last])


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
            hits = [c for b in books if (c := find_chapter(b, t))]
            chapter = max(hits, key=lambda c: c.score) if hits else None
        if not t.subject and (chapter or found):   # the note named no subject: the book it was found in tells us
            t.subject = (chapter.book if chapter else found.book).subject.title()
            title = task_title(t)
        if chapter:
            label = (f"Chapter {chapter.chapter}" if chapter.chapter else "Chapter") + (f": {chapter.title}" if chapter.title else "")
            if label == "Chapter":
                label = " ".join(_topic_words(t)[:3]).title() or "Chapter"
            title = f"{t.subject}: {label}"
            where = f" Open your {chapter.book.title} book, page{'s' if chapter.first != chapter.last else ''} {chapter.first}" + (f" to {chapter.last}" if chapter.first != chapter.last else "") + "."
            qs = [family.QuestionIn(text=task_text(t) + where)] if re.search(r"\b(?:read|learn|revise|study)\b", t.text, re.IGNORECASE) else []
            qs += [family.QuestionIn(text=txt, topic=f"{label}, question {n}") for n, txt in chapter.questions]
            msg = f"{t.subject}: {label}, {len(chapter.questions)} practice questions from {chapter.book.title}, pages {chapter.first}-{chapter.last}"
            if chapter.alt:
                msg += f" (this also fits \"{chapter.alt}\", so check it is the right chapter)"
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
        # The book's questions have no answers: write a key for each from the book's own text, in the background.
        src = (_book_text(chapter.book, chapter.first, chapter.last) if chapter else
               _book_text(found.book, max(1, found.page - 4), found.page + 1) if found else "")
        from app import llm_client

        answer_keys.schedule(s.id, src, llm_client.effective_chat_api_key(get_settings()), t.subject, (kids[0].grade if len(kids) == 1 else None))
        built.lines.append(msg)
    return built
