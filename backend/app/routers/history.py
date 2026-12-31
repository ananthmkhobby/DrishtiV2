"""
A child's past work, for revision: every homework or concept they have worked on, and for each question what they
wrote, how they got there, and what the answer and the idea behind it were.

Nothing new is stored. It reads what practice already keeps: the question, the child's most recent attempts with the
steps read from their notebook (older attempts are folded into a summary row by practice_service, which keeps counts but
not steps), and the review when one was made. The answer to a question is only ever shown once the child has finished
it (solved, or chose to see it); an unfinished question never reveals it here.

Called with the family tablet's token and checks the child belongs to that family, like the rest of /kid/*.
"""
import uuid
from collections import defaultdict

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.dependencies import DB, AnyPrincipal
from app.exceptions import ACIError
from app.models.misconception import Misconception
from app.models.practice_attempt import PracticeAttempt
from app.models.practice_attempt_summary import PracticeAttemptSummary
from app.models.practice_station import PracticeStation
from app.models.session import Session
from app.routers import family

router = APIRouter(prefix="/kid/children/{child_id}/history", tags=["History"])

DONE = ("solved", "revealed")


async def _work(db, child) -> tuple[list[Session], dict[uuid.UUID, PracticeStation]]:
    """The child's stations and the (still existing) homework they belong to."""
    stations = list((await db.execute(select(PracticeStation).where(PracticeStation.child_id == child.id))).scalars().all())
    if not stations:
        return [], {}
    sessions = list((await db.execute(
        select(Session).where(Session.id.in_([s.session_id for s in stations]), Session.teacher_id == child.parent_id,
                              Session.deleted_at.is_(None))
    )).scalars().all())
    by_session = {s.session_id: s for s in stations}
    return sessions, {s.id: by_session[s.id] for s in sessions}


async def _attempts(db, station_ids: list[uuid.UUID]) -> list[PracticeAttempt]:
    if not station_ids:
        return []
    return list((await db.execute(
        select(PracticeAttempt).where(PracticeAttempt.station_id.in_(station_ids), PracticeAttempt.student_state.is_not(None))
        .order_by(PracticeAttempt.created_at)
    )).scalars().all())


async def _summaries(db, station_ids: list[uuid.UUID]) -> list[PracticeAttemptSummary]:
    if not station_ids:
        return []
    return list((await db.execute(
        select(PracticeAttemptSummary).where(PracticeAttemptSummary.station_id.in_(station_ids))
    )).scalars().all())


def _how(prior: list[PracticeAttempt], last: PracticeAttempt) -> str:
    """How a finished question was finished: alone / self_fixed / after_hint / answer_shown."""
    if last.student_state == "revealed":
        return "answer_shown"
    if any((x.hint_level or 0) >= 1 for x in prior):
        return "after_hint"
    if any(x.student_state in family._MISTAKE_STATES for x in prior):
        return "self_fixed"
    return "alone"


def _steps(a: PracticeAttempt | None) -> list[str]:
    out = []
    for s in (a.recognized_steps if a else None) or []:
        text = ((s.get("text") or "") if isinstance(s, dict) else str(s)).strip()
        if text:
            out.append(text)
    return out


def _sentence(total: int, solved: int, alone: int, revisit: int) -> str:
    if not total:
        return "Nothing to show yet."
    parts = [f"You finished {solved} of {total}" + (" questions" if total != 1 else " question")]
    if solved and alone:
        parts.append(f"{alone} on your own")
    text = ", ".join(parts) + "."
    if revisit:
        text += f" {revisit} {'needs' if revisit == 1 else 'need'} revision."
    return text


@router.get("")
async def history(child_id: uuid.UUID, db: DB, p: AnyPrincipal, limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0)):
    """Everything the child has worked on, newest first, each with a one-line summary."""
    child = await family._child_for(db, child_id, p)
    sessions, st_of = await _work(db, child)
    station_ids = [s.id for s in st_of.values()]
    attempts, summaries = await _attempts(db, station_ids), await _summaries(db, station_ids)
    solved = await family._solved(db, station_ids)

    items = []
    for s in sessions:
        st = st_of[s.id]
        mine = [a for a in attempts if a.station_id == st.id]
        folded = [x for x in summaries if x.station_id == st.id]
        if not mine and not folded and s.kind != "concept":
            continue  # never really started
        questions = await family._questions(db, s.id)
        if not questions:
            continue
        done = solved.get(st.id, set())
        by_q: dict[uuid.UUID, list[PracticeAttempt]] = defaultdict(list)
        for a in mine:
            by_q[a.question_id].append(a)
        alone = revisit = 0
        for q in questions:
            seq = by_q.get(q.id, [])
            fin = next((i for i, a in enumerate(seq) if a.student_state in DONE), None)
            if fin is None:
                revisit += q.id not in done and bool(seq or any(x.question_id == q.id for x in folded))
                continue
            how = _how(seq[:fin], seq[fin])
            alone += how in ("alone", "self_fixed")
            revisit += how in ("after_hint", "answer_shown")
        # when the child last worked on it; a concept read with no attempts yet falls back to when they opened it
        stamps = [family._utc(a.created_at) for a in mine] + [family._utc(x.last_attempt_at) for x in folded] or [family._utc(st.created_at)]
        n_done = sum(1 for q in questions if q.id in done)
        items.append({
            "homework_id": str(s.id), "title": s.title, "subject": s.subject, "kind": s.kind,
            "last_worked": max(stamps).isoformat(), "total": len(questions), "solved": n_done,
            "status": family._status(len(questions), n_done), "revisit": revisit,
            "summary": _sentence(len(questions), n_done, alone, revisit),
        })
    items.sort(key=lambda i: i["last_worked"], reverse=True)
    return {"total": len(items), "items": items[offset:offset + limit]}


@router.get("/{homework_id}")
async def history_detail(child_id: uuid.UUID, homework_id: uuid.UUID, db: DB, p: AnyPrincipal):
    """One past homework or concept: the lesson (for a concept) and, per question, the child's own work and what to remember."""
    child = await family._child_for(db, child_id, p)
    sessions, st_of = await _work(db, child)
    hw = next((s for s in sessions if s.id == homework_id), None)
    if hw is None:
        raise ACIError("HISTORY_NOT_FOUND", "I can't find that one.", 404)
    st = st_of[hw.id]
    attempts = [a for a in await _attempts(db, [st.id])]
    folded = [x for x in await _summaries(db, [st.id])]
    questions = await family._questions(db, hw.id)
    codes = {a.misconception_code for a in attempts if a.misconception_code}
    titles = {}
    if codes:
        titles = {m.code: m.title for m in (await db.execute(select(Misconception).where(Misconception.code.in_(codes)))).scalars().all()}

    rows = []
    for q in questions:
        seq = [a for a in attempts if a.question_id == q.id]
        fin = next((i for i, a in enumerate(seq) if a.student_state in DONE), None)
        finished = fin is not None
        last = seq[fin] if finished else (seq[-1] if seq else None)
        mine = _steps(last) or next((_steps(a) for a in reversed(seq) if _steps(a)), [])
        review = (last.review if finished and last else None) or None
        rows.append({
            "question_id": str(q.id), "text": q.text, "topic": q.topic,
            "state": ("answer_shown" if last and last.student_state == "revealed" else "solved") if finished
                     else ("working" if seq or any(x.question_id == q.id for x in folded) else "not_started"),
            "how": _how(seq[:fin], seq[fin]) if finished else None,
            "tries": len(seq) + sum(x.attempts_summarized for x in folded if x.question_id == q.id),
            "my_steps": mine,
            # the answer and the idea behind it are only shown once the child has finished the question
            "answer": ((q.final_answer or {}).get("text") if finished else None),
            "answer_verified": not (isinstance(q.final_answer, dict) and q.final_answer.get("verified") is False),
            "review": ({"mistake": review.get("conceptual_error"), "full_answer": review.get("perfect_answer"), "tip": review.get("tip")}
                       if isinstance(review, dict) else None),
            "struggled_with": sorted({titles.get(a.misconception_code, a.misconception_code) for a in seq if a.misconception_code}),
        })
    n_done = sum(r["state"] in ("solved", "answer_shown") for r in rows)
    alone = sum(r["how"] in ("alone", "self_fixed") for r in rows)
    revisit = sum(r["how"] in ("after_hint", "answer_shown") or r["state"] == "working" for r in rows)
    return {
        "homework_id": str(hw.id), "title": hw.title, "subject": hw.subject, "kind": hw.kind,
        "lesson": hw.lesson if hw.kind == "concept" else None,
        "total": len(rows), "solved": n_done, "summary": _sentence(len(rows), n_done, alone, revisit), "questions": rows,
    }
