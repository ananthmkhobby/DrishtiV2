"""
ThinkStep guided-practice orchestration.

  generate_practice_questions() -> question bank from a lecture session's
                                    board OCR (any subject/topic)
  process_attempt()             -> runs Gates A-H on one notebook capture

Gates D-H follow the same local-Ollama-first / OpenAI-fallback pattern as
classroom_brain_service.py and voice_intent_service.py, with the same
request-level "keep_alive": -1 fix. Gate D (deterministic) always runs
before any LLM call, per the PRD's explicit ordering — see
app/ocr/practice_engine.py.
"""
from __future__ import annotations

import asyncio
import cv2

from app import ai_usage
import hashlib
import json
import logging
import re
import uuid

import httpx
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from app.ai_health import is_ai_down
from app.models.practice_attempt import PracticeAttempt
from app.models.practice_attempt_summary import PracticeAttemptSummary
from app.models.practice_question import PracticeQuestion
from app.models.practice_station import PracticeStation
from app.models.session import Session
from app.ocr import practice_engine
from app.ocr.practice_engine import _normalize_subject_key
from app.services import storage_service, misconception_library

logger = logging.getLogger(__name__)

_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)


def _extract_json(content: str) -> dict | None:
    match = _JSON_BLOCK.search(content)
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except (json.JSONDecodeError, ValueError):
        return None


# =============================================================================
# Concept tasks — a guardian names a topic, the child reads a short lesson and practises
# =============================================================================

_CONCEPT_SYSTEM_PROMPT = """You teach one concept to a child at home: first a short \
lesson, then practice questions the child answers on paper. The subject could be \
anything — math, science, language, social studies.

For EACH question you must also give a full accepted-solution graph, because a \
separate system checks the child's handwritten work against it. Do not write a \
question you can't solve yourself.

Output ONLY a JSON object of this shape:
{
  "lesson": "<the explanation the child reads first>",
  "questions": [
    {
      "text": "<the question, as the child would read it>",
      "subject": "<short subject name>",
      "topic": "<short topic>",
      "difficulty": "easy" | "medium" | "hard",
      "answer_domain": "numeric" | "algebraic" | "conceptual" | "diagram" | "other",
      "expected_solution_graph": [
        {"label": "<short name for this approach, e.g. 'standard method'>",
         "steps": [{"step": "<ordered step, as a child would write it>", "description": "<why this step>"}]}
      ],
      "final_answer": {"text": "<canonical final answer, plain text>"},
      "known_misconceptions": [
        {"code": "<short id, e.g. MC1>", "description": "<the misconception>", "trigger_pattern": "<what a child who has it typically writes>"}
      ]
    }
  ]
}

LESSON RULES:
- 120 to 220 words, in short paragraphs separated by a blank line. Plain text, no markdown.
- Say what the idea is, why it works, and walk through one small worked example.
- Use words, sentence length and examples that fit the child's grade.
- Do not solve any of the practice questions in the lesson.

QUESTION RULES:
- Go from easy to harder, and cover different parts of the concept, not one point again and again.
- answer_domain "numeric"/"algebraic" ONLY when the answer is a specific number or \
expression. Use "conceptual" for explanations, "diagram" for drawings, "other" otherwise.
- Give a second approach in expected_solution_graph when a genuinely different valid \
method exists, so the child is not forced into one method.
- Include units on numeric steps where units apply.
- Keep final_answer separate; never put the final answer inside a step description.
- Output ONLY the JSON object, no markdown fences, no other text."""


def _build_concept_user_prompt(subject: str, topic: str, grade: int | None, count: int) -> str:
    level = f"grade {grade}" if grade is not None else "a typical level for this subject"
    return (
        f"Subject: \"{subject}\". Concept: \"{topic}\". The child is in {level}.\n"
        f"Write the lesson and {count} practice question(s)."
    )


def _coerce_generated_questions(raw_questions: list, fallback_subject: str | None, fallback_topic: str | None) -> list[dict]:
    out = []
    valid_domains = {"numeric", "algebraic", "conceptual", "diagram", "other"}
    for q in raw_questions:
        if not isinstance(q, dict) or not q.get("text"):
            continue
        domain = q.get("answer_domain") if q.get("answer_domain") in valid_domains else "other"
        out.append({
            "text": str(q["text"]).strip(),
            "subject": (str(q.get("subject", "")).strip() or fallback_subject or None),
            "topic": (str(q.get("topic", "")).strip() or fallback_topic or None),
            "difficulty": q.get("difficulty") if q.get("difficulty") in ("easy", "medium", "hard") else None,
            "answer_domain": domain,
            "expected_solution_graph": q.get("expected_solution_graph") or None,
            "final_answer": q.get("final_answer") or None,
            "known_misconceptions": q.get("known_misconceptions") or None,
        })
    return out


async def _call_generate_llm(system_prompt: str, user_prompt: str, api_key: str, timeout_sec: int, model: str | None = None) -> dict:
    """OpenAI-compatible chat call + JSON parse. Returns the parsed object, or {} on any failure."""
    if not api_key:
        logger.warning("Concept generation: no LLM API key configured")
        return {}
    try:
        from app import llm_client

        client = llm_client.get_chat_client(api_key)
        resolved_model = llm_client.resolve_chat_model(model or "gpt-4o", vision=False)
    except ImportError:
        logger.warning("Concept generation: openai client not installed")
        return {}
    except Exception as exc:
        logger.warning("Concept generation: client setup failed: %s", exc)
        return {}

    try:
        resp = await client.chat.completions.create(
            model=resolved_model,
            temperature=0.4,
            timeout=timeout_sec,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        content = resp.choices[0].message.content or ""
    except Exception as exc:
        logger.warning("Concept generation: LLM call failed: %s", exc)
        return {}

    data = _extract_json(content)
    if data is None:
        logger.warning("Concept generation: unparseable output: %.200s", content)
        return {}
    return data


async def generate_concept(
    subject: str,
    topic: str,
    grade: int | None,
    count: int,
    api_key: str,
    timeout_sec: int = 60,
) -> tuple[str, list[dict]]:
    """A short lesson at the child's grade plus practice questions on it. ("", []) when generation fails."""
    subject, topic = subject.strip(), topic.strip()
    if not subject or not topic:
        return "", []
    data = await _call_generate_llm(
        _CONCEPT_SYSTEM_PROMPT, _build_concept_user_prompt(subject, topic, grade, count), api_key, timeout_sec,
    )
    lesson = str(data.get("lesson") or "").strip()
    questions = _coerce_generated_questions(data.get("questions") or [], subject, topic)
    if not lesson or not questions:
        return "", []
    return lesson, questions[:count]


# =============================================================================
# Gate D router — decides whether the deterministic checker applies
# =============================================================================

def run_gate_d(
    step_texts: list[str],
    prev_step_text: str | None,
    *,
    question_text: str = "",
) -> dict | None:
    """
    Deterministic arithmetic/algebra check, in priority order. Every dict
    returned carries an ABSOLUTE "step_index" (0-based, into step_texts)
    pinpointing WHICH recognized step the result is about.

    Multi-question notebook guard:
      - If a step matches the current question's equation (e.g. "2x + 3 = 11"
        inside "Solve: 2x + 3 = 11"), slice from the LAST such step so older
        solved problems above it on the same notebook page are never compared
        against the new problem, while keeping `step_index` absolute.
      - Even without a restated question (or on word problems), never flag a
        solved bare assignment (`x = 7`) transitioning into a new unsolved
        equation (`2x = 11 - 3` or `2x + 5 = 19`) as an arithmetic error.
      - Across separate captures (`prev_step_text`), skip when the previous
        capture already ended on a bare solved assignment (`x = 7` or a wrong
        `x = 5` that the child just corrected to `x = 4`), or when the current
        step is the question's own opening equation.
    """
    offset = 0
    if question_text and step_texts:
        # Find the EARLIEST non-solved step matching an equation from the question.
        # Only slice off steps above it when those preceding steps end in a solved assignment
        # (so multi-equation questions like "Solve: 3x = 21; 2x + 3 = 11", "Verify x = 4...",
        # or a restated equation after a mistake never hide an earlier error).
        for idx, text in enumerate(step_texts):
            if (
                practice_engine.step_matches_question_equation(text, question_text)
                and not practice_engine.is_solved_assignment(text)
            ):
                if idx > 0 and practice_engine.is_solved_assignment(step_texts[idx - 1]):
                    offset = idx
                break
    active = step_texts[offset:]

    best_valid = None
    for i in range(1, len(active)):
        prev_s, curr_s = active[i - 1], active[i]
        try:
            # Any solved bare assignment/reduced fraction ("x = 7", "x = 3/4") ending a block
            # (or listing multiple roots like "x = 2", "x = 3") is not compared forward against the next line.
            if practice_engine.is_solved_assignment(prev_s):
                result = None
            else:
                result = (
                    practice_engine.check_step_transformation(prev_s, curr_s)
                    or practice_engine.check_bare_expression_equality(prev_s, curr_s)
                )
        except Exception:  # a maths parser quirk must never fail the attempt; the AI checks this pair instead
            result = None
        if result is None:
            continue
        result["step_index"] = offset + i
        if result["verdict"] == "arithmetic_error":
            return result
        best_valid = result
    if best_valid is not None:
        return best_valid

    if prev_step_text and active:
        curr_last = active[-1]
        if (
            not practice_engine.is_solved_assignment(prev_step_text)
            and not practice_engine.step_matches_question_equation(curr_last, question_text)
        ):
            result = practice_engine.check_step_transformation(prev_step_text, curr_last)
            if result is not None:
                result["step_index"] = len(step_texts) - 1
                return result

    if active:
        result = practice_engine.check_arithmetic_step(active[-1])
        if result is not None:
            result["step_index"] = len(step_texts) - 1
        return result
    return None


# =============================================================================
# Gates E/F — solution-path validation + misconception classification
# =============================================================================

_VALIDATE_SYSTEM_PROMPT = """You are validating a student's handwritten step \
against a known accepted-solution graph, for a Socratic guided-practice tool. \
You are NOT tutoring the student directly — you are classifying their work so \
a separate hint system can decide what to say.

Classify the student's work into EXACTLY one of these categories, considering
ALL their recognized steps together (not just the last one):
- "solved": the steps actually REACH the final answer given to you below —
  not just a correct step along the way, the work is done. Check this
  explicitly; don't default to "valid_progress" just because every step so
  far is correct — if the last step states/matches the final answer (or an
  equivalent form of it), that's "solved", not "valid_progress".
  For a "conceptual"/explanation-style answer domain specifically, apply the
  SAME rigor you would to a numeric answer, not a looser standard just
  because it's prose: "solved" requires the explanation to cover the actual
  required components of a correct answer (the key terms/steps/causal links
  the question is asking for), correctly and without a material error or
  omission — being generally on-topic, using the right vocabulary, or
  covering ONE of several required parts is "valid_progress" or
  "incomplete", not "solved". A confident-sounding but incomplete or
  partly-wrong explanation is a false "solved" (a real, reported failure
  mode) — resist grading on tone/fluency instead of actual content.
- "valid_progress": a correct step following the expected approach, but the
  final answer has NOT been reached yet
- "alternative_valid_method": correct, but following a different valid approach than the canonical one
- "incomplete": correct so far but doesn't yet resolve anything
- "arithmetic_slip": right approach, wrong calculation
- "conceptual_misconception": applies an incorrect concept (matches a known misconception if one fits)
- "ambiguous": you genuinely cannot tell from what's given (illegible, off-topic, insufficient work shown)
- "unsupported": the approach shown isn't in the accepted solution graph and isn't a recognizable valid alternative
- A bare final answer with no working (for example just "14", or a spoken
  "x is 4") is NEVER "unsupported": there is no approach to judge. If it
  matches the final answer (or an equivalent form), it is "solved"; if it
  doesn't, it is "arithmetic_slip" (or "conceptual_misconception" when a
  listed misconception clearly explains that exact wrong value). A wrong
  bare answer is never "incomplete" or "ambiguous": the student has given
  their answer, and it is wrong. Point error_step_index at that answer.
  This is for questions that ask for a value or a short answer. When the
  question asks the student to explain, prove or give reasons, a bare
  answer without the reasoning is "incomplete" if right (still not
  "unsupported") and judged on its content if wrong.

For a "prove/show that LHS = RHS" or identity-style question: the student
may validly start from EITHER side and transform it toward the other, or
manipulate both sides at once — this is true regardless of which direction
the accepted solution graph happens to list first. Never classify a
correct step as "unsupported" or "conceptual_misconception" merely because
it starts from the opposite side of the identity than the solution graph's
first-listed approach does; judge whether the ALGEBRA/reasoning is valid,
not which side it started from.

Grade with the rigor of a competitive-exam evaluator (JEE/IIT-entrance
level), not a lenient pattern-match against the solution graph's exact
wording:
- Check dimensional/unit consistency explicitly where units are involved —
  a numerically-plausible answer with the wrong units, or an equation that
  doesn't balance dimensionally, is arithmetic_slip or conceptual_misconception,
  not valid_progress.
- Watch sign conventions (direction of forces/current/displacement,
  exothermic vs endothermic, which root of a quadratic is physical) — a
  flipped sign that changes the physical meaning of the answer is a real
  error, not a rounding-level nitpick to overlook.
- Check boundary/edge cases the accepted solution graph implies but may not
  spell out (domain restrictions on a function, extraneous roots introduced
  by squaring both sides, a physically impossible negative
  mass/time/probability) — a step that's algebraically consistent but
  produces a physically or mathematically invalid result downstream is
  still wrong, and the earliest step that let it through is the one to
  flag, not the final absurd answer.
- A method that's "close" to the accepted approach but skips a
  justification a rigorous grader would require (e.g. asserting a limit
  exists without showing continuity, or applying a formula outside its
  valid domain) is "incomplete", not "valid_progress" — silently assuming
  a step JEE-level grading would actually dock is generosity the student
  won't get in a real exam.
- This rigor cuts both ways: apply it to catch real errors, but don't
  manufacture pedantry — a step that's genuinely equivalent to the
  accepted one (different but valid simplification, an unstated-but-
  standard assumption like "g = 9.8 m/s²" for a mechanics problem) is
  still correct. When genuinely unsure whether something crosses the line
  into a real error, prefer "ambiguous" over guessing wrong in either
  direction, per the rule below.

If the status is arithmetic_slip, conceptual_misconception, or unsupported,
you must also PINPOINT which recognized step (its index, from the numbered
list given to you) is where the error FIRST appears — not every step
downstream of it, just the root cause. Everything from that step onward is a
consequence, not a separate error to also flag.

If the error is "arithmetic_slip" AND it's specifically a carry/borrow
mistake in column-aligned addition or subtraction (digits stacked by place
value — ones/tens/hundreds/...), also identify WHICH row and place-value
column the error is actually in, so the mistake can be pointed at precisely
instead of just circling the whole line. Reason about this the way a person
checking the work would — which column's carry or borrow doesn't match what
the digits actually require — not the nearest visible gap on the page.
Include this ONLY when you're actually confident which column it is; leave
it out entirely for anything else (a non-arithmetic error, an error not
about carrying/borrowing, or genuine uncertainty about the column) — a
wrong column pointed at confidently is worse than no column at all.

Output ONLY a JSON object:
{
  "validation_status": "<one of the categories above>",
  "error_step_index": <integer index of the step where the error first appears, or null if there is no error to point at>,
  "misconception_code": "<a code from the question's known misconceptions or the library list given to you — ONLY those, never invent one — if conceptual_misconception and one genuinely fits; else null>",
  "reason_code": "<short machine-friendly snake_case reason>",
  "confidence": <0-100 int, your certainty in this classification>,
  "column_hint": {"row": "operand_1"|"operand_2"|"answer"|"carry", "column": "ones"|"tens"|"hundreds"|"thousands"|"tenths"|"hundredths"} or null
}

RULES:
- Prefer "ambiguous" over guessing. A wrong "arithmetic_slip" or \
"conceptual_misconception" call is a FALSE ACCUSATION — much worse than \
saying ambiguous and asking for a clearer capture.
- error_step_index must be one of the indices actually given to you, or null \
— never a step number that wasn't in the list, never a guess when you're not \
confident which step is the real root cause (use null rather than guess).
- If a deterministic check result is provided, treat it as ground truth for \
whatever it covers (including its own step_index AND its own column_hint, \
if it has one) and do not contradict it.
- Output ONLY the JSON object, no markdown fences, no other text."""

# =============================================================================
# Subject-specialized grading rubrics — appended to _VALIDATE_SYSTEM_PROMPT
# =============================================================================
# The base prompt above already leans STEM (dimensional consistency, sign
# conventions, JEE-level rigor) but never actually tells the model WHICH
# subject it's grading, and applies the exact same rubric to an English
# composition as to a physics numerical. Each addendum below adds the
# judgment criteria an actual subject specialist would apply, WITHOUT
# changing the shared validation_status taxonomy every other gate/hint/
# review feature already depends on — a grammar mistake still resolves to
# "conceptual_misconception"/"incomplete"/etc., it's the REASONING that
# gets subject-appropriate, not the output shape.

_MATH_RUBRIC_ADDENDUM = """

SUBJECT SPECIALIZATION: Mathematics. Grade with a mathematics examiner's eye
for notation and structure, not just the final numeric answer:
- Symbol/notation correctness matters as much as the number: a ratio written
  as a fraction when the question asks for ratio form (or vice versa), a
  percentage left as a raw decimal, a wrong angle unit (degrees vs radians,
  or a bare number with no ° where one is required) are real errors, not
  presentation nitpicks — but don't penalize an equivalent, unambiguous
  notation choice the question itself didn't constrain.
- Shape/polygon vocabulary must match the actual figure: verify the named
  shape's vertex/side count against what's described or drawn (triangle=3,
  quadrilateral=4, pentagon=5, hexagon=6, ... up to icosagon=20, and beyond
  that as "n-gon") — naming a hexagon a "pentagon" is a conceptual_misconception,
  not a rounding-level slip.
- Calculus/advanced notation: distinguish an integral (∫...dx) from a bare
  antiderivative expression missing its dx, a derivative (d/dx, f') from a
  differential, and a limit (lim) that's stated but never actually evaluated
  as the variable approaches its target — each of these is a distinct
  operation with a distinct correct form, and using the wrong one (or
  invoking ∞ without actually reasoning about the limiting behavior) is a
  conceptual error even when the surrounding algebra is otherwise fine.
- Matrices: check dimensions are compatible for the operation attempted
  (can't add/multiply mismatched shapes) before checking the arithmetic
  inside them — a dimension mismatch is the root-cause error, not whatever
  numbers happen to be written down after it.
- A numeric final answer must match exactly (or within a stated tolerance)
  — "close" is not correct unless the question explicitly allows rounding."""

_PHYSICS_RUBRIC_ADDENDUM = """

SUBJECT SPECIALIZATION: Physics. Grade with a physics examiner's eye for
units, laws, and physical plausibility, not just symbol manipulation:
- Units are mandatory on any quantity that has them — a numerically correct
  magnitude with a missing or wrong unit (or an equation that doesn't
  balance dimensionally) is arithmetic_slip or conceptual_misconception,
  never valid_progress, even if every other step is right.
- Identify which LAW or formula the situation actually calls for (Newton's
  laws, conservation of energy/momentum, the relevant circuit law, etc.)
  before checking the arithmetic — applying a formula that's dimensionally
  consistent but the WRONG law for this scenario is a conceptual_misconception,
  not a valid alternative method, unless it's a genuinely equivalent approach.
- Sign conventions carry physical meaning: direction of force/velocity/
  current, a reference frame, exothermic vs endothermic — a flipped sign
  that changes what's physically being claimed is a real error, not a
  presentation choice.
- Sanity-check the final answer against physical plausibility (a human
  moving faster than light, a negative absolute temperature, a resistance
  that would draw an absurd current) — a physically impossible result
  means an earlier step is wrong even if that step's algebra looked locally
  valid; flag the earliest step that introduced the impossibility."""

_LANGUAGE_RUBRIC_ADDENDUM = """

SUBJECT SPECIALIZATION: Language (English or any other language subject —
Hindi, Tamil, French, etc.; none of the criteria below are English-specific).
Grade with a language examiner's eye for mechanics AND content — these are
separate dimensions, weigh them as the question actually calls for:
- Grammar: subject-verb agreement, tense consistency within a passage,
  complete sentences (a fragment or run-on is a real error unless clearly
  an intentional stylistic choice the question invites).
- Punctuation: terminal punctuation, comma usage in lists/clauses, correct
  apostrophe use (possessive "its" vs contraction "it's"), quotation marks
  around direct speech/quoted text.
- Spelling: flag a word that's clearly misspelled AS WRITTEN — but stay
  lenient about handwriting-recognition uncertainty; if the transcription
  itself might be an OCR misread rather than the student's actual spelling,
  don't confidently call it a spelling error.
- Tone/register: check the response matches what the question specifies
  (a formal letter vs an informal narrative vs a persuasive essay) — a
  clear register mismatch (casual slang in a formal-letter question) is a
  real error when the question specifies the register, not a style nitpick.
- Keep mechanics and content separate in your judgment: a mechanically
  imperfect answer that clearly conveys the correct, complete idea the
  question asks for should generally still be "valid_progress"/"solved"
  with the mechanical issues noted via reason_code — only let mechanics
  alone drive the status down to conceptual_misconception/incomplete when
  the question is SPECIFICALLY testing grammar/punctuation/writing
  mechanics, not just using the language to express a content-based answer."""

_CHEMISTRY_RUBRIC_ADDENDUM = """

SUBJECT SPECIALIZATION: Chemistry. Grade with a chemistry examiner's eye
for equations, formulas, and reaction correctness, not just whether the
right substances are named:
- A chemical equation must be BALANCED — the same count of each atom on
  both sides — before anything else is checked; an unbalanced equation is
  a real error even when the reactants/products themselves are correct.
- A chemical formula's subscripts must reflect correct valency/ionic
  charge-balancing — a plausible-looking formula whose charges don't
  actually balance is a conceptual_misconception, not a typo.
- State symbols (s)/(l)/(g)/(aq), when the question or accepted answer
  includes them, are part of a complete correct answer, not optional detail.
- Identify the reaction TYPE correctly (combination, decomposition,
  displacement, double displacement/precipitation, redox, acid-base/
  neutralization) — a correctly-balanced equation with the wrong reaction
  type named is still a conceptual_misconception.
- A reversible-reaction arrow (⇌) is not interchangeable with a one-way
  arrow (→) — using the wrong one changes the chemistry being claimed.
- For quantitative chemistry (moles, molarity, concentration, stoichiometric
  ratios), apply the same unit-and-magnitude rigor a physics answer would
  get — a numerically plausible answer with the wrong unit, or a
  stoichiometric ratio that doesn't match the balanced equation, is wrong."""

_HISTORY_RUBRIC_ADDENDUM = """

SUBJECT SPECIALIZATION: History/Social Studies. There's no calculation to
check here — grade with a history examiner's eye for factual accuracy and
reasoning, applying the base prompt's "conceptual" rigor (the explanation
must cover the actual required events/causal links, not just be generally
on-topic) with these specifics:
- Facts must be correct: names, dates, sequence of events, and who-did-what
  — a plausible-sounding but factually wrong claim (wrong date, wrong
  person, events in the wrong order) is a conceptual_misconception, not a
  minor style issue.
- Distinguish cause from effect from mere correlation — naming a genuine
  contributing cause is different from naming a consequence, or an
  unrelated coincidence, as if it were the cause; conflating them is a real
  reasoning error, not a phrasing choice.
- Don't reward anachronism — attributing a later period's technology,
  ideas, or institutions to an earlier one (or vice versa) is a factual
  error even when the surrounding argument otherwise reads coherently.
- Multiple valid historiographical interpretations can exist for "why"/
  "significance" questions — an answer taking a different but genuinely
  well-supported interpretive stance than the accepted-solution graph's own
  framing is alternative_valid_method, not wrong, PROVIDED it's actually
  backed by real evidence/reasoning rather than just asserted.
- A confidently-written answer built on an incorrect fact, or one that
  asserts a claim with no supporting reasoning at all, is still
  incomplete/conceptual_misconception — don't grade on fluency or
  confidence of tone."""

_SUBJECT_RUBRIC_ADDENDA: dict[str, str] = {
    "math": _MATH_RUBRIC_ADDENDUM,
    "physics": _PHYSICS_RUBRIC_ADDENDUM,
    "chemistry": _CHEMISTRY_RUBRIC_ADDENDUM,
    "history": _HISTORY_RUBRIC_ADDENDUM,
    "language": _LANGUAGE_RUBRIC_ADDENDUM,
}

# _normalize_subject_key/_SUBJECT_KEYWORDS live in practice_engine.py now,
# shared with its own extraction-addenda routing (added 2026-09-30) — this
# module already depends on practice_engine, so importing from there avoids
# duplicating the keyword table in two places that could drift apart.


# Grade calibration. The base prompt's "competitive-exam (JEE/IIT) rigor"
# line is right for senior-secondary work and WRONG for a Grade 2 child, so
# the early/middle addenda explicitly scope it down. Added 2026-10-27.
_GRADE_ADDENDA: dict[str, str] = {
    "early": """

GRADE CALIBRATION: Grades 1-3 (ages 6-9). The "competitive-exam rigor" \
instruction above does NOT apply to this student — grade against what a \
good Grade 1-3 answer looks like:
- Concrete and informal methods are valid: counting on, drawing, tally marks, \
number lines, words instead of symbols. Do not demand formal notation.
- Letter or digit reversals (b/d, p/q, a backwards 3 or 7), uneven spacing, and \
phonetic spelling are developmental handwriting/spelling features, not \
conceptual errors — never classify them as conceptual_misconception, and \
transcription-level ambiguity should push toward "ambiguous", not an accusation.
- Judge the idea, not the presentation. Prefer "valid_progress" or "incomplete" \
over an error call when the work is simply immature but heading the right way.""",
    "middle": """

GRADE CALIBRATION: Grades 4-7 (ages 9-13). The "competitive-exam rigor" \
instruction above is scaled down for this student: expect correct method and \
units where the curriculum introduces them, but accept informal reasoning and \
do not require senior-secondary formalism (limits, vectors, strict domain \
analysis). Distinguish a careless slip from a systematic misconception — a \
pattern repeated across steps is a misconception; a single wrong digit is a slip.""",
    "senior": "",  # Grades 8-10: the base rigor applies as written.
}


def _build_validate_system_prompt(subject: str | None, grade_band: str | None = None) -> str:
    return (
        _VALIDATE_SYSTEM_PROMPT
        + _SUBJECT_RUBRIC_ADDENDA.get(_normalize_subject_key(subject), "")
        + _GRADE_ADDENDA.get(grade_band or "", "")
    )


def _build_validate_prompt(
    question: PracticeQuestion,
    recognized_steps: list[dict],
    gate_d_result: dict | None,
    diagram_context: str | None = None,
    library_misconceptions: list[dict] | None = None,
) -> str:
    lines = [
        f"Question: {question.text}",
        f"Subject: {question.subject or '(not specified)'}",
        f"Answer domain: {question.answer_domain}",
    ]
    if diagram_context:
        lines.append(
            f"The question includes a labeled figure — read from the same "
            f"photo as the student's steps below, describing the QUESTION's "
            f"own figure, not anything the student wrote: {diagram_context}"
        )
    if question.final_answer:
        lines.append(
            f"Final answer — check explicitly whether the student's steps actually "
            f"reach this (that's \"solved\", not just \"valid_progress\"): "
            f"{json.dumps(question.final_answer)[:500]}"
        )
        # The exact check, done in code, so "26" and "2.6 x 10^1" are never called different and a near miss is never passed.
        from app import exam_answer
        kt = exam_answer.key_text(question.final_answer)
        last = exam_answer.final_line([s.get("text", "") for s in recognized_steps])
        verdict = exam_answer.compare(last or "", kt or "") if kt and exam_answer.trusted(question.final_answer) else exam_answer.UNKNOWN
        if verdict == exam_answer.MATCH:
            lines.append(f"EXACT CHECK (done in code): the student's last line ({last!r}) equals the key's final answer. Their answer is right; judge only whether the working is sound.")
        elif verdict == exam_answer.MISMATCH:
            lines.append(f"EXACT CHECK (done in code): the student's last line ({last!r}) does NOT equal the key's final answer. Do not call this solved. Find the step where it went wrong.")
        if isinstance(question.final_answer, dict) and question.final_answer.get("verified") is False:
            lines.append(
                "CAUTION: that final answer was worked out by an AI and is UNVERIFIED; it may be wrong. Judge the student's own reasoning "
                "and arithmetic on their merits. If their final answer differs from it but each of their steps is mathematically sound, "
                "do NOT call it a mistake (use valid_progress). Only flag a step that you can show is wrong yourself."
            )
    else:
        lines.append(
            "No canonical final answer was recorded for this question. Do NOT let "
            "that make \"solved\" easier to reach — if anything, be MORE conservative "
            "without one to check against: only classify as \"solved\" when the "
            "steps are unambiguously complete and directly answer what was asked, "
            "not merely on-topic or partially correct. When genuinely unsure, prefer "
            "\"valid_progress\" or \"incomplete\" over \"solved\"."
        )
    if question.expected_solution_graph:
        lines.append(f"Accepted solution graph: {json.dumps(question.expected_solution_graph)[:2000]}")
    if question.known_misconceptions:
        lines.append(f"Known misconceptions: {json.dumps(question.known_misconceptions)[:1000]}")
    if library_misconceptions:
        lines.append(
            "Library misconceptions for this subject/grade/topic (research-based; use one of "
            "these codes for misconception_code only if it genuinely matches what the student "
            "wrote — otherwise null): "
            + json.dumps(library_misconceptions)[:2500]
        )
    numbered_steps = [f"{i}: {s.get('text')}" for i, s in enumerate(recognized_steps)]
    lines.append("Student's recognized steps, numbered in order:\n" + "\n".join(numbered_steps))
    if gate_d_result:
        lines.append(f"Deterministic check (ground truth for what it covers): {json.dumps(gate_d_result)}")
    return "\n".join(lines)


async def _validate_local(prompt: str, base_url: str, model: str, timeout: int, system_prompt: str = _VALIDATE_SYSTEM_PROMPT) -> dict | None:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                f"{base_url}/api/chat",
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": prompt},
                    ],
                    "stream": False,
                    "options": {"temperature": 0},
                    "keep_alive": -1,
                },
            )
            resp.raise_for_status()
            content = resp.json().get("message", {}).get("content", "")
    except Exception as exc:
        logger.warning("Practice validate: local Ollama call failed: %s", exc)
        return None
    return _extract_json(content)


async def _validate_cloud(
    prompt: str, api_key: str, timeout: int, system_prompt: str = _VALIDATE_SYSTEM_PROMPT, model: str = "gpt-4o",
) -> dict | None:
    try:
        from app import llm_client

        client = llm_client.get_chat_client(api_key)
        resolved_model = llm_client.resolve_chat_model(model, vision=False)
    except Exception:
        return None
    try:
        resp = await client.chat.completions.create(
            model=resolved_model,
            temperature=0,
            timeout=timeout,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
        )
        content = resp.choices[0].message.content or ""
    except Exception as exc:
        logger.warning("Practice validate: OpenAI fallback failed: %s", exc)
        return None
    return _extract_json(content)


_DEVELOPMENTAL_CODES = {"L-SPELL-01"}

_VALID_STATUSES = {
    "solved", "valid_progress", "alternative_valid_method", "incomplete",
    "arithmetic_slip", "conceptual_misconception", "ambiguous", "unsupported",
}

_VALID_COLUMN_HINT_ROWS = {"operand_1", "operand_2", "answer", "carry"}
# practice_engine._PLACE_VALUE_NAMES covers ones..ten_thousands for the CV
# pixel-targeting side (locate_arithmetic_column); tenths/hundredths are
# accepted here too since the LLM path's semantic reasoning can still name
# a decimal column correctly even though that CV lookup doesn't target it
# yet (see locate_arithmetic_column's own docstring).
_VALID_COLUMN_HINT_COLUMNS = {
    "ones", "tens", "hundreds", "thousands", "ten_thousands", "tenths", "hundredths",
}


def _parse_column_hint(raw: object) -> dict | None:
    """Validates an LLM-proposed column_hint against the known row/column
    vocabulary — a hallucinated row/column name (or malformed shape) is
    discarded rather than passed through, same "don't trust a free-form
    guess" spirit as error_step_index's own range check just below."""
    if not isinstance(raw, dict):
        return None
    row, column = raw.get("row"), raw.get("column")
    if row not in _VALID_COLUMN_HINT_ROWS or column not in _VALID_COLUMN_HINT_COLUMNS:
        return None
    return {"row": row, "column": column}


async def validate_step(
    question: PracticeQuestion,
    recognized_steps: list[dict],
    gate_d_result: dict | None,
    *,
    ollama_base_url: str,
    ollama_model: str,
    openai_api_key: str,
    local_enabled: bool,
    timeout_sec: int = 30,
    diagram_context: str | None = None,
    grade_band: str | None = None,
    library_misconceptions: list[dict] | None = None,
    cloud_model: str = "gpt-4o",
    confirm_model: str | None = None,
) -> dict:
    """
    Gates E/F combined. A cheap cloud_model does the judging; when it says the child made a mistake and confirm_model is a different
    (stronger) model, that one judges it again and its verdict stands, so a false accusation needs two models to agree on it. Returns {"validation_status", "error_step_index",
    "misconception_code", "reason_code", "confidence" (0-1),
    "source": "deterministic"|"local"|"cloud"|"none", "column_hint"}.

    diagram_context (from extract_steps — see practice_engine.py) describes
    the QUESTION's own labeled figure, if any. Without it, a diagram's
    values are invisible to this function whenever question.text/
    final_answer/known_misconceptions don't happen to restate them —
    confirmed live (2026-09-30) to degrade a correct "wrong answer" catch
    into a correct-but-unexplained one once those fields were sparse.

    A Gate D verdict of "arithmetic_error" short-circuits straight to
    arithmetic_slip without an LLM call at all — the PRD requires Gate D
    results to be treated as ground truth, not re-litigated by the LLM.
    Gate D's own step_index carries straight through as error_step_index —
    it already knows exactly which step failed. Same for column_hint, when
    Gate D's own digit comparison found one (see check_arithmetic_step/
    check_bare_expression_equality) — pure math, more reliable than
    anything the LLM path below could independently determine.
    """
    if gate_d_result and gate_d_result.get("applicable"):
        if gate_d_result["verdict"] == "arithmetic_error":
            return {
                "validation_status": "arithmetic_slip",
                "error_step_index": gate_d_result.get("step_index"),
                "misconception_code": None,
                "reason_code": "deterministic_arithmetic_error",
                "confidence": 1.0,
                "source": "deterministic",
                "column_hint": gate_d_result.get("column_hint"),
            }
        # arithmetically_valid on its own doesn't prove the STRATEGY is
        # right (e.g. correctly simplifying a step that's still off the
        # accepted approaches) — still route through the LLM, but hand it
        # the Gate D result so it knows the arithmetic itself already checks out.

    prompt = _build_validate_prompt(question, recognized_steps, gate_d_result, diagram_context, library_misconceptions)
    system_prompt = _build_validate_system_prompt(question.subject, grade_band)

    result = await _validate_local(prompt, ollama_base_url, ollama_model, timeout_sec, system_prompt) if local_enabled else None
    source = "local"
    if result is None and openai_api_key:
        result = await _validate_cloud(prompt, openai_api_key, timeout_sec, system_prompt, cloud_model)
        source = "cloud"
        if (result and confirm_model and result.get("validation_status") in _MISTAKE_STATUSES):
            # Compare RESOLVED model IDs so providers where both default to the same model (e.g.
            # claude-cli sonnet, or single LLM_TEXT_MODEL) never call the exact same model twice.
            from app import llm_client

            try:
                res_cloud = llm_client.resolve_chat_model(cloud_model, vision=False)
                res_confirm = llm_client.resolve_chat_model(confirm_model, vision=False)
            except Exception:
                res_cloud, res_confirm = cloud_model, confirm_model
            if res_confirm != res_cloud:
                second = await _validate_cloud(prompt, openai_api_key, timeout_sec, system_prompt, confirm_model)
                if second is not None:
                    result = second
    if result is None:
        return {
            "validation_status": "ambiguous",
            "error_step_index": None,
            "misconception_code": None,
            "reason_code": "validator_unavailable",
            "confidence": 0.0,
            "source": "none",
            "column_hint": None,
        }

    status = result.get("validation_status")
    if status not in _VALID_STATUSES:
        status = "ambiguous"
        reason = "unparseable_status"
    else:
        reason = str(result.get("reason_code", "")).strip() or None

    confidence = result.get("confidence", 0)
    try:
        confidence = max(0.0, min(1.0, float(confidence) / 100.0))
    except (TypeError, ValueError):
        confidence = 0.5

    misconception_code = result.get("misconception_code")
    if status != "conceptual_misconception":
        misconception_code = None
    elif misconception_code:
        # Controlled vocabulary: only a code the question itself lists or the
        # library offered is kept. An invented code is dropped to null (the
        # reason_code still says what went wrong) rather than polluting
        # aggregation with a label that exists nowhere else.
        allowed = {m.get("code") for m in (question.known_misconceptions or []) if isinstance(m, dict)}
        allowed |= {m.get("code") for m in (library_misconceptions or [])}
        if allowed and misconception_code not in allowed:
            misconception_code = None

    # Early-grade developmental guard: phonetic spelling and letter/digit
    # reversals at Grades 1-3 are expected development, not a concept error.
    # The prompt says so, but the first eval run (2026-10-27) showed the model
    # still labelled a Grade 2 "pupy" a conceptual_misconception — a false
    # accusation against a 7-year-old — so this is enforced in code, not
    # left to the prompt.
    if (
        grade_band == "early" and status == "conceptual_misconception"
        and (misconception_code in _DEVELOPMENTAL_CODES or "spell" in (reason or "").lower()
             or "revers" in (reason or "").lower())
    ):
        status, misconception_code, reason = "valid_progress", None, "developmental_spelling_or_reversal"

    # Only meaningful for statuses that ARE an error to point at — a step
    # index attached to "valid_progress"/"incomplete"/"ambiguous" would be
    # noise, not a pinpoint. Also validated against the actual step count so
    # a hallucinated out-of-range index never reaches the frontend.
    error_step_index = None
    if status in ("arithmetic_slip", "conceptual_misconception", "unsupported"):
        raw_index = result.get("error_step_index")
        try:
            idx = int(raw_index)
            if 0 <= idx < len(recognized_steps):
                error_step_index = idx
        except (TypeError, ValueError):
            error_step_index = None

    # Only meaningful alongside an actual arithmetic_slip pinpoint — a
    # column_hint on any other status (or with no error_step_index at all)
    # would have nothing to anchor to.
    column_hint = None
    if status == "arithmetic_slip" and error_step_index is not None:
        column_hint = _parse_column_hint(result.get("column_hint"))

    return {
        "validation_status": status,
        "error_step_index": error_step_index,
        "misconception_code": misconception_code,
        "column_hint": column_hint,
        "reason_code": reason,
        "confidence": round(confidence, 3),
        "source": source,
    }


# =============================================================================
# Student state model (§6) — deterministic, not an LLM judgment call
# =============================================================================

# validation_status -> ("intrinsic" state assuming this is a fresh attempt,
# i.e. before factoring in repeated-attempt streaks)
#
# "incomplete" maps to progressing, not a lesser state: it means "correct so
# far, doesn't resolve anything YET" per the Gate E/F prompt's own definition
# — with a station auto-capturing every 10-20s, a student mid-way through a
# normal multi-step solution produces several genuinely "incomplete" captures
# in a row purely because they're not done writing, not because they're
# stuck. Treating that as evidence of struggle was a real bug (caught
# 2026-09-11 from real Pi usage): it escalated a student who was correctly,
# steadily working through a problem straight to "your teacher will look
# into this" within under a minute, with no way back.
#
# "solved" is deliberately its OWN state, distinct from "progressing" — the
# original categories had no way to say "the final answer was actually
# reached," only "a correct step," so a fully-solved attempt kept reading as
# generic ongoing progress forever (reported 2026-09-17). Gate E/F is told
# the question's final_answer explicitly and must check for it, not infer
# "solved" from "every step so far was correct."
_STATE_FOR_STATUS = {
    "solved": "solved",
    "valid_progress": "progressing",
    "alternative_valid_method": "progressing",
    "incomplete": "progressing",
    "ambiguous": "ambiguous",
    "arithmetic_slip": "stuck",
    "conceptual_misconception": "misconception",
    "unsupported": "guardian_required",
}

# Only these represent the student actually having gotten something wrong —
# these are the only statuses that should count toward the escalating-help
# streak. "incomplete" (still working) and "ambiguous" (a capture/relevance
# problem, not evidence about the student's work) are neutral: they neither
# advance nor reset the streak, they're just skipped.
_MISTAKE_STATUSES = frozenset({"arithmetic_slip", "conceptual_misconception", "unsupported"})


# "I don't know" is not a solution step. Without this check it was graded as unfinished work and the child was told
# "Looking good, keep going". It is a request for help, so it gets a gentle hint instead.
# The camera misreads handwriting ("I dont lcnow"), joins lines ("I dont know help me answer in all") and picks up printed words
# from the page, so the check is by word with a little tolerance, not by an exact phrase.
_NEGATION = frozenset("dont don't not no cant can't cannot never didnt didn't dunno wont".split())
_NEEDS_NO = ("know", "understand", "idea", "sure", "remember", "forgot", "get")     # "I know" is an answer; "I dont know" is not
_ASKS_HELP = ("help", "stuck", "idk", "dunno", "clue", "hint", "confused", "nothing", "skip", "pass", "difficult", "hard")
_HELPLESS = _NEEDS_NO + _ASKS_HELP
_FUZZY = ("know", "understand", "idea", "sure", "help", "stuck", "clue", "confused", "forgot", "remember")   # the words a misread is likely to hit
_FILLER = frozenset("i me my we you dont don't do does did not no cant can't cannot can will wont please pls plz sir miss teacher ok okay "
                    "and but so the a an is am are it this that of to for in on all answer question some give need want get how what "
                    "know im ive have has really very just yet now".split())
_MARK_ONLY = re.compile(r"^\W*(?:\?+|\.+|-+|x+)?\W*$")


def _distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _near(word: str, targets) -> bool:
    """The word, or a misreading of it: one letter off for short words, two for longer ones ("lcnow" for "know")."""
    if word in targets:
        return True
    room = 1 if len(word) == 4 else 2 if len(word) >= 5 else 0
    return room > 0 and any(t in _FUZZY and abs(len(t) - len(word)) <= room and _distance(word, t) <= room for t in targets)


def is_non_answer(step_texts: list[str]) -> bool:
    """True when everything the child wrote is a way of saying "I don't know" or "help me" (or only a mark), so there is nothing to grade."""
    lines = [t.strip() for t in step_texts if t and t.strip()]
    if not lines:
        return False
    if all(_MARK_ONLY.match(t) for t in lines):
        return True
    text = " ".join(lines).lower().replace("\u2019", "'")
    if re.search(r"\d|[=+*/^]", text):
        return False                      # numbers or a sum: that is an attempt
    words = re.findall(r"[a-z']+", text)
    if not words or len(words) > 12:
        return False
    helpless = [w for w in words if _near(w, _HELPLESS)]
    negated = any(w in _NEGATION for w in words)
    if not any(_near(w, _ASKS_HELP) or (negated and _near(w, _NEEDS_NO)) for w in helpless):
        return False                    # no sign of "help"/"I dont know": an ordinary short answer
    return all(_near(w, _HELPLESS) or w in _FILLER or w in _NEGATION for w in words)


def derive_student_state(validation_status: str, help_streak: int) -> str:
    """
    help_streak = consecutive prior attempts on this question that were
    genuine mistakes (see _MISTAKE_STATUSES) — NOT every non-progressing
    attempt, since "incomplete"/"ambiguous" aren't evidence of struggling.
    """
    if help_streak >= 4 and validation_status not in ("solved", "valid_progress", "alternative_valid_method", "incomplete", "ambiguous"):
        return "guardian_required"
    return _STATE_FOR_STATUS.get(validation_status, "ambiguous")


def select_hint_level(validation_status: str, help_streak: int) -> int:
    """
    L0 (silence) through L5 (teacher handoff). Deterministic per the PRD's
    "use the lowest level likely to restart reasoning" default rule — the
    LLM only phrases the content at whatever level this function picks, it
    never picks the level itself.
    """
    if validation_status in ("solved", "valid_progress", "alternative_valid_method"):
        return 0
    if validation_status == "unsupported":
        return 5
    if validation_status in ("incomplete", "ambiguous"):
        # Still working, or a capture problem — neither is a mistake to nudge
        # about. Stay silent rather than interrupting a student who's simply
        # not finished yet, or nagging about a photo that just needs a retake.
        return 0
    if help_streak >= 4:
        return 5
    # arithmetic_slip/conceptual_misconception ramp 1->4 on genuine mistakes
    return min(help_streak + 1, 4)


# =============================================================================
# Gate G — hint generation, then a SEPARATE leakage-guard pass
# =============================================================================

# How to talk to the child, by grade (Socratic, one question at a time). Appended to the hint and
# counter-question prompts so a Grade 2 and a Grade 9 child are not spoken to the same way.
_GRADE_VOICE = {
    "young": "The student is in Grade 1-2. Very short sentences, one question, playful and warm. Use things they know: fingers, fruit, toys, pencils. No abstract words.",
    "middle": "The student is in Grade 3-5. Simple words. Ask them to show or say their thinking. A real-life or picture example helps.",
    "upper": "The student is in Grade 6-8. Ask them to break the problem into smaller steps and to justify. A counterexample is fine.",
    "senior": "The student is in Grade 9-10. Expect clear reasoning and evidence. Ask them to check their own result.",
}
_TONE_RULES = (
    "TONE: be specific about what is right or wrong in THEIR step (not 'Amazing!'). Never shame or compare. "
    "Ask at most ONE question. If their writing was unclear, say what you could not read instead of guessing."
)


def _voice(grade: int | None) -> str:
    band = None if grade is None else "young" if grade <= 2 else "middle" if grade <= 5 else "upper" if grade <= 8 else "senior"
    return _TONE_RULES + ("\n" + _GRADE_VOICE[band] if band else "")


_HINT_LEVEL_NAMES = {
    1: "L1 metacognitive prompt — ask the student to check their own work, no new information",
    2: "L2 concept cue — name the concept they need without applying it for them",
    3: "L3 targeted procedural cue — point at the specific procedure/step without doing it",
    4: "L4 analogous micro-example — a DIFFERENT simpler example illustrating the same concept",
}

_HINT_SYSTEM_PROMPT = """You write a single short hint for a student stuck on a \
guided-practice question. You must generate a hint at EXACTLY the level given \
— do not escalate or de-escalate it yourself.

RULES:
- Never state the final answer or a numerically/symbolically equivalent form of it.
- Never write out the next correct step for them — nudge toward finding it themselves.
- One or two sentences. Plain, encouraging, age-appropriate language.
- If misconception info is given, target THAT misconception specifically.

Output ONLY a JSON object: {"hint_text": "<the hint>"}
Output ONLY the JSON object, no markdown fences, no other text."""

_LEAKAGE_SYSTEM_PROMPT = """You are a safety check. Given a question's final \
answer and a candidate hint that's about to be shown to a student, determine \
whether the hint reveals the final answer — directly, or in an equivalent \
form (a paraphrase, a numerically equal value, a fully-worked next step that \
trivially completes the problem).

Output ONLY a JSON object: {"leaks_answer": true|false, "reason": "<short reason>"}
Be strict — when genuinely unsure, say leaks_answer: true. A rejected safe \
hint costs nothing; a leaked answer defeats the entire point of this tool.
Output ONLY the JSON object, no markdown fences, no other text."""


async def _llm_call(system_prompt: str, user_prompt: str, *, ollama_base_url, ollama_model,
                     openai_api_key, local_enabled, timeout_sec) -> tuple[dict | None, str]:
    result = None
    source = "local"
    if local_enabled:
        try:
            async with httpx.AsyncClient(timeout=timeout_sec) as client:
                resp = await client.post(
                    f"{ollama_base_url}/api/chat",
                    json={
                        "model": ollama_model,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                        "stream": False,
                        "options": {"temperature": 0.3},
                        "keep_alive": -1,
                    },
                )
                resp.raise_for_status()
                content = resp.json().get("message", {}).get("content", "")
                result = _extract_json(content)
        except Exception as exc:
            logger.warning("Practice LLM call: local failed: %s", exc)
            result = None
    if result is None and openai_api_key:
        source = "cloud"
        try:
            from app import llm_client

            client = llm_client.get_chat_client(openai_api_key)
            resolved_model = llm_client.resolve_chat_model("gpt-4o-mini", vision=False)
            resp = await client.chat.completions.create(
                model=resolved_model,
                temperature=0.3,
                timeout=timeout_sec,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            )
            result = _extract_json(resp.choices[0].message.content or "")
        except Exception as exc:
            logger.warning("Practice LLM call: cloud fallback failed: %s", exc)
            result = None
    if result is None:
        source = "none"
    return result, source


async def generate_hint(
    question: PracticeQuestion,
    hint_level: int,
    validation: dict,
    *,
    ollama_base_url: str,
    ollama_model: str,
    openai_api_key: str,
    local_enabled: bool,
    timeout_sec: int = 20,
) -> dict:
    """Returns {"hint_text": str, "source": str}. hint_level must be 1-4 (L0/L5 handled by the caller)."""
    if hint_level not in _HINT_LEVEL_NAMES:
        return {"hint_text": "", "source": "none"}

    misconception = None
    if validation.get("misconception_code") and question.known_misconceptions:
        misconception = next(
            (m for m in question.known_misconceptions if m.get("code") == validation["misconception_code"]),
            None,
        )
    user_prompt = (
        f"Question: {question.text}\n"
        f"Hint level to write: {_HINT_LEVEL_NAMES[hint_level]}\n"
        f"Student's situation: {validation.get('validation_status')}"
        + (f", misconception: {misconception}" if misconception else "")
    )

    result, source = await _llm_call(
        _HINT_SYSTEM_PROMPT + "\n\n" + _voice(validation.get("grade")), user_prompt,
        ollama_base_url=ollama_base_url, ollama_model=ollama_model,
        openai_api_key=openai_api_key, local_enabled=local_enabled, timeout_sec=timeout_sec,
    )
    hint_text = (result or {}).get("hint_text", "").strip() if result else ""
    return {"hint_text": hint_text, "source": source}


async def check_hint_leakage(
    question: PracticeQuestion,
    hint_text: str,
    *,
    ollama_base_url: str,
    ollama_model: str,
    openai_api_key: str,
    local_enabled: bool,
    timeout_sec: int = 20,
) -> bool:
    """
    Second, SEPARATE pass — the PRD requires this not be the same call that
    generated the hint. Returns True (leak detected — caller must not show
    this hint) on any failure/uncertainty, never False by default.
    """
    if not hint_text:
        return False
    user_prompt = (
        f"Question: {question.text}\n"
        f"Final answer: {json.dumps(question.final_answer) if question.final_answer else '(not specified)'}\n"
        f"Candidate hint: {hint_text}"
    )
    result, source = await _llm_call(
        _LEAKAGE_SYSTEM_PROMPT, user_prompt,
        ollama_base_url=ollama_base_url, ollama_model=ollama_model,
        openai_api_key=openai_api_key, local_enabled=local_enabled, timeout_sec=timeout_sec,
    )
    if result is None:
        logger.warning("Practice leakage check unavailable (source=%s) — failing closed", source)
        return True
    return bool(result.get("leaks_answer", True))


async def generate_safe_hint(
    question: PracticeQuestion,
    hint_level: int,
    validation: dict,
    *,
    grade: int | None = None,
    ollama_base_url: str,
    ollama_model: str,
    openai_api_key: str,
    local_enabled: bool,
) -> tuple[str, int]:
    """Shared by process_attempt's Gate G and the counter-question /explain
    endpoint's follow-up hint — generate + leakage-check + fall back to a
    safe generic hint on any failure/leak, exactly once, in one place.
    Returns (hint_text, effective_hint_level) — effective_hint_level is
    hint_level unchanged, or 1 if a leak/failure forced the generic fallback."""
    hint = await generate_hint(
        question, hint_level, {**validation, "grade": grade},
        ollama_base_url=ollama_base_url, ollama_model=ollama_model,
        openai_api_key=openai_api_key, local_enabled=local_enabled,
    )
    leaked = await check_hint_leakage(
        question, hint["hint_text"],
        ollama_base_url=ollama_base_url, ollama_model=ollama_model,
        openai_api_key=openai_api_key, local_enabled=local_enabled,
    )
    if leaked or not hint["hint_text"]:
        return "Try re-checking your last step against what the question is asking.", 1
    return hint["hint_text"], hint_level


# =============================================================================
# Counter-question — the "productive struggle" step BEFORE Gate G's hint
# =============================================================================
# Implements the NBER field-experiment finding (6,000+ middle-school
# students): AI support is most effective when it intervenes with a
# reflection prompt right after a mistake, not by immediately becoming more
# helpful — asking a student to explain their own reasoning first, before
# any hint, measurably improved recovery on the next attempt. Only fires on
# a student's FIRST genuine mistake on a question (see process_attempt);
# repeated mistakes go straight to the normal L1-L4 hint ladder.

_COUNTER_QUESTION_SYSTEM_PROMPT = """You write ONE short question that asks a \
student to explain their OWN reasoning at the exact step where they just made \
a mistake — this is the FIRST response to a genuine mistake, asked BEFORE any \
hint, not a hint itself.

RULES:
- Ask about WHAT they did or WHY, never whether it's right — e.g. "What \
identity did you use to expand that?" or "Walk me through how you got that \
number." Never phrase it in a way that hints at the mistake (asking "are you \
sure that's the right formula" already reveals their formula choice is the \
problem — don't do this).
- Reference their actual written step, not a generic prompt.
- Never state or imply the correct answer, method, or what's wrong with theirs.
- One short, natural-sounding question — a student will hear this read aloud.

Output ONLY a JSON object: {"counter_question": "<the question>"}
Output ONLY the JSON object, no markdown fences, no other text."""


async def generate_counter_question(
    question: PracticeQuestion,
    error_step_text: str,
    *,
    grade: int | None = None,
    ollama_base_url: str,
    ollama_model: str,
    openai_api_key: str,
    local_enabled: bool,
    timeout_sec: int = 20,
) -> dict:
    """Returns {"counter_question": str, "source": str}. An empty
    counter_question (LLM unavailable/malformed) is the caller's signal to
    fall back to an ordinary hint instead — a missing question shouldn't
    leave the student with nothing."""
    user_prompt = (
        f"Question: {question.text}\n"
        f"The student's step where the mistake was made: {error_step_text}"
    )
    result, source = await _llm_call(
        _COUNTER_QUESTION_SYSTEM_PROMPT + "\n\n" + _voice(grade), user_prompt,
        ollama_base_url=ollama_base_url, ollama_model=ollama_model,
        openai_api_key=openai_api_key, local_enabled=local_enabled, timeout_sec=timeout_sec,
    )
    counter_question = (result or {}).get("counter_question", "").strip() if result else ""
    return {"counter_question": counter_question, "source": source}


# =============================================================================
# Attempt review — on-demand "conceptual error / perfect answer / tip" panel
# =============================================================================
# Deliberately NOT part of Gates G/H above. Hints (generate_hint) and the
# leakage guard (check_hint_leakage) exist specifically to keep a student
# reasoning for themselves WHILE an attempt is still in progress — the
# opposite of what's needed here. This is a post-hoc review of a FINISHED
# attempt: what specifically was wrong, and what a complete answer actually
# looks like. Revealing the answer is the entire point, so this must only
# ever be surfaced alongside a finished attempt's own review UI, never
# folded into hint_text or shown while hinting is still active.


# =============================================================================
# Classroom Brain chat — a student asking about their active question
# =============================================================================


# =============================================================================
# Attempt-history pruning — bound the raw history to the most recent N per
# question, consolidating anything older into a PracticeAttemptSummary
# first rather than just discarding it.
# =============================================================================

_KEEP_RECENT_ATTEMPTS = 10


async def prune_old_attempts_with_summary(
    db: AsyncSession, question_id: uuid.UUID, station_id: uuid.UUID | None,
) -> None:
    """
    Keeps only the most recent _KEEP_RECENT_ATTEMPTS completed attempts for
    a question as full rows/images; anything older is consolidated into ONE
    PracticeAttemptSummary row (see that model's own docstring for why) and
    then genuinely deleted — rows and stored image/audio blobs both. An
    unattended auto-capture station can generate a lot of these; on real
    usage this often includes a large share of redundant or off-topic
    re-reads (process_attempt's own "stop auto-capture once solved" fix
    was added after measuring 51% of one question's full history landing
    as exactly that) — summarizing rather than keeping every row bounds
    storage growth without silently losing the struggle/progress signal.

    Called after every attempt completes (see process_attempt) — a no-op
    whenever the count is still at or under the cap, so this only actually
    does anything once in a while, not on every single call.
    """
    rows = (
        await db.execute(
            select(PracticeAttempt)
            .where(PracticeAttempt.question_id == question_id, PracticeAttempt.status == "complete")
            .order_by(PracticeAttempt.created_at.desc())
        )
    ).scalars().all()
    if len(rows) <= _KEEP_RECENT_ATTEMPTS:
        return
    to_prune = rows[_KEEP_RECENT_ATTEMPTS:]  # everything past the most recent N

    misconception_counts: dict[str, int] = {}
    hint_level_counts: dict[str, int] = {}
    solved = False
    saw_guardian_required = False
    for a in to_prune:
        if a.misconception_code:
            misconception_counts[a.misconception_code] = misconception_counts.get(a.misconception_code, 0) + 1
        if a.hint_level is not None:
            key = str(a.hint_level)
            hint_level_counts[key] = hint_level_counts.get(key, 0) + 1
        if a.student_state == "solved":
            solved = True
        if a.student_state == "guardian_required":
            saw_guardian_required = True

    # "Needs another pass at this" — not solved in this batch, OR it hit
    # the teacher-escalation ceiling, OR enough DIFFERENT misconceptions
    # showed up that one hint clearly wasn't addressing the real gap.
    revision_required = (not solved) or saw_guardian_required or len(misconception_counts) >= 2

    db.add(PracticeAttemptSummary(
        question_id=question_id,
        station_id=station_id,
        attempts_summarized=len(to_prune),
        first_attempt_at=min(a.created_at for a in to_prune),
        last_attempt_at=max(a.created_at for a in to_prune),
        solved=solved,
        revision_required=revision_required,
        misconception_codes=misconception_counts or None,
        hint_levels_seen=hint_level_counts or None,
    ))

    for a in to_prune:
        if a.image_path:
            await storage_service.delete_blob(a.image_path)
        if a.audio_path:
            await storage_service.delete_blob(a.audio_path)
        await db.delete(a)
    await db.commit()


# =============================================================================
# Station-scoped notes/quiz — the voice-command analogs of a session's
# generate_notes/generate_quiz, scoped to ONE student's station history
# instead of a whole lecture. Reuses the same local-Ollama-first/cloud-
# fallback _llm_call already proven for hints/chat, and the same
# retained-rows + PracticeAttemptSummary sources prune_old_attempts_with_
# summary above already maintains — no new data collection, just a new
# way of reading it.
# =============================================================================


# =============================================================================
# Main orchestrator — Gates A-H for one attempt
# =============================================================================

def _what_is_wrong(question: PracticeQuestion, step_text: str, validation: dict) -> str:
    """A plain sentence for the pinpointer: what the checker found wrong in this line."""
    bits = [f"The checker's verdict: {str(validation.get('reason_code') or validation.get('validation_status') or 'a mistake').replace('_', ' ')}"]
    if validation.get("misconception_code"):
        bits.append(f"likely misconception: {str(validation['misconception_code']).replace('_', ' ')}")
    fa = question.final_answer
    if fa:
        bits.append(f"the correct final answer is {json.dumps(fa) if not isinstance(fa, str) else fa}")
    bits.append(f"the question is: {question.text[:160]}")
    return "; ".join(bits) + f". The child wrote: {step_text}"


def _crop_matches(step_text: str, blind: list[str]) -> bool:
    """Does a blind reading of a cropped line say what the step says? Exact ordered match for math/symbols, fuzzy letters otherwise."""
    import difflib

    from app.ocr import hybrid_ocr

    if hybrid_ocr._has_math_or_symbol(step_text):
        # Accept an exact ordered match on ANY individual line in the crop (so a cut-off edge fragment of a
        # neighbouring line doesn't reject a valid crop) or on the joined crop, while rejecting partial
        # substring hits like "x = 5" inside "3x + 5 = 20" and transposed variables like "5 - 3x" vs "5x - 3".
        candidates = list(blind) + ([" ".join(blind)] if len(blind) > 1 else [])
        return any(hybrid_ocr.same_line_text(step_text, cand) for cand in candidates)
    a = re.sub(r"[^a-z0-9]", "", step_text.lower())
    c = re.sub(r"[^a-z0-9]", "", " ".join(blind).lower())
    return bool(a) and difflib.SequenceMatcher(None, a, c).ratio() >= 0.6


async def _ground_step(
    image_bgr, steps: list[dict], idx: int, api_key: str, model: str, *, use_local_ocr: bool = False,
) -> list[float] | None:
    """
    The real box of one written line. When hybrid local OCR is enabled, try a unique pixel-exact
    RapidOCR row match first (0 vision calls). Otherwise fall back to the labelled-cell look +
    pen-stroke candidate verification.
    """
    text = steps[idx].get("text", "")
    if use_local_ocr:
        from app.config import get_settings
        from app.ocr import hybrid_ocr

        ocr_pass = await hybrid_ocr.run_local_ocr(
            image_bgr, timeout_sec=get_settings().practice_hybrid_ocr_timeout_sec,
        )
        if ocr_pass is not None:
            hit = hybrid_ocr.match_step_to_row(text, ocr_pass.rows)
            if hit is not None:
                return list(hit[1].box)

    cells = await practice_engine.locate_lines(image_bgr, [x.get("text", "") for x in steps], api_key, model)
    pools: list[list[list[float]]] = []
    if cells:
        whole = [min(b[0] for b in cells), min(b[1] for b in cells), max(b[2] for b in cells), max(b[3] for b in cells)]
        near = await asyncio.to_thread(practice_engine.ink_lines, image_bgr, whole)
        cy = (cells[idx][1] + cells[idx][3]) / 2
        pools.append(sorted(near, key=lambda r: abs((r[1] + r[3]) / 2 - cy)))
    whole_page = await asyncio.to_thread(practice_engine.ink_lines, image_bgr, [0, 0, 1000, 1000], 0.0)
    # Anywhere on the page: only boxes that could be a line of writing (wider than tall, not the whole picture), the biggest first.
    h, w = image_bgr.shape[:2]
    likely = [r for r in whole_page if (r[2] - r[0]) * w >= 1.2 * (r[3] - r[1]) * h and (r[3] - r[1]) < 150 and (r[2] - r[0]) > 25]
    pools.append(sorted(likely, key=lambda r: -((r[2] - r[0]) * (r[3] - r[1]))))
    tried: list[list[float]] = []
    for pool in pools:
        for box in pool:
            if any(abs(box[0] - t[0]) < 5 and abs(box[1] - t[1]) < 5 for t in tried):
                continue
            tried.append(box)
            if len(tried) > 2:       # cap vision calls per mark so background marking never starves the next attempt
                return None
            crop = practice_engine.crop_step(image_bgr, box)
            if crop is None:
                continue
            blind = await practice_engine.blind_page_read(crop, api_key, model, is_crop=True)
            if blind and _crop_matches(text, blind):
                return box
    return None


import itertools as _itertools

# Monotonic per-process sequence so ordering works across question changes (attempt_no resets per question).
_station_mark_seq = _itertools.count(1)
# station_key -> (seq, mark_task); only mark_task is cancelled on supersession so _attach_mark always
# runs to persist mark_done=True, log ai_usage, and notify long-poll waiters.
_station_mark_tasks: dict[str, tuple[int, asyncio.Task]] = {}


def _register_station_mark(station_key: str | None, attempt_seq: int, mark_task: asyncio.Task) -> None:
    """Register `mark_task` for `station_key`; cancel whichever mark_task is older by monotonic sequence."""
    if not station_key:
        return
    prev = _station_mark_tasks.get(station_key)
    if prev is not None:
        prev_seq, prev_task = prev
        if prev_seq > attempt_seq and not prev_task.done():
            # A newer attempt already owns marking for this station; cancel this older mark_task instead.
            mark_task.cancel()
            return
        if prev_seq < attempt_seq and not prev_task.done():
            prev_task.cancel()
    _station_mark_tasks[station_key] = (attempt_seq, mark_task)


def _cancel_station_mark(station_key: str | None, *, before_seq: int | None = None) -> None:
    """Cancel an older in-flight background mark_task for a station once fresher work supersedes it."""
    if not station_key:
        return
    prev = _station_mark_tasks.get(station_key)
    if prev is None:
        return
    prev_seq, prev_task = prev
    if before_seq is not None and prev_seq >= before_seq:
        return
    _station_mark_tasks.pop(station_key, None)
    if not prev_task.done():
        prev_task.cancel()


async def _mark_mistake(image_bgr, step: dict, question: PracticeQuestion, validation: dict, api_key: str, model: str,
                        steps: list[dict] | None = None, idx: int = 0, turned: dict | None = None, upright: bool = False,
                        use_local_ocr: bool = False) -> dict | None:
    """Where on the photo the mistake is, or None. Never raises: marking is an extra, grading must not depend on it."""
    from app.ocr import error_mark

    try:
        grounded: list[float] | None = None
        # Fast path 1: RapidOCR already grounded this exact step's pixel box on a level, upright image
        # -> skip straighten() and _ground_step() completely (0 extra vision calls).
        if step.get("bbox_grounded") and step.get("bbox_level") and upright and step.get("bbox"):
            grounded = list(step["bbox"])
        # Fast path 2: image is already upright and we have a step bbox -> accept ONLY when the crop
        # reads as EXACTLY ONE matching line AND ink_lines finds exactly ONE tight ink box whose
        # vertical centre lies inside step["bbox"] without expanding across neighbouring lines.
        elif upright and step.get("bbox"):
            crop = practice_engine.crop_step(image_bgr, step["bbox"])
            if crop is not None:
                blind = await practice_engine.blind_page_read(crop, api_key, model, is_crop=True)
                if blind and len(blind) == 1 and _crop_matches(step.get("text", ""), blind):
                    sy1, sy2 = float(step["bbox"][1]), float(step["bbox"][3])
                    sh = max(1.0, sy2 - sy1)
                    candidates = await asyncio.to_thread(practice_engine.ink_lines, image_bgr, step["bbox"])
                    inside = [
                        b for b in candidates
                        if sy1 <= (b[1] + b[3]) / 2.0 <= sy2 and (b[3] - b[1]) <= sh * 1.4
                    ]
                    if len(inside) == 1:
                        grounded = list(inside[0])

        if grounded is None:
            # Fallback: straighten and ground with capped vision budget.
            straight = await practice_engine.straighten(image_bgr, [x.get("text", "") for x in (steps or [step])], api_key, model, known_upright=upright)
            grounded = await _ground_step(straight, steps or [step], idx, api_key, model, use_local_ocr=use_local_ocr)
            if grounded is None:
                return None   # no verified line: no circle at all, never one drawn on a guess
            if straight is not image_bgr:
                image_bgr = straight
                if turned is not None:
                    turned["image"] = straight    # the caller stores this version of the photo, so the circle lands on what the child sees
        mark = await error_mark.pinpoint(image_bgr, grounded, step.get("text", ""), _what_is_wrong(question, step.get("text", ""), validation), api_key, model)
        if mark is None:    # the circle could not be pinned to one word, but the line itself is known exactly
            mark = {"box": [round(v, 1) for v in grounded], "kind": "line", "token": ""}
        return mark
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.info("mistake marking failed: %s", exc)
        return None


def _encode_stored_jpeg(image_bgr) -> bytes | None:
    ok, buf = cv2.imencode(".jpg", image_bgr, [cv2.IMWRITE_JPEG_QUALITY, 82, cv2.IMWRITE_JPEG_OPTIMIZE, 1])
    return buf.tobytes() if ok else None


async def _persist_mark_result(
    attempt_id: uuid.UUID,
    session_id: str,
    mark: dict | None,
    turned: dict,
    step_index: int | None,
    steps: list[dict],
    tracker: "ai_usage.Tracker | None",
) -> None:
    """Persist mark_done (plus optional mark & rotated photo) atomically so cancellation never orphans a blob."""
    from app.database import _get_session_factory

    saved_path = None
    if mark and turned.get("image") is not None:
        jpeg_bytes = await asyncio.to_thread(_encode_stored_jpeg, turned["image"])
        if jpeg_bytes:
            saved_path = await storage_service.save_practice_attempt_image(session_id, str(attempt_id), jpeg_bytes)
    stale_path: str | None = None
    async with _get_session_factory()() as db:
        attempt = await db.get(PracticeAttempt, attempt_id)
        if attempt is not None:
            if saved_path:
                if attempt.image_path and attempt.image_path != saved_path:
                    stale_path = attempt.image_path
                attempt.image_path = saved_path
            if mark and step_index is not None and 0 <= step_index < len(steps) and attempt.recognized_steps:
                new_steps = [dict(x) for x in attempt.recognized_steps]
                if step_index < len(new_steps):
                    new_steps[step_index]["mark"] = mark       # {"box": [x1,y1,x2,y2] in 0..1000 of the stored photo, "kind": exact|line, "token"}
                    attempt.recognized_steps = new_steps
            meta = dict(attempt.latency_ms_breakdown or {})
            meta["mark_done"] = True
            if tracker is not None and tracker.calls:        # the circle's own AI calls finish after the answer was saved: add them to the record
                meta["ai"] = tracker.summary()
            attempt.latency_ms_breakdown = meta
            await db.commit()
    if stale_path:
        await storage_service.delete_blob(stale_path)


async def _attach_mark(attempt_id: uuid.UUID, session_id: str, mark_task: asyncio.Task, turned: dict, step_index: int | None, steps: list[dict],
                       tracker: "ai_usage.Tracker | None" = None, station_key: str | None = None) -> None:
    """Wait for the circle, store the straightened photo it was drawn on, and record mark_done. Never raises."""
    from app.services import attempt_events

    mark = None
    cancelled = False
    try:
        try:
            mark = await asyncio.wait_for(mark_task, timeout=120)
        except asyncio.CancelledError:
            cancelled = True
            if not mark_task.done():
                mark_task.cancel()
                try:
                    await mark_task
                except BaseException:
                    pass
        except Exception as exc:
            logger.info("mark for attempt %s not ready: %s", attempt_id, exc)
        try:
            # Shield photo save + DB commit so cancellation cannot abort between writing the file and committing.
            await asyncio.shield(
                _persist_mark_result(
                    attempt_id, session_id, None if cancelled else mark, turned, step_index, steps, tracker,
                )
            )
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.warning("could not attach the mark to attempt %s: %s", attempt_id, exc)
    finally:
        if station_key:
            cur = _station_mark_tasks.get(station_key)
            if cur is not None and cur[1] in (asyncio.current_task(), mark_task):
                _station_mark_tasks.pop(station_key, None)
        if tracker is not None and tracker.calls:
            ai_usage.log_line(f"attempt={attempt_id}", tracker)
        attempt_events.notify(attempt_id)


_ROTATE_DEGREES = {
    cv2.ROTATE_90_CLOCKWISE: 90,
    cv2.ROTATE_90_COUNTERCLOCKWISE: 270,
    cv2.ROTATE_180: 180,
}


async def _retry_turned(
    image_bgr, extraction: dict, question_text: str, subject, settings,
    *, cache_key: str | None = None, base_deg: int = 0, raw_image=None,
):
    """
    A page lying on its side (or upside down) is often unreadable the way the camera saw it, and the automatic upright guess can miss it
    (red marker on a wooden table gave no words for it to check). So when a reading came back empty or disagreed with its own second look,
    the photo is turned a quarter each way and half way, each is read and double-checked, and the first turn that reads cleanly is used.
    Returns (extraction, image); both unchanged when no turn helps. Costs extra reads only on an attempt that was failing anyway.
    """
    from app import llm_client

    bad = extraction.get("overall_confidence", 0.0) < 0.4 or not extraction.get("steps")
    key = llm_client.effective_chat_api_key(settings) if hasattr(settings, "llm_provider") else (settings.openai_api_key or "")
    # Skip the 3 serial rotation retries when the model clearly read an upright off-topic page.
    if extraction.get("empty_reason") == "off_topic" and extraction.get("overall_confidence", 0.0) >= 0.80:
        return extraction, image_bgr
    if not bad or not key or extraction.get("empty_reason") == "error":
        return extraction, image_bgr

    async def one(code):
        img = await asyncio.to_thread(cv2.rotate, image_bgr, code)
        ext = await practice_engine.extract_steps(img, question_text, key, subject=subject, model=settings.practice_vision_model, zoom=False)
        if ext.get("empty_reason") == "error" or not ext.get("steps"):
            return None
        for st in ext["steps"]:
            if st.get("bbox"):
                st["bbox"] = practice_engine.refine_bbox(img, st["bbox"])
        ext = await practice_engine.verify_steps(img, ext, key, model=settings.practice_verify_model)
        return (ext, img) if ext.get("overall_confidence", 0.0) >= 0.4 and ext["steps"] and not ext.get("steps_disagreed") else None

    # One turn at a time, the likeliest first, stopping at the first clean read: reading all three at once cost three times as much for the
    # same answer on almost every photo.
    for code in (cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_90_COUNTERCLOCKWISE, cv2.ROTATE_180):
        try:
            r = await one(code)
        except Exception as exc:
            logger.info("practice: turned read failed (%s)", exc)
            continue
        if r:
            logger.info("practice: the page read cleanly once turned; using the turned photo")
            combined_deg = (base_deg + _ROTATE_DEGREES[code]) % 360
            practice_engine.cache_station_rotation(cache_key, combined_deg, raw_image if raw_image is not None else image_bgr)
            return r
    return extraction, image_bgr


def _is_mark_upright(extraction: dict) -> bool:
    """
    True when mistake marking can treat the page as upright (skipping 4 upright_degrees votes):
    - Numeric steps require verified=True on every step.
    - Pure-prose steps (where verify_steps skips setting verified) use high-confidence non-disagreed reads.
    """
    steps = extraction.get("steps") or []
    if not steps:
        return False
    has_digits = any(any(ch.isdigit() for ch in (s.get("text") or "")) for s in steps)
    if has_digits:
        return all(s.get("verified") for s in steps)
    return not extraction.get("steps_disagreed") and float(extraction.get("overall_confidence", 0.0) or 0.0) >= 0.80


def _with_ai(latency: dict) -> dict:
    """The timing record plus what this scan's AI calls cost so far (see app/ai_usage.py)."""
    t = ai_usage.current()
    return {**latency, "ai": t.summary()} if t is not None and t.calls else dict(latency)


async def process_attempt(attempt_id: uuid.UUID, db: AsyncSession, *, image_bytes: bytes | None = None) -> PracticeAttempt:
    import cv2
    import numpy as np

    from app import llm_client
    from app.config import get_settings
    from app.ocr import hybrid_ocr

    settings = get_settings()
    attempt_seq = next(_station_mark_seq)
    chat_api_key = llm_client.effective_chat_api_key(settings)
    ai_usage.install()
    tracker = ai_usage.start()

    attempt = await db.get(PracticeAttempt, attempt_id)
    if not attempt:
        raise ValueError(f"PracticeAttempt {attempt_id} not found")
    question = await db.get(PracticeQuestion, attempt.question_id)
    if not question:
        attempt.status = "failed"
        attempt.error_message = "question_not_found"
        await db.commit()
        return attempt

    # Not every attempt has a station (e.g. a directly-graded teacher
    # attempt with no capture device involved) — default to "front" (no
    # correction) exactly like a station itself would if camera_mount were
    # never set. `station` (possibly None) is reused further down to
    # auto-stop capturing once the question is solved — see there.
    station = None
    camera_mount = "front"
    if attempt.station_id:
        station = await db.get(PracticeStation, attempt.station_id)
        if station:
            camera_mount = station.camera_mount

    # Capture locals before the first commit expires the ORM objects.
    image_path = attempt.image_path
    audio_path = attempt.audio_path
    input_type = attempt.input_type
    initial_meta = dict(attempt.latency_ms_breakdown or {})
    # A question with no answer key (a textbook's, or one written by hand) would be graded by guesswork: write one first.
    if not (question.final_answer or question.expected_solution_graph):
        from app import answer_keys
        session_row = await db.get(Session, attempt.session_id)
        await answer_keys.ensure_key(db, question, session_row.teacher_id if session_row else None, chat_api_key, session_row.grade if session_row else None)
    question_text = question.text

    attempt.status = "processing"
    await db.commit()

    latency: dict[str, object] = {}
    if "upload_bytes" in initial_meta:
        latency["upload_bytes"] = initial_meta["upload_bytes"]
    transcript = ""  # only ever populated on the audio path; kept defined
    # unconditionally so the low-confidence branch below can safely check it
    # regardless of input_type, instead of a locals()-guarded lookup.
    import time as _time
    from app.services.storage_service import load_frame_bytes

    # Load previous attempt early so hybrid OCR can shortcut unchanged pages before calling OpenAI.
    prev_attempt = (
        await db.execute(
            select(PracticeAttempt)
            .where(
                PracticeAttempt.question_id == attempt.question_id,
                PracticeAttempt.id != attempt.id,
                PracticeAttempt.attempt_no < attempt.attempt_no,
            )
            .order_by(PracticeAttempt.attempt_no.desc())
            .limit(1)
        )
    ).scalars().first()
    prev_step_text = prev_attempt.recognized_steps[-1].get("text") if prev_attempt and prev_attempt.recognized_steps else None
    ocr_pass: hybrid_ocr.OcrPass | None = None
    station_cache_key = str(attempt.station_id) if attempt.station_id is not None else None

    if input_type == "audio":
        if not audio_path:
            attempt.status = "failed"
            attempt.error_message = "no_audio_path"
            attempt.latency_ms_breakdown = _with_ai(latency)
            await db.commit()
            if tracker.calls:
                ai_usage.log_line(f"attempt={attempt.id}", tracker)
            return attempt

        from app.services.whisper_service import transcribe as transcribe_cloud

        try:
            audio_bytes = await load_frame_bytes(audio_path)
        except Exception as exc:
            logger.warning("Practice attempt %s: failed to load audio: %s", attempt_id, exc)
            attempt.status = "failed"
            attempt.error_message = f"audio_load_failed: {exc}"
            attempt.latency_ms_breakdown = _with_ai(latency)
            await db.commit()
            if tracker.calls:
                ai_usage.log_line(f"attempt={attempt.id}", tracker)
            return attempt

        # No image-quality gate for a spoken answer — there's no photo to
        # reject for blur/darkness. A garbled/empty transcript surfaces
        # through Gates B/C's own empty_reason mechanism below instead,
        # same role Gate A's rejection plays for the written path.
        attempt.capture_quality_status = "ok"

        # Cloud Whisper (not the short-command local whisper-server) — a
        # spoken answer to a theory question is long-form content, the same
        # category as lecture recording, not a short deliberate command.
        # min_duration_sec is dropped well below the module default (2.0s):
        # this is a deliberate, VAD-stopped recording, not an ambient
        # snippet from a passively-running lecture capture — a short but
        # complete answer ("42", "yes") can legitimately land under 2s once
        # VAD's own silence tail is subtracted, and the default guard would
        # silently blank it, reading as "didn't catch an answer" for
        # something the student actually said.
        t0 = _time.monotonic()
        transcript = ""
        try:
            transcribed = await transcribe_cloud(
                # The browser records webm; the lamp sends WAV. Whisper goes by the file name, so name it truthfully.
                audio_bytes, "answer.wav" if audio_bytes[:4] == b"RIFF" else "answer.webm",
                settings.openai_api_key or "", min_duration_sec=0.5,
                # A one-word answer ("eleven") has few tokens, so its average
                # log-probability sits around -1.0 and the lecture-tuned cut
                # dropped about 1 in 8 of them. Silence is still caught by
                # no_speech_prob.
                min_avg_logprob=-1.5,
            )
            transcript = transcribed.text
        except Exception as exc:
            logger.warning("Practice attempt %s: transcription failed: %s", attempt_id, exc)
        latency["gate_bc_ms"] = round((_time.monotonic() - t0) * 1000, 1)

        t0 = _time.monotonic()
        extraction = await practice_engine.extract_steps_from_text(
            transcript, question_text, chat_api_key,
        )
        latency["gate_bc_ms"] += round((_time.monotonic() - t0) * 1000, 1)
    else:
        if not image_path and image_bytes is None:
            attempt.status = "failed"
            attempt.error_message = "no_image_path"
            attempt.latency_ms_breakdown = _with_ai(latency)
            await db.commit()
            if tracker.calls:
                ai_usage.log_line(f"attempt={attempt.id}", tracker)
            return attempt

        try:
            raw_image_bytes = image_bytes if image_bytes is not None else await load_frame_bytes(image_path)
            if "upload_bytes" not in latency:
                latency["upload_bytes"] = len(raw_image_bytes)

            def _decode_bgr(buf: bytes):
                arr = np.frombuffer(buf, np.uint8)
                return cv2.imdecode(arr, cv2.IMREAD_COLOR)

            image_bgr = await asyncio.to_thread(_decode_bgr, raw_image_bytes)
            if image_bgr is None:
                raise ValueError("could not decode image")
        except Exception as exc:
            logger.warning("Practice attempt %s: failed to load image: %s", attempt_id, exc)
            attempt.status = "failed"
            attempt.error_message = f"image_load_failed: {exc}"
            attempt.latency_ms_breakdown = _with_ai(latency)
            await db.commit()
            if tracker.calls:
                ai_usage.log_line(f"attempt={attempt.id}", tracker)
            return attempt

        # A student holding the device sideways/upside-down is a common real
        # capture mistake — correct it before anything downstream (quality
        # gate, vision, bbox) sees the image.
        original_image_bgr = image_bgr
        image_bgr = await asyncio.to_thread(practice_engine.apply_mount_correction, image_bgr, camera_mount)
        image_bgr = await asyncio.to_thread(practice_engine.crop_to_page, image_bgr)  # overhead camera: drop the desk, keep the page
        pre_orient_bgr = image_bgr
        practice_engine._last_orient_deg.set(0)
        t_orient = _time.monotonic()
        image_bgr = await practice_engine.orient(image_bgr, chat_api_key, station_cache_key)
        latency["orient_ms"] = round((_time.monotonic() - t_orient) * 1000, 1)
        orient_deg = practice_engine._last_orient_deg.get()
        if image_bgr is not original_image_bgr:
            jpeg_bytes = await asyncio.to_thread(_encode_stored_jpeg, image_bgr)
            if jpeg_bytes:
                try:
                    old_path = attempt.image_path
                    new_path = await storage_service.save_practice_attempt_image(
                        attempt.session_id, str(attempt.id), jpeg_bytes,
                    )
                    attempt.image_path = new_path
                    # Commit the new path BEFORE deleting any replaced blob so /photo and crash recovery never 404.
                    await db.commit()
                    if old_path and old_path != new_path:
                        await storage_service.delete_blob(old_path)
                except Exception as exc:
                    logger.warning("Practice attempt %s: failed to save orientation-corrected image: %s", attempt_id, exc)

        # ---- Gate A: capture quality ----
        t0 = _time.monotonic()
        quality = await asyncio.to_thread(practice_engine.check_capture_quality, image_bgr)
        latency["gate_a_ms"] = round((_time.monotonic() - t0) * 1000, 1)
        if not quality.is_valid:
            attempt.capture_quality_status = f"rejected_{quality.reason}"
            attempt.capture_quality_reason = quality.reason
            attempt.status = "complete"  # pipeline ran correctly; the CAPTURE is what needs a retake
            attempt.student_state = "ambiguous"
            attempt.latency_ms_breakdown = _with_ai(latency)
            await db.commit()
            if tracker.calls:
                ai_usage.log_line(f"attempt={attempt.id}", tracker)
            return attempt
        attempt.capture_quality_status = "ok"

        # ---- Hybrid RapidOCR unchanged-page shortcut (auto-capture only; never when child tapped Check / fresh=1) ----
        prev_meta = (prev_attempt.latency_ms_breakdown or {}) if prev_attempt else {}
        prev_ocr_lines = (
            prev_meta.get("ocr_lines")
            if prev_attempt and prev_attempt.status == "complete" and prev_attempt.student_state != "ambiguous"
            and prev_attempt.recognized_steps and prev_meta.get("verified_by")
            else None
        )
        can_local_shortcut = (
            settings.practice_hybrid_ocr_enabled
            and not bool(initial_meta.get("fresh"))
            and isinstance(prev_ocr_lines, list)
            and bool(prev_ocr_lines)
        )
        if can_local_shortcut:
            ocr_pass = await hybrid_ocr.run_local_ocr(
                image_bgr, timeout_sec=settings.practice_hybrid_ocr_timeout_sec,
            )
            if ocr_pass is not None:
                latency["local_ocr_ms"] = ocr_pass.elapsed_ms
                curr_ocr_lines = [r.text for r in ocr_pass.rows]
                latency["ocr_lines"] = curr_ocr_lines
                if (
                    hybrid_ocr.can_shortcut_ocr_pass(ocr_pass)
                    and hybrid_ocr.same_written_steps(curr_ocr_lines, prev_ocr_lines)
                ):
                    # Copy prior steps WITHOUT any old mistake mark (photo position may have shifted),
                    # and re-ground bboxes onto THIS capture's OCR rows.
                    carried_steps = []
                    for s in prev_attempt.recognized_steps:
                        item = {k: v for k, v in s.items() if k not in ("mark", "bbox", "bbox_grounded", "bbox_level")}
                        carried_steps.append(item)
                    carried_ext = {"steps": carried_steps}
                    hybrid_ocr.attach_grounded_boxes(carried_ext, ocr_pass)
                    attempt.recognized_steps = carried_ext["steps"]
                    attempt.recognition_confidence = prev_attempt.recognition_confidence
                    attempt.diagram_context = prev_attempt.diagram_context
                    attempt.validation_status = prev_attempt.validation_status
                    keep = prev_attempt.validation_reason_code in {
                        "non_answer", "no_progress_made", "no_relevant_content",
                        "insufficient_explanation", "insufficient_information", "off_topic_content",
                    }
                    attempt.validation_reason_code = prev_attempt.validation_reason_code if keep else "no_new_work_since_last_capture"
                    attempt.error_step_index = prev_attempt.error_step_index
                    attempt.misconception_code = prev_attempt.misconception_code
                    attempt.student_state = prev_attempt.student_state
                    attempt.hint_level = prev_attempt.hint_level
                    attempt.hint_text = prev_attempt.hint_text
                    attempt.hint_hash = prev_attempt.hint_hash
                    attempt.gate_d_result = prev_attempt.gate_d_result
                    attempt.status = "complete"
                    latency["hybrid_shortcut"] = "unchanged_ocr"
                    latency["verified_by"] = prev_meta.get("verified_by")
                    attempt.latency_ms_breakdown = _with_ai(latency)
                    await db.commit()
                    await db.refresh(attempt)
                    if tracker.calls:
                        ai_usage.log_line(f"attempt={attempt.id}", tracker)
                    return attempt

        # ---- Gates B/C: step extraction (vision) + parallel local RapidOCR + overlapped blind read ----
        t0 = _time.monotonic()
        extract_coro = practice_engine.extract_steps(
            image_bgr, question_text, chat_api_key, subject=question.subject,
            model=settings.practice_vision_model, zoom=False,
        )
        # Launch the blind second read speculatively alongside extraction ONLY when numeric work is
        # expected (math/science subjects, numeric/algebraic domain, or a question containing digits).
        # Prose questions (e.g. English grammar) skip the wasted speculative call; if the child writes
        # digits anyway, verify_steps still performs the blind read cleanly.
        subj_key = _normalize_subject_key(question.subject)
        domain_key = (getattr(question, "answer_domain", "") or "").strip().lower()
        expect_numbers = (
            subj_key in ("math", "physics", "chemistry")
            or domain_key in ("numeric", "algebraic")
            or any(ch.isdigit() for ch in question_text)
        )
        blind_task: asyncio.Task | None = None
        if chat_api_key and expect_numbers:
            blind_task = asyncio.create_task(
                practice_engine.blind_page_read(image_bgr, chat_api_key, settings.practice_verify_model)
            )
        try:
            if settings.practice_hybrid_ocr_enabled and not can_local_shortcut:
                extraction, ocr_pass = await asyncio.gather(
                    extract_coro,
                    hybrid_ocr.run_local_ocr(image_bgr, timeout_sec=settings.practice_hybrid_ocr_timeout_sec),
                )
                if ocr_pass is not None:
                    latency["local_ocr_ms"] = ocr_pass.elapsed_ms
                    latency["ocr_lines"] = [r.text for r in ocr_pass.rows]
            else:
                extraction = await extract_coro
            latency["gate_bc_ms"] = round((_time.monotonic() - t0) * 1000, 1)

            # The AI service itself is down (no credits, bad key, outage): say so, rather than blaming the child's handwriting.
            if extraction.get("empty_reason") == "error" and is_ai_down(extraction.get("error")):
                attempt.status = "failed"
                attempt.error_message = "ai_resting"
                attempt.latency_ms_breakdown = _with_ai(latency)
                await db.commit()
                if tracker.calls:
                    ai_usage.log_line(f"attempt={attempt.id}", tracker)
                return attempt

            # Attach pixel-grounded RapidOCR boxes before refine_bbox; skip refine_bbox on grounded boxes
            # (refine_bbox expands tight boxes into neighbouring lines).
            if settings.practice_hybrid_ocr_enabled and ocr_pass is not None and extraction.get("steps"):
                grounded_count = hybrid_ocr.attach_grounded_boxes(extraction, ocr_pass)
                if grounded_count:
                    latency["ocr_grounded_steps"] = grounded_count
            for step in extraction["steps"]:
                if step.get("bbox") and not step.get("bbox_grounded"):
                    step["bbox"] = practice_engine.refine_bbox(image_bgr, step["bbox"])

            # Blind second reader: if RapidOCR independently confirms every step row-by-row at high confidence,
            # cancel the speculative model blind read and skip waiting on it. Otherwise consume the overlapped task.
            t_ver = _time.monotonic()
            if settings.practice_hybrid_ocr_enabled and hybrid_ocr.verify_with_local_ocr(extraction, ocr_pass):
                latency["verified_by"] = ocr_pass.engine if ocr_pass else "local_ocr"
            else:
                extraction = await practice_engine.verify_steps(
                    image_bgr, extraction, chat_api_key, model=settings.practice_verify_model,
                    blind_task=blind_task,
                )
            latency["verify_ms"] = round((_time.monotonic() - t_ver) * 1000, 1)
        finally:
            if blind_task is not None and not blind_task.done():
                blind_task.cancel()
                try:
                    await blind_task
                except BaseException:
                    pass

        # Refresh station rotation TTL ONLY on verified numeric reads (never on unverified prose
        # confidence alone, so a mis-oriented prose page cannot endlessly renew a stale turn).
        if extraction.get("steps") and all(s.get("verified") for s in extraction["steps"]):
            practice_engine.refresh_station_rotation(station_cache_key, orient_deg, pre_orient_bgr)

        # Only attempt zoomed halves when the photo is actually large enough to split into halves
        # (short side >= 1100 px). Reuse already-fetched blind_lines from the same image when available.
        if (
            settings.practice_vision_zoom
            and (extraction.get("overall_confidence", 0.0) < 0.6 or not extraction["steps"] or extraction.get("steps_disagreed"))
            and extraction.get("empty_reason") != "error"
            and practice_engine.zoom_halves(image_bgr)
        ):
            prior_blind = extraction.get("blind_lines")
            zoomed = await practice_engine.extract_steps(
                image_bgr, question_text, chat_api_key, subject=question.subject,
                model=settings.practice_vision_model, zoom=True,
            )
            if zoomed["steps"]:
                if settings.practice_hybrid_ocr_enabled and ocr_pass is not None:
                    hybrid_ocr.attach_grounded_boxes(zoomed, ocr_pass)
                for step in zoomed["steps"]:
                    if step.get("bbox") and not step.get("bbox_grounded"):
                        step["bbox"] = practice_engine.refine_bbox(image_bgr, step["bbox"])
                zoom_local_verified = bool(
                    settings.practice_hybrid_ocr_enabled and hybrid_ocr.verify_with_local_ocr(zoomed, ocr_pass)
                )
                if not zoom_local_verified:
                    zoomed = await practice_engine.verify_steps(
                        image_bgr, zoomed, chat_api_key, model=settings.practice_verify_model,
                        blind_lines=prior_blind if prior_blind else None,
                    )
                if not zoomed.get("steps_disagreed") and zoomed.get("overall_confidence", 0.0) >= extraction.get("overall_confidence", 0.0):
                    extraction = zoomed
                    # Keep verified_by strictly in sync with the winning zoomed extraction so a later
                    # capture never shortcuts based on stale pre-zoom local OCR agreement.
                    if zoom_local_verified:
                        latency["verified_by"] = ocr_pass.engine if ocr_pass else "local_ocr"
                    else:
                        latency.pop("verified_by", None)
        turned_from = image_bgr
        extraction, image_bgr = await _retry_turned(
            image_bgr, extraction, question_text, question.subject, settings,
            cache_key=station_cache_key, base_deg=orient_deg, raw_image=pre_orient_bgr,
        )
        if image_bgr is not turned_from:     # keep the photo the child sees, and the circle drawn on it, the same turned way
            # Boxes from the pre-turn image no longer align; clear grounded flag so marking re-grounds on the stored turned image.
            for step in extraction.get("steps") or []:
                step.pop("bbox_grounded", None)
                step.pop("bbox_level", None)
            latency.pop("ocr_lines", None)
            latency.pop("verified_by", None)
            jpeg_bytes = await asyncio.to_thread(_encode_stored_jpeg, image_bgr)
            if jpeg_bytes:
                try:
                    old_path = attempt.image_path
                    new_path = await storage_service.save_practice_attempt_image(
                        attempt.session_id, str(attempt.id), jpeg_bytes,
                    )
                    attempt.image_path = new_path
                    # Commit new path BEFORE deleting the replaced file so /photo and crash recovery never 404.
                    await db.commit()
                    if old_path and old_path != new_path:
                        await storage_service.delete_blob(old_path)
                except Exception as exc:
                    logger.warning("Practice attempt %s: failed to save turned image: %s", attempt_id, exc)

    if extraction.get("overall_confidence", 0.0) < 0.4 or not extraction["steps"]:
        # Low confidence — never infer an error, ask for a clearer capture instead.
        # empty_reason distinguishes WHY nothing was extracted: a genuinely
        # illegible/blurry photo needs a recapture, but a perfectly sharp
        # photo of unrelated content needs a different message entirely —
        # collapsing both into "couldn't read that clearly" was a real bug
        # (caught 2026-09-10: a clean, legible textbook photo on the wrong
        # topic was reported to the student as an image-quality problem).
        empty_reason = extraction.get("empty_reason", "illegible")
        reason_code = {
            "illegible": "capture_illegible",
            "off_topic": "off_topic_content",
            "blank": "blank_page",
            "error": "recognition_unavailable",
        }.get(empty_reason, "capture_illegible")

        # For audio specifically: if Whisper actually transcribed real text
        # but the SEPARATE step-extraction call still classified it as
        # blank/off-topic/illegible, that raw transcript would otherwise be
        # silently discarded — leaving no way to tell "the mic heard
        # nothing" apart from "the mic heard something but the classifier
        # threw it away." Always surface what was actually heard.
        steps_to_store = extraction["steps"]
        if input_type == "audio" and not steps_to_store and transcript.strip():
            steps_to_store = [{"text": transcript.strip(), "bbox": None, "confidence": extraction.get("overall_confidence", 0.0)}]
            if empty_reason == "blank":
                # "blank" specifically means Whisper itself heard nothing —
                # contradicted by having real transcript text here, so this
                # is actually the off-topic/unclear case, not a silent mic.
                reason_code = "off_topic_content"

        attempt.recognized_steps = steps_to_store
        attempt.recognition_confidence = extraction.get("overall_confidence", 0.0)
        attempt.validation_status = "ambiguous"
        attempt.validation_reason_code = reason_code
        attempt.student_state = "ambiguous"
        attempt.status = "complete"
        attempt.latency_ms_breakdown = _with_ai(latency)
        await db.commit()
        if tracker.calls:
            ai_usage.log_line(f"attempt={attempt.id}", tracker)
        from app.services import attempt_events

        attempt_events.notify(attempt.id)
        return attempt

    attempt.recognized_steps = extraction["steps"]
    attempt.recognition_confidence = extraction["overall_confidence"]
    attempt.diagram_context = extraction.get("diagram_context")

    # Reload prev_attempt fresh from DB in case a concurrent earlier attempt finished while extraction ran.
    prev_attempt = (
        await db.execute(
            select(PracticeAttempt)
            .where(
                PracticeAttempt.question_id == attempt.question_id,
                PracticeAttempt.id != attempt.id,
                PracticeAttempt.attempt_no < attempt.attempt_no,
            )
            .order_by(PracticeAttempt.attempt_no.desc())
            .limit(1)
            .execution_options(populate_existing=True)
        )
    ).scalars().first()
    prev_step_text = prev_attempt.recognized_steps[-1].get("text") if prev_attempt and prev_attempt.recognized_steps else None

    # Near-duplicate guard: require exact digits, signs, symbols and words on math lines so fixing
    # "x = 6" -> "x = 5", "12 - 5" -> "12 + 5", "sin 30" -> "cos 30", or "x = -4" -> "x = 4"
    # is never carried forward as the old mistake. Pure-prose lines still allow small OCR spelling jitter.
    def _normalize(steps: list[dict]) -> str:
        joined = " ".join(s.get("text", "") for s in steps)
        return re.sub(r"[^a-z0-9]+", "", joined.lower())

    replying = bool(initial_meta.get("fresh")) and bool(
        prev_attempt and prev_attempt.hint_text and prev_attempt.student_state in ("stuck", "misconception")
    ) and is_non_answer([x.get("text", "") for x in extraction["steps"]])
    # An earlier look that never produced a verdict ("ambiguous": unreadable, or two readings disagreed) has nothing to carry forward: the same
    # writing read properly this time must be graded, not given the old "no result".
    if (prev_attempt and prev_attempt.recognized_steps and prev_attempt.status == "complete" and not replying
            and prev_attempt.student_state != "ambiguous"):
        curr_step_texts = [s.get("text", "") for s in extraction["steps"]]
        prev_step_texts = [s.get("text", "") for s in prev_attempt.recognized_steps]
        if hybrid_ocr.same_written_steps(curr_step_texts, prev_step_texts):
            attempt.validation_status = prev_attempt.validation_status
            # Keep what the result MEANT when it was "nothing to credit yet" or "I don't know": the screen words those differently
            # from real progress, and "no new work" would turn them back into "Looking good".
            keep = prev_attempt.validation_reason_code in {"non_answer", "no_progress_made", "no_relevant_content", "insufficient_explanation",
                                                            "insufficient_information", "off_topic_content"}
            attempt.validation_reason_code = prev_attempt.validation_reason_code if keep else "no_new_work_since_last_capture"
            attempt.error_step_index = prev_attempt.error_step_index
            attempt.misconception_code = prev_attempt.misconception_code
            attempt.student_state = prev_attempt.student_state
            attempt.hint_level = prev_attempt.hint_level
            attempt.hint_text = prev_attempt.hint_text
            attempt.hint_hash = prev_attempt.hint_hash
            attempt.gate_d_result = prev_attempt.gate_d_result
            attempt.status = "complete"
            attempt.latency_ms_breakdown = _with_ai(latency)
            await db.commit()
            await db.refresh(attempt)
            if tracker.calls:
                ai_usage.log_line(f"attempt={attempt.id}", tracker)
            return attempt

    # help_streak = how many consecutive prior attempts on this question were
    # genuine MISTAKES (see _MISTAKE_STATUSES), walking back from the most
    # recent one until the first progressing attempt (or the start).
    # "incomplete"/"ambiguous" attempts are skipped entirely — with a station
    # auto-capturing every 10-20s, several "incomplete" snapshots in a row
    # just mean the student hasn't finished writing yet, not that they're
    # struggling; counting those toward the streak was the actual bug behind
    # captures getting stuck at "guardian_required" almost immediately.
    prior_attempts = (
        await db.execute(
            select(PracticeAttempt)
            .where(
                PracticeAttempt.question_id == attempt.question_id,
                PracticeAttempt.id != attempt.id,
                PracticeAttempt.attempt_no < attempt.attempt_no,
            )
            .order_by(PracticeAttempt.attempt_no.desc())
        )
    ).scalars().all()
    help_streak = 0
    for a in prior_attempts:
        if a.validation_reason_code == "no_new_work_since_last_capture":
            continue  # a carried-forward duplicate, not an independent attempt — see the guard above
        if a.validation_status in ("solved", "valid_progress", "alternative_valid_method"):
            break
        if a.validation_status not in _MISTAKE_STATUSES:
            continue  # incomplete/ambiguous/None — neutral, doesn't count
        help_streak += 1

    # ---- Gate D: deterministic check ----
    t0 = _time.monotonic()
    step_texts = [s.get("text", "") for s in extraction["steps"]]
    # Fresh writing is being graded now: cancel any older in-flight background mark_task
    # for this station (ordered by monotonic attempt_seq, which works across question changes).
    _cancel_station_mark(station_cache_key, before_seq=attempt_seq)

    gate_d_result = run_gate_d(step_texts, prev_step_text, question_text=question_text)
    latency["gate_d_ms"] = round((_time.monotonic() - t0) * 1000, 1)
    attempt.gate_d_result = gate_d_result

    # ---- Gates E/F: solution-path validation + misconception classification ----
    # Grade-aware rigor + library candidates (see misconception_library.py).
    attempt_session = await db.get(Session, attempt.session_id)
    grade_num = misconception_library.parse_grade(attempt_session.grade if attempt_session else None)
    library_candidates = await misconception_library.get_candidates(
        db, _normalize_subject_key(question.subject), question.subject, grade_num,
        f"{question.topic or ''} {question.text}",
    )
    t0 = _time.monotonic()
    non_answer = is_non_answer(step_texts)
    validation = {"validation_status": "incomplete", "reason_code": "non_answer", "error_step_index": None, "misconception_code": None,
                  "confidence": 1.0} if non_answer else await validate_step(
        question, extraction["steps"], gate_d_result,
        ollama_base_url=settings.ollama_base_url,
        ollama_model=settings.ollama_brain_model,
        openai_api_key=chat_api_key,
        local_enabled=settings.practice_local_llm_enabled,
        diagram_context=attempt.diagram_context,
        grade_band=misconception_library.grade_band(grade_num),
        library_misconceptions=library_candidates,
        cloud_model=settings.practice_validate_model,
        confirm_model=settings.practice_validate_confirm_model,
    )
    latency["gate_ef_ms"] = round((_time.monotonic() - t0) * 1000, 1)

    # ---- Re-read before blaming: a misread step must not become the child's "mistake" ----
    bad = validation.get("error_step_index")
    if (
        input_type == "image" and validation["validation_status"] in _MISTAKE_STATUSES
        and bad is not None and 0 <= bad < len(extraction["steps"]) and extraction["steps"][bad].get("bbox")
    ):
        t0 = _time.monotonic()
        step = extraction["steps"][bad]
        reread = await practice_engine.reread_step(
            image_bgr, step["bbox"], question_text, step.get("text", ""), chat_api_key,
            model=settings.practice_vision_model,
        )
        if reread and reread[1] >= 0.6 and not hybrid_ocr.same_line_text(reread[0], step.get("text", "")):
            logger.info("Practice attempt %s: step %d re-read %r -> %r, grading again", attempt_id, bad, step.get("text"), reread[0])
            step["first_reading"] = step.get("text")
            step["text"] = reread[0]
            attempt.recognized_steps = extraction["steps"]
            flag_modified(attempt, "recognized_steps")  # the step dict changed in place; tell the JSON column
            gate_d_result = run_gate_d([s.get("text", "") for s in extraction["steps"]], prev_step_text, question_text=question_text)
            attempt.gate_d_result = gate_d_result
            validation = await validate_step(
                question, extraction["steps"], gate_d_result,
                ollama_base_url=settings.ollama_base_url,
                ollama_model=settings.ollama_brain_model,
                openai_api_key=chat_api_key,
                local_enabled=settings.practice_local_llm_enabled,
                diagram_context=attempt.diagram_context,
                grade_band=misconception_library.grade_band(grade_num),
                library_misconceptions=library_candidates,
                cloud_model=settings.practice_validate_model,
                confirm_model=settings.practice_validate_confirm_model,
            )
        latency["reread_ms"] = round((_time.monotonic() - t0) * 1000, 1)

    attempt.validation_status = validation["validation_status"]
    attempt.validation_reason_code = validation["reason_code"]
    attempt.error_step_index = validation["error_step_index"]
    attempt.misconception_code = validation["misconception_code"]
    attempt.student_state = "stuck" if non_answer else derive_student_state(validation["validation_status"], help_streak)
    # Needs guidance (a wrong answer, "I don't know", ...): lead the child to it in rounds, then show the answer and mark it for revision.
    # A written answer to an explain-it question that is "incomplete" (the usual verdict on a first try at a textbook question) is guided
    # too: waiting in silence, or praising it, is what left children stranded. Numbers and sums are left to finish writing.
    written_now = " ".join(x.get("text", "") for x in extraction["steps"]).strip()
    thin_answer = (validation["validation_status"] == "incomplete" and len(written_now) >= 3
                   and (question.answer_domain or "other") in ("conceptual", "other", "diagram"))
    tutored = non_answer or thin_answer or validation["validation_status"] in _MISTAKE_STATUSES
    if tutored and attempt.student_state == "progressing":
        attempt.student_state = "stuck"
    if tutored:
        from app import tutor
        round_no = tutor.count_help(list(prior_attempts)) + 1
        if attempt.student_state == "guardian_required":
            attempt.student_state = "misconception"

    # Once solved, stop the station's auto-capture loop — same effect as
    # the student tapping Pause themselves. Without this, the loop keeps
    # firing every capture_interval_sec regardless of whether there's
    # still a live question to grade, which measured on real usage
    # (2026-09-24) produced two compounding problems: (1) the very next
    # capture after "solved" — the student closing the notebook, moving
    # their hand away, starting the next problem — reads a genuinely worse
    # frame of a no-longer-relevant page and can flip a correct "solved"
    # back to a false "conceptual_misconception"/"arithmetic_slip", which
    # reads to the student as the hint suddenly being wrong; (2) captures
    # keep piling up against content that has nothing to do with this
    # question at all. On one real question's history this was 39 of 76
    # total attempts (51%) landing as "off_topic_content" — pure waste,
    # not signal. `status = "idle"` is the exact same field the station's
    # own toggle-capturing endpoint sets; the capture device's frontend
    # already reacts to this on its next poll (see the station-status
    # sync effect in practice-station/[stationId]/page.tsx) — no separate
    # signal needed.
    if station is not None and attempt.student_state == "solved" and station.status == "capturing":
        station.status = "idle"

    # Column-level pinpoint for a carry/borrow arithmetic_slip — sharper
    # than circling the whole line (refine_bbox already ran on every
    # step's bbox up above; this narrows the ERROR step specifically down
    # to the one digit a column_hint identifies, e.g. "the ones column"
    # rather than the whole "47+38=815"). Image-only: there's no photo to
    # re-target on the spoken-answer path. Best-effort — silently keeps
    # the step's existing (already refine_bbox'd) bbox on any failure.
    mark_task = None
    turned: dict = {}
    mbad = attempt.error_step_index
    if (settings.practice_mark_mistakes and input_type == "image" and tutored and mbad is not None and 0 <= mbad < len(extraction["steps"])
            and extraction["steps"][mbad].get("bbox") and chat_api_key):
        # Started now and registered immediately (before tutor.respond) so a newer attempt can cancel it cleanly.
        mark_task = asyncio.create_task(_mark_mistake(image_bgr, dict(extraction["steps"][mbad]), question, validation,
                                                      chat_api_key, settings.practice_aux_vision_model,
                                                      steps=[dict(x) for x in extraction["steps"]], idx=mbad, turned=turned,
                                                      upright=_is_mark_upright(extraction),
                                                      use_local_ocr=settings.practice_hybrid_ocr_enabled))
        _register_station_mark(station_cache_key, attempt_seq, mark_task)
    column_hint = validation.get("column_hint")
    if (
        column_hint and input_type == "image" and image_bgr is not None
        and attempt.error_step_index is not None
        and 0 <= attempt.error_step_index < len(extraction["steps"])
    ):
        step = extraction["steps"][attempt.error_step_index]
        if step.get("bbox"):
            column_bbox = practice_engine.locate_arithmetic_column(
                image_bgr, step["bbox"], column_hint["column"],
            )
            if column_bbox:
                step["bbox"] = column_bbox
                attempt.recognized_steps = extraction["steps"]

    # ---- Gates G/H: hint (if needed) + leakage guard ----
    hint_level = 1 if non_answer else select_hint_level(validation["validation_status"], help_streak)
    attempt.hint_level = hint_level
    if tutored:
        if round_no > tutor.MAX_GUIDED:
            tutor.hand_over(attempt)
        else:
            owner = attempt_session.teacher_id if attempt_session else None
            earlier = list(dict.fromkeys(a.hint_text for a in prior_attempts if a.hint_text and a.validation_reason_code != tutor.CARRIED))[:3]
            written = " ".join(x.get("text", "") for x in extraction["steps"])
            t0 = _time.monotonic()
            found = None
            if mbad is not None and 0 <= mbad < len(extraction["steps"]):
                kind = str(validation.get("misconception_code") or validation.get("reason_code") or validation.get("validation_status") or "a mistake").replace("_", " ")
                found = f"line {mbad + 1} ({extraction['steps'][mbad].get('text', '')!r}): {kind}"
            await tutor.respond(db, attempt, question, written, round_no, owner, attempt_session.grade if attempt_session else None,
                                earlier, chat_api_key, still_stuck=non_answer, mistake=found)
            latency["tutor_ms"] = round((_time.monotonic() - t0) * 1000, 1)

    # Productive-struggle step: on the student's FIRST genuine mistake on
    # this question (hint_level==1 only happens on help_streak==0 — see
    # select_hint_level), ask them to explain their own reasoning BEFORE
    # handing them a hint, instead of going straight to Gate G. Repeated
    # mistakes (hint_level 2-4) skip this and go straight to the normal
    # hint ladder below — re-asking a reflection question that didn't
    # resolve things once already reads as repetitive, not supportive.
    if tutored:
        pass    # the tutor above already wrote this try's guidance
    elif hint_level == 1 and validation["validation_status"] in ("arithmetic_slip", "conceptual_misconception"):
        error_step_text = (
            extraction["steps"][attempt.error_step_index].get("text", "")
            if attempt.error_step_index is not None and attempt.error_step_index < len(extraction["steps"])
            else ""
        )
        t0 = _time.monotonic()
        cq = await generate_counter_question(
            question, error_step_text, grade=grade_num,
            ollama_base_url=settings.ollama_base_url,
            ollama_model=settings.ollama_brain_model,
            openai_api_key=chat_api_key,
            local_enabled=settings.practice_local_llm_enabled,
        )
        counter_question_ok = False
        if cq["counter_question"]:
            leaked = await check_hint_leakage(
                question, cq["counter_question"],
                ollama_base_url=settings.ollama_base_url,
                ollama_model=settings.ollama_brain_model,
                openai_api_key=chat_api_key,
                local_enabled=settings.practice_local_llm_enabled,
            )
            counter_question_ok = not leaked
        latency["counter_question_ms"] = round((_time.monotonic() - t0) * 1000, 1)

        if counter_question_ok:
            # hint_text deliberately stays null here — generated only once
            # the student's explanation comes back and doesn't resolve
            # things (see the /explain and /skip-explanation endpoints).
            attempt.counter_question = cq["counter_question"]
        else:
            # Counter-question generation failed or leaked — fall back to
            # an immediate hint rather than leaving the student with
            # nothing at all.
            hint_text, effective_level = await generate_safe_hint(
                question, hint_level, validation, grade=grade_num,
                ollama_base_url=settings.ollama_base_url,
                ollama_model=settings.ollama_brain_model,
                openai_api_key=chat_api_key,
                local_enabled=settings.practice_local_llm_enabled,
            )
            attempt.hint_text = hint_text
            attempt.hint_level = effective_level
            attempt.hint_hash = hashlib.sha256(hint_text.encode()).hexdigest()[:16]
    elif hint_level in (2, 3, 4) or non_answer:
        t0 = _time.monotonic()
        hint_text, effective_level = await generate_safe_hint(
            question, hint_level, validation, grade=grade_num,
            ollama_base_url=settings.ollama_base_url,
            ollama_model=settings.ollama_brain_model,
            openai_api_key=chat_api_key,
            local_enabled=settings.practice_local_llm_enabled,
        )
        latency["gate_g_ms"] = round((_time.monotonic() - t0) * 1000, 1)
        attempt.hint_text = hint_text
        attempt.hint_level = effective_level
        attempt.hint_hash = hashlib.sha256(hint_text.encode()).hexdigest()[:16]
    elif hint_level == 5:
        # Escalating to the teacher shouldn't mean the student sees nothing
        # at all in the meantime — carry forward the last real hint they
        # were given (from the L1-4 attempt right before this one hit the
        # ceiling) so there's still something to try while waiting, rather
        # than a blank "get your teacher" with no other content.
        attempt.hint_text = prev_attempt.hint_text if prev_attempt and prev_attempt.hint_text else None
        attempt.post_hint_outcome = "escalated_to_guardian"

    # ---- Gate H: post-hint outcome, from the PREVIOUS attempt's perspective ----
    if prev_attempt and prev_attempt.hint_level and prev_attempt.hint_level > 0:
        if validation["validation_status"] in ("solved", "valid_progress", "alternative_valid_method"):
            prev_attempt.post_hint_outcome = "resolved"
        elif hint_level == 5:
            prev_attempt.post_hint_outcome = "escalated_to_guardian"
        else:
            prev_attempt.post_hint_outcome = "still_stuck"

    if mark_task is None:
        latency["mark_done"] = True
    attempt.latency_ms_breakdown = _with_ai(latency)
    attempt.status = "complete"
    await db.commit()
    await db.refresh(attempt)
    from app.services import attempt_events

    attempt_events.notify(attempt.id)
    if mark_task is None and tracker.calls:
        ai_usage.log_line(f"attempt={attempt.id}", tracker)
    if mark_task is not None:
        # The circle takes extra AI calls and must not hold the child's answer back (or the database):
        # _attach_mark itself is NOT cancelled on supersession (only mark_task is), so mark_done=True
        # and ai_usage logging are always recorded even if a newer attempt supersedes this mark.
        asyncio.create_task(
            _attach_mark(
                attempt.id, str(attempt.session_id), mark_task, turned, mbad, extraction["steps"],
                tracker, station_key=station_cache_key,
            )
        )
    if attempt.student_state in ("solved", "revision") and station is not None and station.child_id:
        try:                                    # the long-term record is an extra: grading never fails because of it
            from app.services import learning_record

            await learning_record.sync_question(db, station.child_id, station.id, attempt.question_id)
            await db.commit()
        except Exception as exc:
            await db.rollback()
            logger.info("learning record not updated: %s", exc)
    return attempt


# =============================================================================
# Batch student-region detection — one photo covering several students
# =============================================================================


