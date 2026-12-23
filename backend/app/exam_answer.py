"""
Exact comparison of a child's final answer with an answer key, the way an exam marks it: numbers equal within rounding, in any
written form (2.6, 13/5, 2.6 cm, 2,600 or 2.6 x 10^3), and multiple-choice answers by option (B, (b), option 2).

It is only a fact handed to the grader. The AI still reads the working; this just stops it from calling "26" and "2.6 x 10^1" different,
or from passing "27" because it looked close. Anything it cannot read is "unknown", never a guess.
"""
import re

MATCH, MISMATCH, UNKNOWN = "match", "mismatch", "unknown"

_SUPER = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻", "0123456789-")
_NUM = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
_SCI = re.compile(rf"({_NUM})\s*(?:x|×|\*|·|\\times)\s*10\s*(?:\^|\*\*)\s*\{{?\s*([-+]?\d+)\s*\}}?", re.I)
_FRAC = re.compile(rf"({_NUM})\s*/\s*({_NUM})")
_PLAIN = re.compile(_NUM)
_OPTION = re.compile(r"^\(?\s*(?:option|ans(?:wer)?|choice)?\s*[:.]?\s*\(?\s*([a-d1-4])\s*\)?\s*\.?$", re.I)


def _clean(text: str) -> str:
    t = re.sub(r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁻]+", lambda m: "^" + m.group().translate(_SUPER), text or "")
    t = t.replace("−", "-").replace("–", "-").replace("—", "-")
    t = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", t)   # 2,600 -> 2600
    return t.strip()


def after_equals(text: str) -> str:
    """The part after the last '=' (the answer in "x = 5 cm"), or the whole text."""
    t = _clean(text)
    return t.rsplit("=", 1)[-1].strip() if "=" in t else t


def parse_value(text: str) -> float | None:
    """The first number in a written answer, as a float; None when there isn't one."""
    t = after_equals(text)
    m = _SCI.search(t)
    if m:
        try:
            return float(m.group(1)) * 10 ** int(m.group(2))
        except (ValueError, OverflowError):
            return None
    m = _FRAC.search(t)
    if m:
        try:
            den = float(m.group(2))
            return float(m.group(1)) / den if den else None
        except ValueError:
            return None
    m = _PLAIN.search(t)
    return float(m.group()) if m else None


_UNIT = r"[A-Za-z°%µΩ]+(?:\^-?\d)?(?:\s*[/·*]\s*[A-Za-z°%µΩ]+(?:\^-?\d)?)*"
_VALUE = re.compile(rf"^(?:{_NUM}\s*/\s*{_NUM}|{_NUM}(?:\s*(?:x|×|\*|·)\s*10\s*\^\s*\{{?\s*[-+]?\d+\s*\}}?)?)\s*(?:{_UNIT})?\s*(?:\([^)]*\))?$", re.I)


def is_plain_value(text: str) -> bool:
    """Is this a bare final value (a number, fraction or power of ten, with its unit), not working still to be calculated?
    "2.6 cm" and "x = 13/5" are; "(-2)^3", "10 x 11 x 12 / 3" and "3 + 13" are not, and must never be compared with a key as if they were answers."""
    t = after_equals(text)
    if not t or not _VALUE.match(t):
        return False
    c = _clean(text)
    if "=" in c:
        lhs = c.split("=", 1)[0].strip()
        # What is on the left of the first "=" must be nothing, a symbol or a plain word ("x", "Area", "answer"). "1/v = 1/60" is a step on the way
        # to v, not the answer, even though its right-hand side is a bare number.
        if lhs and not re.fullmatch(r"[A-Za-z][A-Za-z ]{0,14}", lhs):
            return False
    return True


def _count_numbers(text: str) -> int:
    """How many separate numbers a written answer holds; a fraction, a power of ten or a bracketed rewrite counts as one."""
    t = re.sub(r"(?<=[A-Za-z])\^-?\d", "", after_equals(text))    # the 2 in m/s^2 is a unit, not a number
    t = re.sub(r"\([^)]*\)", " ", t)
    t = _SCI.sub(" \x00 ", t)
    t = _FRAC.sub(" \x00 ", t)
    return len(_PLAIN.findall(t)) + t.count("\x00")


def option_index(text: str) -> int | None:
    """1 to 4 for an option answer like "B", "(c)", "option 2"; None when the text isn't a bare option."""
    m = _OPTION.match(_clean(text))
    if not m:
        return None
    ch = m.group(1).lower()
    return "abcd".index(ch) + 1 if ch.isalpha() else int(ch)


def _close(a: float, b: float) -> bool:
    # A child may round: 3.14 for 3.1416, or 2.6 for 13/5. Half a percent, or half a hundredth, either way.
    return abs(a - b) <= max(0.005, 0.005 * max(abs(a), abs(b)))


def compare(child_text: str, key_text: str) -> str:
    """MATCH, MISMATCH or UNKNOWN: does the child's final answer equal the key's?"""
    if not (child_text or "").strip() or not (key_text or "").strip():
        return UNKNOWN
    k_opt, c_opt = option_index(key_text), option_index(child_text)
    if k_opt is not None:
        # A key that is just an option letter: the child must have named an option.
        return UNKNOWN if c_opt is None else (MATCH if c_opt == k_opt else MISMATCH)
    if _count_numbers(key_text) > 1:
        return UNKNOWN    # "x = 2 or 3", "(a) 5 (b) 7": one number can't stand for the whole key
    if not is_plain_value(child_text):
        return UNKNOWN    # unfinished working is not an answer: leave it to the grader
    kv, cv = parse_value(key_text), parse_value(child_text)
    if kv is None or cv is None:
        return UNKNOWN
    return MATCH if _close(kv, cv) else MISMATCH


def final_line(step_texts: list[str]) -> str | None:
    """The child's last non-empty line, which is where a final answer is written."""
    for t in reversed(step_texts or []):
        if (t or "").strip():
            return t.strip()
    return None


def key_text(final_answer) -> str | None:
    if isinstance(final_answer, dict):
        t = final_answer.get("text")
        return str(t) if t else None
    return str(final_answer) if final_answer else None


def trusted(final_answer) -> bool:
    """A key nobody has flagged unverified: parent- or official-confirmed, or a school-level key."""
    return not (isinstance(final_answer, dict) and final_answer.get("verified") is False)
