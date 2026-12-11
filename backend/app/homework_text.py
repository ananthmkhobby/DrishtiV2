"""Turn pasted homework text (a WhatsApp message, text pulled from a PDF) into question strings. No AI."""
import re
from datetime import date, timedelta

MAX_QUESTIONS = 50
MAX_LEN = 4000

# "[12:30, 5/11/2026] Teacher: ..." and "5/11/26, 12:30 - Teacher: ..." (WhatsApp exports)
_DATE = r"\d{1,2}[/.]\d{1,2}[/.]\d{2,4}"
_TIME = r"\d{1,2}:\d{2}(?::\d{2})?(?:\s?[APap][Mm])?"
_WHATSAPP = re.compile(
    rf"^\s*\[?(?:{_DATE},?\s+{_TIME}|{_TIME},?\s+{_DATE})\]?\s*[-–]?\s*[^:\n]{{1,40}}:\s*"
)
_NUMBERED = re.compile(r"^\s*(?:Q(?:uestion)?\.?\s*)?(\d{1,2})\s*[.):\-]\s+(\S.*)$", re.IGNORECASE)


def split_questions(text: str) -> list[str]:
    lines = [_WHATSAPP.sub("", ln).rstrip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]

    items: list[list[str]] = []
    for ln in lines:
        m = _NUMBERED.match(ln)
        if m:
            items.append([m.group(2).strip()])
        elif items and ln.strip():
            items[-1].append(ln.strip())  # continuation of the previous question
    if len(items) >= 2:
        found = [" ".join(parts) for parts in items]
    else:
        paragraphs = [" ".join(p.split()) for p in re.split(r"\n\s*\n", "\n".join(lines)) if p.strip()]
        found = paragraphs if len(paragraphs) > 1 else [ln.strip() for ln in lines if ln.strip()]
    return [q[:MAX_LEN] for q in found if len(q) >= 3][:MAX_QUESTIONS]


def pdf_text(data: bytes) -> str:
    import io

    import pdfplumber

    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return "\n".join((page.extract_text() or "") for page in pdf.pages[:30])


_SUBJECTS = {
    "Maths": ("math", "fraction", "algebra", "solve", "area", "perimeter", "multipl", "divid", "equation"),
    "Science": ("science", "photosynth", "matter", "plant", "energy", "experiment", "cell"),
    "English": ("english", "spell", "sentence", "noun", "verb", "grammar", "essay", "story"),
}
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_DUE = re.compile(r"\b(?:due|by|submit(?:\s+on)?)\s+(?:on\s+)?(tomorrow|today|%s|(\d{1,2})(?:st|nd|rd|th)?\s+(%s)[a-z]*)" % (
    "|".join(_DAYS), "|".join(_MONTHS)), re.IGNORECASE)


def guess_meta(text: str, today: date | None = None) -> tuple[str, str, date | None]:
    """Best-effort (title, subject, due date) from the homework text. No AI; the guardian can always override."""
    today = today or date.today()
    first = next((_WHATSAPP.sub("", ln).strip() for ln in text.splitlines() if ln.strip()), "")
    title = "" if _NUMBERED.match(first) else re.sub(r"[\s.,;:-]*\b(?:due|by|submit)\b.*$", "", first, flags=re.IGNORECASE)[:60].rstrip(" :-")
    title = title.strip("*_~ ").rstrip(" :-")
    if re.match(r"(?:message|msg|note|notice|homework)?\s*(?:from|by)\b|^(?:dear|hi|hello|good)\b", title, re.IGNORECASE):
        title = ""  # a forwarded header or a greeting, not a name for the homework
    low = text.lower()
    subject = next((name for name, keys in _SUBJECTS.items() if any(k in low for k in keys)), "Homework")
    due = None
    if m := _DUE.search(text):
        word = m.group(1).lower()
        if word == "today":
            due = today
        elif word == "tomorrow":
            due = today + timedelta(days=1)
        elif word in _DAYS:
            due = today + timedelta(days=(_DAYS.index(word) - today.weekday()) % 7 or 7)
        else:
            month = _MONTHS.index(m.group(3).lower()[:3]) + 1
            try:
                due = date(today.year, month, int(m.group(2)))
                if due < today:
                    due = due.replace(year=today.year + 1)
            except ValueError:
                due = None
    return title or f"{subject} homework", subject, due
