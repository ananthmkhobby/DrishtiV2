import pytest

from app import exam_answer as ea


@pytest.mark.parametrize("child,key,want", [
    ("26", "26", ea.MATCH),
    ("x = 2.6", "13/5", ea.MATCH),
    ("2.6 cm", "13/5 (2.6)", ea.MATCH),
    ("2600", "2.6 x 10^3", ea.MATCH),
    ("2.6 × 10³", "2,600", ea.MATCH),
    ("3.14", "3.1416", ea.MATCH),
    ("1.2e3", "1200", ea.MATCH),
    ("-5", "−5", ea.MATCH),
    ("27", "26", ea.MISMATCH),
    ("3", "3.14", ea.MISMATCH),
    ("0.5", "5", ea.MISMATCH),
    ("5 N", "5", ea.MATCH),
    ("B", "(b)", ea.MATCH),
    ("option 2", "B", ea.MATCH),
    ("C", "B", ea.MISMATCH),
    ("42", "B", ea.UNKNOWN),
    ("x = 2 or 3", "2, 3", ea.UNKNOWN),
    ("= (-2)^3", "-8", ea.UNKNOWN),
    ("= 10 x 11 x 12 / 3", "440", ea.UNKNOWN),
    ("Area = integral of (x - x^2) = 1/2 - 1/3", "1/6", ea.UNKNOWN),
    ("1/v = 1/20 - 1/30 = 1/60", "60 cm", ea.UNKNOWN),
    ("Mass of CaCO3 = 0.25 x 100", "25 g", ea.UNKNOWN),
    ("3 + 13", "39", ea.UNKNOWN),
    ("= 1/2 - 1/3 = 1/6", "1/6", ea.MATCH),
    ("a = 5 m/s^2", "5 m/s^2", ea.MATCH),
    ("25 g", "25 g", ea.MATCH),
    ("", "5", ea.UNKNOWN),
    ("I do not know", "5", ea.UNKNOWN),
])
def test_compare(child, key, want):
    assert ea.compare(child, key) == want


def test_hundred_is_not_ten_to_a_power():
    # "3 x 100" is 300, not 3 x 10^0
    assert ea.parse_value("3 x 100") == 3.0   # first number; never read as scientific notation
    assert ea.compare("3 x 100", "300") == ea.UNKNOWN      # working, not a final value


def test_final_line_and_trust():
    assert ea.final_line(["3 x 13", "", "= 39", " "]) == "= 39"
    assert ea.final_line([]) is None
    assert ea.trusted({"text": "5"}) and ea.trusted({"text": "5", "verified": True})
    assert not ea.trusted({"text": "5", "verified": False})
    assert ea.key_text({"text": "75"}) == "75" and ea.key_text(None) is None


def _prompt(final_answer, last):
    from app.models.practice_question import PracticeQuestion
    from app.services.practice_service import _build_validate_prompt

    q = PracticeQuestion(text="Find x", subject="Maths", answer_domain="numeric", final_answer=final_answer)
    return _build_validate_prompt(q, [{"text": "step"}, {"text": last}], None)


def test_prompt_states_the_exact_check_for_trusted_keys():
    assert "EXACT CHECK" in _prompt({"text": "13/5", "verified": True}, "x = 2.6") and "is right" in _prompt({"text": "13/5", "verified": True}, "x = 2.6")
    wrong = _prompt({"text": "75"}, "x = 35")
    assert "does NOT equal" in wrong


def test_prompt_never_states_an_exact_check_for_unverified_keys():
    p = _prompt({"text": "75", "verified": False}, "x = 75")
    assert "EXACT CHECK" not in p and "UNVERIFIED" in p
