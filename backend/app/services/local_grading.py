"""Offline final-answer checks. No model calls and no evaluation of arbitrary expressions."""

import re
from fractions import Fraction

from app import exam_answer
from app.exceptions import ACIError
from app.models.practice_question import PracticeQuestion

_NUMBER = r"[+-]?(?:[0-9]{1,16}(?:\.[0-9]{1,12})?|\.[0-9]{1,12})"
_VALUE = re.compile(rf"({_NUMBER})(?:\s*/\s*({_NUMBER}))?")
_CALCULATION = re.compile(rf"({_NUMBER})\s*([+×*/÷xX-])\s*({_NUMBER})")
_KEY = re.compile(r"(?:(?P<variable>[a-zA-Z])\s*=\s*)?(?P<value>.+)")


def _value(text: str) -> Fraction | None:
    match = _VALUE.fullmatch(text.strip())
    if not match:
        return None
    denominator = Fraction(match[2] or "1")
    return Fraction(match[1]) / denominator if denominator else None


def _key(question: PracticeQuestion) -> tuple[str | None, Fraction] | None:
    if not exam_answer.trusted(question.final_answer):
        return None
    text = str((question.final_answer or {}).get("text", "")).strip().replace("−", "-")
    match = _KEY.fullmatch(text)
    if not match:
        return None
    value = _value(match["value"])
    if value is None:
        return None
    return match["variable"], value


def can_grade(question: PracticeQuestion) -> bool:
    return _key(question) is not None


def _matches_prompt(label: str, prompt: str) -> bool:
    """Only accept a copied equation for the operation actually asked about."""
    symbols = str.maketrans({"×": "*", "x": "*", "X": "*", "÷": "/", "−": "-"})
    expression = _CALCULATION.fullmatch(label.translate(symbols))
    if not expression:
        return False
    # Don't compare an arbitrary left side with the hidden answer to decide if a try counts.
    prompt = prompt.strip().removesuffix("?").strip()
    prompt = re.sub(r"^(?:what is|calculate|solve)[: ]+", "", prompt, flags=re.IGNORECASE)
    asked = _CALCULATION.fullmatch(prompt.translate(symbols))
    if not asked or asked[2] != expression[2]:
        return False
    actual = (Fraction(expression[1]), Fraction(expression[3]))
    expected = (Fraction(asked[1]), Fraction(asked[3]))
    return actual == expected or (asked[2] in "+*" and actual == expected[::-1])


def check_answer(question: PracticeQuestion, answer: str) -> tuple[bool, Fraction]:
    """An unclear line or an unrelated equation should never cost the child a try."""
    key = _key(question)
    if key is None:
        raise ACIError("NO_LOCAL_KEY", "I can’t check this question offline.", 422)
    variable, expected = key
    text = answer.strip().replace("−", "-").replace("＝", "=")
    left, equals, right = text.partition("=")
    given = _value(right if equals else text)
    if given is None:
        raise ACIError("UNCLEAR_ANSWER", "Enter just your final number or fraction.", 422)
    if equals and left.strip():
        label = left.strip()
        if variable:
            matches = label == variable
        else:
            matches = _matches_prompt(label, question.text)
        if not matches:
            raise ACIError(
                "CHECK_EQUATION",
                "Check the question, or enter just your final number.",
                422,
            )
    if "as a fraction" in question.text.casefold() and "/" not in (right if equals else text):
        raise ACIError("NEEDS_FRACTION", "Write your answer as a fraction.", 422)
    return given == expected, given
