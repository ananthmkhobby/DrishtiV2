"""
Read a school's homework note (the kind forwarded on WhatsApp) into one task per subject. No AI.

  Dear Parent, HW (10-Dec-2026): (VI-A) - BIOLOGY : Read the chapter no - 7 and Hygiene (pg - 85 - 86) Disease.
  MATHS : Solve the odd number from Question 2, 3, 5 and 6 from exercise - 12 B.  Regards, LITTLE FLOWER PUBLIC SCHOOL

becomes two tasks (Biology, Maths) with the chapter, exercise, pages and question numbers pulled out, so each can be
matched to the child's textbook. The header and the sign-off are dropped.
"""
import re
from dataclasses import dataclass, field

# A subject label is a run of capitals before a colon: "MATHS :", "SOCIAL STUDIES:", "ENGLISH -".
# Parents also type them in lower case ("Maths: chapter 5"), so well-known subject names are accepted in any case.
_SUBJECT_WORDS = (r"maths?|mathematics|science|english|hindi|kannada|tamil|telugu|sanskrit|biology|physics|chemistry|social studies|social science|sst|evs|"
                  r"computers?|computer science|history|geography|civics|economics|gk|general knowledge")
_LABEL = re.compile(rf"(?<![A-Za-z])((?i:{_SUBJECT_WORDS})|[A-Z][A-Z &/]{{2,24}}?)\s*:\s*")
_SUBJECT_FIRST = re.compile(rf"^\W*((?i:{_SUBJECT_WORDS}))\b\s*[-–:,]?\s*(.+)$")
_REFERENCE = re.compile(r"\b(?:ch(?:apter|\.)?\s*(?:no\.?)?\s*[-:.]?\s*\d|ex(?:ercise|\.)?\s*[-:.]?\s*\d|p(?:g|ages?|\.)\s*[-:.]?\s*\d|"
                        r"(?:unit|lesson)\s*[-:.]?\s*\d)", re.IGNORECASE)
_NOT_SUBJECT = {"HW", "NOTE", "DATE", "CLASS", "SUB", "PS", "NB", "IMP", "IMPORTANT", "HOMEWORK", "REMINDER"}
_SIGNOFF = re.compile(r"\b(?:regards|thanks|thank you|warm regards|sincerely|best wishes)\b.*$", re.IGNORECASE | re.DOTALL)
_EXERCISE = re.compile(r"\bex(?:ercise|\.)?\s*[-:.]?\s*(\d{1,2}(?:\.\d+)?\s*[-.]?\s*[A-Za-z]?)\b", re.IGNORECASE)
_CHAPTER = re.compile(r"\bch(?:apter|\.)?\s*(?:no\.?)?\s*[-:.]?\s*(\d{1,2})\b", re.IGNORECASE)
_PAGES = re.compile(r"\bp(?:g|ages?|\.)\s*[-:.]?\s*(\d{1,3})\s*(?:[-–to]+\s*(\d{1,3}))?", re.IGNORECASE)
_QUESTIONS = re.compile(r"\bq(?:uestions?|s?\.?)\s*(?:no\.?s?)?\s*[-:.]?\s*((?:\d{1,3}\s*(?:,|and|&|-|–|to)?\s*)+)", re.IGNORECASE)
_NUMBERS = re.compile(r"\d{1,3}")


ENHANCE = "ENHANCE"


@dataclass
class Task:
    subject: str
    text: str                       # the instruction, as the school wrote it
    chapter: str | None = None
    exercise: str | None = None     # "12 B"
    pages: tuple[int, int] | None = None
    questions: list[int] = field(default_factory=list)   # numbers named in the note, e.g. [2, 3, 5, 6]
    pick: str | None = None         # "odd" | "even" when the note says so
    chosen: list[int] = field(default_factory=list)      # questions after applying `pick` (3, 5): shown to the parent to confirm


@dataclass
class Note:
    tasks: list[Task]
    class_hint: str | None = None   # "VI-A"


def _tidy(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip(" .,;:-–")


def _questions(raw: str) -> list[int]:
    if re.search(r"\d\s*(?:-|–|to)\s*\d", raw) and not re.search(r",|\band\b|&", raw):
        a, b = (int(x) for x in _NUMBERS.findall(raw)[:2])
        return list(range(a, b + 1)) if 0 < b - a < 60 else [a, b]
    return [int(x) for x in _NUMBERS.findall(raw)]


def _task(subject: str, text: str) -> Task:
    t = Task(subject=subject.title() if subject else "", text=_tidy(text))
    if m := _EXERCISE.search(text):
        t.exercise = re.sub(r"[\s.-]+", " ", m.group(1)).strip().upper()
    elif re.search(r"enhance\s+our\s+learning|end\s+of\s+chapter|chapter\s+end|review\s+questions", text, re.IGNORECASE):
        t.exercise = ENHANCE  # books like NCERT's Curiosity put their questions under "Let us enhance our learning"
    if m := _CHAPTER.search(text):
        t.chapter = m.group(1)
    if m := _PAGES.search(text):
        a = int(m.group(1)); b = int(m.group(2)) if m.group(2) else a
        t.pages = (a, max(a, b))
    if m := _QUESTIONS.search(text):
        t.questions = _questions(m.group(1))
    low = text.lower()
    t.pick = "odd" if "odd" in low else "even" if re.search(r"\beven\b", low) else None
    t.chosen = [n for n in t.questions if t.pick is None or (n % 2 == 1) == (t.pick == "odd")]
    return t


def parse_note(text: str) -> Note:
    """No tasks means this is not a school note (a numbered question list, a greeting): the caller falls back."""
    flat = " ".join(text.split())
    flat = _SIGNOFF.sub("", flat)
    marks = [m for m in _LABEL.finditer(flat) if m.group(1).strip().upper() not in _NOT_SUBJECT and not m.group(1).strip().isdigit()]
    if not marks:
        # "Science chapter 1", "Maths - exercise 4 B": the subject first, no colon. Or no subject at all ("chapter 5 fractions"): the
        # builder then looks through every book the family has.
        if (m := _SUBJECT_FIRST.match(flat)) and _REFERENCE.search(m.group(2)):
            return Note([_task(m.group(1), m.group(2))])
        if len(flat) <= 300 and _REFERENCE.search(flat):
            return Note([_task("", flat)])
        return Note([])
    head = flat[: marks[0].start()]
    cls = re.search(r"\(([IVX]{1,4}\s*-?\s*[A-Z]?|\d{1,2}\s*-?\s*[A-Z]?)\)", head)
    tasks = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(flat)
        body = flat[m.end():end]
        if len(_tidy(body)) >= 4:
            tasks.append(_task(m.group(1).strip(), body))
    return Note(tasks, cls.group(1).replace(" ", "") if cls else None)


def exercise_label(t: Task) -> str:
    return "Let us enhance our learning" if t.exercise == ENHANCE else f"Exercise {t.exercise}"


def task_title(t: Task) -> str:
    """Short name for the homework list: "Maths: Exercise 12 B", "Biology: Chapter 7"."""
    what = (("Enhance our learning" if t.exercise == ENHANCE else f"Exercise {t.exercise}") if t.exercise else f"Chapter {t.chapter}" if t.chapter
            else f"Pages {t.pages[0]}-{t.pages[1]}" if t.pages and t.pages[0] != t.pages[1] else "Homework")
    return f"{t.subject}: {what}" if t.subject else what


def task_text(t: Task) -> str:
    """What the child reads. Exactly what the school asked, plus the questions worked out from it."""
    extra = f" (that is questions {', '.join(map(str, t.chosen))})" if t.pick and t.chosen else ""
    return f"{t.text}{extra}."
