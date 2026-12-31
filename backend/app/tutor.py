"""
The guided help a child gets when they are stuck, write something wrong, or say "I don't know / help me".

Instead of one hint followed by a wait ("take a moment to review your explanation"), Drishti reads what the child actually wrote,
goes back to the textbook's own explanation of the idea, and leads them towards the answer with one guiding question at a time.
Four guided rounds, each nearer the answer. After the fifth try that still needs help the answer is shown and the question is
marked for revision, which the parent sees as "needs revision".
"""
import logging
import uuid

from sqlalchemy import select

from app import answer_keys
from app.models.practice_attempt import PracticeAttempt
from app.models.practice_question import PracticeQuestion
from app.models.textbook import Textbook

log = logging.getLogger(__name__)

MAX_GUIDED = 4          # guided rounds; the next try that needs help shows the answer
HELP_REASONS = ("non_answer", "asked_for_help", "spoken_reply")
CARRIED = "no_new_work_since_last_capture"
_MISTAKES = ("arithmetic_slip", "conceptual_misconception", "unsupported")

_ROUND = {
    1: "ROUND 1 of 4. Tell the child, in simple words, what the textbook says about the idea behind this question. Do NOT give any step "
       "of the answer. End with ONE easy question that makes them think about the idea.",
    2: "ROUND 2 of 4. Look at what they wrote and what they got right or wrong. Approach the idea from a different side than before "
       "(an everyday example). Do NOT give any step of the answer. End with ONE more specific question.",
    3: "ROUND 3 of 4. You may now give the FIRST step of the answer, in your own words. Then ask them to work out the next step.",
    4: "ROUND 4 of 4. Walk through all of the answer EXCEPT the last step or last part, simply, and ask them to say or write that last part.",
}

_SYSTEM = """You are a patient, encouraging school teacher guiding one child who is stuck. You are given the question, the correct
answer and steps (for YOUR eyes: never state the final answer, and never reveal more than the round allows), the textbook's own text on
the idea, what the child wrote (read by a camera, so it may contain small misreadings: read it generously), and what you already said.

Your reply has three parts:
1. "understood": one short sentence that ONLY restates what the child wrote or said, so they feel heard. Do not judge it ("instead of", "which is
   wrong"), and never say what they were thinking or why; you do not know that. Good: "You wrote 3 + 13." Bad: "You wrote 3 + 13, which is adding
   instead of multiplying." For example
   ("You wrote that a balanced equation has the same atoms on both sides."). When you mention a number, sign or
   formula they wrote, copy it EXACTLY as it appears in THE CHILD WROTE: never compute, correct or invent a number. If unsure, describe
   it without numbers. If they wrote nothing useful or said
   they do not know, say that is fine and name what they should start from. Never say they are wrong harshly.
2. "teach": 1 to 3 short sentences of explanation, in the textbook's own idea and words made simpler, for the child's grade.
3. "ask": ONE guiding question that leads them one small step further.
Never repeat an earlier reply; use new words or a new example. Plain text, no lists, no markdown. Total under 75 words, in short sentences a child can
take in at once: no sentence over about 18 words.

HOW TO HELP, by the kind of mistake (you are told what the checker found in WHAT IS WRONG). These rules decide WHAT to say and win over the round's
wording about teaching; the round's limit on how much of the answer to reveal still holds:
- A SLIP (wrong sign or operation, a copied number, an arithmetic slip, a missed step): do NOT re-teach the whole idea. Send the child to the exact
  place: name the thing to look at ("the sign in the middle of your line", "the number you carried") and give them a question that makes them compare
  it with the question or with what they know ("What does the question's sign tell you to do? Is that what your line did?"). Never say "wrong" or
  "incorrect"; let the comparison show it.
- A MISUNDERSTANDING of the idea: give ONE tiny worked example with DIFFERENT, smaller numbers, completely, then ask for the original in the same
  way. The example must fit this exact question (for multiplying: 2 x 4 means 4 + 4; do not use baskets or apples unless the question is about them).
- NOTHING WRITTEN or "I don't know": make the first step so small they cannot fail ("What is the question asking you to find?").
Always end with a question they can answer in a few words or one line of writing. Be warm, specific and never generic: a hint that would suit any
question is a bad hint.

4. "verdict": ONLY when the child answered ALOUD (you are told so): "correct" if what they said covers the key points of the correct answer
   (wording may differ, small slips are fine), "partial" if some of it does, otherwise "not_yet". When "correct", "ask" may be empty and
   "teach" should briefly confirm the answer. When unsure, say "partial".

Output ONLY JSON: {"understood": "...", "teach": "...", "ask": "...", "verdict": "correct|partial|not_yet"}"""


def _grounded(sentence: str, written: str) -> bool:
    """Every number in a sentence that claims to quote the child must be one the child actually wrote."""
    import re
    seen = set(re.findall(r"\d+(?:\.\d+)?", written))
    return all(n in seen for n in re.findall(r"\d+(?:\.\d+)?", sentence))


def is_help_attempt(a: PracticeAttempt) -> bool:
    """An earlier try that needed guidance: a wrong answer, "I don't know", or a tap on Help. A page seen again unchanged does not count twice."""
    if a.validation_reason_code in (CARRIED, "local_final_answer"):
        return False
    if a.validation_reason_code in HELP_REASONS:
        return a.input_type == "text" or "gate_d_ms" in (a.latency_ms_breakdown or {})
    if a.student_state in ("stuck", "misconception") and a.hint_text and a.hint_level and "gate_d_ms" in (a.latency_ms_breakdown or {}):
        return True       # an incomplete written answer that was guided
    return a.validation_status in _MISTAKES


def count_help(prior_newest_first: list[PracticeAttempt]) -> int:
    """How many tries since the child last got somewhere that needed guidance."""
    n = 0
    for a in prior_newest_first:
        if a.validation_status in ("solved", "valid_progress", "alternative_valid_method"):
            break
        n += is_help_attempt(a)
    return n


def fallback(round_no: int, question: str) -> str:
    return ("Let's go back to the question together: " + question[:160] + " What is it asking you to find or explain? Tell me one thing you already know about it."
            if round_no <= 2 else "Let's break it into smaller parts. What is the very first thing you would write or say about it?")


async def respond(db, attempt: PracticeAttempt, question: PracticeQuestion, written: str, round_no: int, parent_id: uuid.UUID | None,
                  grade: str | None, earlier: list[str], api_key: str, still_stuck: bool = False, spoken: bool = False,
                  mistake: str | None = None) -> None:
    """Fill the attempt with this round's guidance (hint_text). Never raises: with no AI the child still gets a plain nudge."""
    attempt.hint_level = round_no
    attempt.counter_question = None
    text = None
    if api_key:
        try:
            from app.services.practice_service import _call_generate_llm

            books = list((await db.execute(select(Textbook).where(Textbook.parent_id == parent_id))).scalars()) if parent_id else []
            books = [b for b in books if not question.subject or not b.subject or b.subject.lower()[:4] == question.subject.lower()[:4]]
            context = answer_keys.book_context(books, question.text) or "(the textbook has nothing on this: use standard school knowledge)"
            steps = [x.get("step") for g in (question.expected_solution_graph or [])[:1] for x in g.get("steps", []) if x.get("step")]
            user = (f"Grade: {grade or 'school'}. {_ROUND[round_no]}\n\nQUESTION: {question.text}\n"
                    f"CORRECT ANSWER (never state it): {(question.final_answer or {}).get('text', '(not known)')}\nSTEPS: {'; '.join(steps) or '(not known)'}\n\n"
                    f"TEXTBOOK TEXT:\n{context[:6000]}\n\n"
                    + (f"THE CHILD SAID ALOUD (speech to text, may have small errors): {written.strip()[:600]}\n\n" if spoken else
                       f"THE CHILD WROTE: {written.strip()[:600] or '(nothing yet; they asked for help)'}\n\n") +
                    (f"WHAT IS WRONG IN THEIR WORK (for your eyes only; do not state it bluntly or reveal the answer): {mistake[:400]}\n\n" if mistake else "")
                    + f"WHAT YOU ALREADY SAID (oldest first):\n" + ("\n".join(f"- {t}" for t in reversed(earlier[:3])) or "(nothing)"))
            if earlier and still_stuck:
                user += ("\n\nIMPORTANT: the child has just said they do NOT know, or asked for help again, in reply to your last question. "
                         "Do not repeat or reword that question. Make it much smaller, give a bigger clue, or answer the small part yourself and "
                         "ask only for the next piece. Be warm: not knowing twice is normal.")
            from app.config import get_settings

            data = await _call_generate_llm(_SYSTEM, user, api_key, 40, model=get_settings().practice_tutor_model)
            parts = [str(data.get(k) or "").strip() for k in ("understood", "teach", "ask")] if isinstance(data, dict) else []
            if parts and not spoken and parts[0] and not _grounded(parts[0], written):
                # The model misquoted the child (e.g. "= 28" when the page says "= 26"): say it plainly from what was read instead.
                parts[0] = f"You wrote: {written.strip()[:80]}." if written.strip() else ""
            if spoken and isinstance(data, dict) and data.get("verdict") == "correct" and parts and (parts[0] or parts[1]):
                # They said it: the question is done. (The guardian sees it was reached with guidance, as with any hinted solve.)
                attempt.student_state, attempt.validation_status, attempt.validation_reason_code = "solved", "solved", "spoken_answer_correct"
                text = " ".join(p for p in parts[:2] if p)[:800]
            elif parts and parts[2]:
                text = " ".join(p for p in parts if p)[:800]
        except Exception as exc:
            log.warning("tutor reply failed: %s", exc)
    attempt.hint_text = text or fallback(round_no, question.text)
    import hashlib
    attempt.hint_hash = hashlib.sha256(attempt.hint_text.encode()).hexdigest()[:16]


def hand_over(attempt: PracticeAttempt) -> None:
    """The fifth try that still needs help: the answer is next, and the question is marked for revision."""
    attempt.student_state = "revision"
    attempt.hint_level = 5
    attempt.counter_question = None
    attempt.hint_text = "You've worked hard on this one. Let's look at the answer together, and your parent will see it to go over again."
    attempt.post_hint_outcome = "answer_shown_for_revision"
