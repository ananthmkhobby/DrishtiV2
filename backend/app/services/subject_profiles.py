"""
How to teach each kind of subject. One short profile per subject family, used by every prompt that talks to a
child: hints, the "explain your thinking" question, the guided tutor in Read-this-page mode, and the
building-block checks. A maths hint ("what operation does this need?") is wrong for a history question, and a
history hint ("which source says so?") is wrong for grammar, so the tone and the *kind* of nudge change per subject.

This is prompt-level specialisation, not model fine-tuning: it needs no training data, takes effect immediately and
can be reviewed by a teacher as plain text. (Real fine-tuning is worth considering only once there are thousands of
labelled, teacher-approved exchanges.)

Subjects are matched by keyword on the free-text subject a parent typed ("Maths", "EVS", "Social Studies", "Hindi").
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SubjectProfile:
    key: str
    label: str
    hint_style: str       # what a good nudge looks like in this subject
    example_style: str    # what the level-4 "different, simpler example" means here
    reasoning_ask: str    # how to ask the child to explain their thinking
    tutor_style: str      # how the guided page tutor should question
    probe_style: str      # what a "building block" check looks like
    answer_check: str     # what counts as the answer, for the leak check and the judge


_MATHS = SubjectProfile(
    key="maths", label="Maths",
    hint_style="Nudge toward the method or the next operation, never the number. Refer to the quantity or step, e.g. 'what must be true of the bottom numbers before you add?'.",
    example_style="the same idea with smaller, friendlier numbers, worked only as far as the idea, never the original numbers",
    reasoning_ask="Ask what they did or why they chose that operation or step.",
    tutor_style="Ask what they know about the numbers and what the question is asking for. Let them try a small case. Have them check by estimating or substituting back.",
    probe_style="A tiny computation or recall fact with one short numeric or symbolic answer (a table fact, a unit conversion, simplifying one fraction).",
    answer_check="The final number, expression or result, or an equivalent form of it.",
)
_SCIENCE = SubjectProfile(
    key="science", label="Science",
    hint_style="Nudge toward the principle, the observation or the variable involved. Ask what they would see or measure; ask about units. Link to an everyday experience.",
    example_style="an everyday situation that shows the same principle, in a different context",
    reasoning_ask="Ask what they observed or predicted, and what made them think that would happen.",
    tutor_style="Use predict, observe, explain: ask what they think will happen and why, then what evidence on the page supports it. Separate cause from effect. Watch for common misconceptions (heavier falls faster, plants eat soil).",
    probe_style="One short fact or definition (a term, a unit, a part of a system) or a one-step cause and effect.",
    answer_check="The key fact, term, value with its unit, or the explanation of the cause.",
)
_SOCIAL = SubjectProfile(
    key="social", label="Social studies",
    hint_style="Nudge toward the evidence, the cause and effect, or the time and place. Ask who, when, where and why. Point at the part of the text or map that holds the clue without stating it.",
    example_style="a parallel case from another place or time that shows the same kind of cause and effect",
    reasoning_ask="Ask what clue or evidence made them think so, and what was happening at that time or in that place.",
    tutor_style="Ask for the cause and the consequence, the order of events, and the evidence on the page. Ask how it would look from another person's point of view. Never hand over the date, name or conclusion.",
    probe_style="One short recall or sequencing item (a term, a place, which came first) or one cause-and-effect link.",
    answer_check="The key fact, name, date, cause or conclusion that the question is asking for.",
)
_LANGUAGE = SubjectProfile(
    key="language", label="Language",
    hint_style="Nudge toward the rule or the clue in the sentence: the part of speech, the tense, the meaning from context, the spelling pattern. Never supply the corrected word or sentence.",
    example_style="a different sentence or word that follows the same rule",
    reasoning_ask="Ask what in the sentence made them choose that word or form, and what the sentence is trying to say.",
    tutor_style="Ask what the sentence or passage is saying, what each word is doing, and which clue helps. For writing, ask what they want the reader to feel or know. Praise the effort, then ask one thing to improve; never rewrite it for them.",
    probe_style="One short item on the rule or the word: name the verb in a sentence, choose the correct form, give the meaning of a word from context.",
    answer_check="The correct word, form, meaning or sentence the question is asking for.",
)
_GENERAL = SubjectProfile(
    key="general", label="General",
    hint_style="Nudge toward the key idea or the next thing to look at, without stating the answer.",
    example_style="a simpler, different example of the same idea",
    reasoning_ask="Ask what they were thinking and why.",
    tutor_style="Ask what they already know, what the page says, and what follows from it.",
    probe_style="One short recall question on the idea the question depends on.",
    answer_check="The key fact, result or idea the question asks for.",
)

PROFILES = {p.key: p for p in (_MATHS, _SCIENCE, _SOCIAL, _LANGUAGE, _GENERAL)}

_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("maths", ("math", "arithmetic", "algebra", "geometry", "numeracy", "mental")),
    ("science", ("science", "physics", "chemistry", "biology", "evs", "environmental", "botany", "zoology")),
    ("social", ("social", "history", "geography", "civics", "political", "economics", "sst", "polity")),
    ("language", (
        "english", "hindi", "tamil", "telugu", "kannada", "malayalam", "marathi", "gujarati", "punjabi", "bengali",
        "urdu", "sanskrit", "french", "spanish", "german", "language", "grammar", "literature", "reading", "writing",
        "spelling", "vocabulary", "comprehension",
    )),
)


def profile_for(subject: str | None) -> SubjectProfile:
    s = (subject or "").lower()
    if "computer" in s:  # "computer science" is not science for teaching purposes
        return _GENERAL
    for key, words in _KEYWORDS:
        if any(w in s for w in words):
            return PROFILES[key]
    return _GENERAL


def guidance(subject: str | None, *, topic: str | None = None) -> str:
    """A compact block for a prompt's dynamic part (kept out of the static system prompt so that stays cacheable)."""
    p = profile_for(subject)
    return (
        f"SUBJECT: {p.label}" + (f" / {topic}" if topic else "") + "\n"
        f"- Style of a good nudge here: {p.hint_style}\n"
        f"- A 'different, simpler example' means: {p.example_style}.\n"
        f"- To ask about their thinking: {p.reasoning_ask}"
    )
