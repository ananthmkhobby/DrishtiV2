"""
Home use: a guardian sets homework or a concept to learn (through the MCP server or the guardian
page), a child opens a linked tablet, taps their name and starts. Mapping onto the practice engine:

    guardian = Teacher row    homework / concept = Session (kind)    child seat = PracticeStation (one per child per task)

Guardian routes need a guardian login. Kid routes also accept a linked-tablet token.
"""
import time
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Literal

import asyncio
import sys

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.dependencies import (
    DB, AnyPrincipal, CurrentGuardian, Principal, StationAny, family_id,
)
from app.exceptions import ACIError
from app.models.child import Child
from app.models.device import Device
from app.models.misconception import Misconception
from app.models.practice_attempt import PracticeAttempt
from app.models.practice_attempt_summary import PracticeAttemptSummary
from app.models.practice_question import PracticeQuestion
from app.models.practice_station import PracticeStation
from app.models.session import Session
from app.models.teacher import Teacher
from app import demo, jee_pilot
from app.config import Settings, get_settings
from app.data.coach_cards import card_for
from app.homework_text import guess_meta, non_homework_reason, pdf_text, split_questions
from app.school_note import parse_note, task_title
from app.services import local_grading, personalise, practice_service
from app.services.misconception_library import parse_grade
from app.uploads import read_limited
from app.security import (
    LINK_CODE_TTL, create_station_token, hash_link_code, hash_password, new_link_code, verify_password,
)

router = APIRouter(tags=["Family"])

AVATARS = ("star", "rocket", "fox", "owl", "turtle", "robot", "cat", "dino")


# ─── Schemas ────────────────────────────────────────────────────────────────

class ChildIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    grade: str | None = Field(default=None, max_length=20)
    avatar: Literal["star", "rocket", "fox", "owl", "turtle", "robot", "cat", "dino"] = "star"
    pin: str | None = Field(default=None, pattern=r"^\d{4,6}$")
    reward_minutes: int | None = Field(default=None, ge=0, le=240)
    reward_label: str | None = Field(default=None, max_length=80)
    answer_after_tries: int | None = Field(default=None, ge=1, le=10)
    interests: list[str] | None = Field(default=None, max_length=10)
    city: str | None = Field(default=None, max_length=40)
    area: str | None = Field(default=None, max_length=40)
    school_code: str | None = Field(default=None, max_length=20)  # "" clears it
    multiplayer_ok: bool | None = None


class ChildPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    grade: str | None = Field(default=None, max_length=20)
    avatar: Literal["star", "rocket", "fox", "owl", "turtle", "robot", "cat", "dino"] | None = None
    pin: str | None = Field(default=None, pattern=r"^\d{4,6}$")
    clear_pin: bool = False
    reward_minutes: int | None = Field(default=None, ge=0, le=240)  # 0 turns the reward off
    reward_label: str | None = Field(default=None, max_length=80)
    answer_after_tries: int | None = Field(default=None, ge=0, le=10)  # 0 = never show the answer
    interests: list[str] | None = Field(default=None, max_length=10)
    city: str | None = Field(default=None, max_length=40)
    area: str | None = Field(default=None, max_length=40)
    school_code: str | None = Field(default=None, max_length=20)  # "" clears it
    multiplayer_ok: bool | None = None


class ChildOut(BaseModel):
    id: uuid.UUID
    name: str
    grade: str | None
    avatar: str
    has_pin: bool
    age: int | None = None
    school: str | None = None
    reward_minutes: int | None = None
    reward_label: str | None = None
    answer_after_tries: int | None = None
    interests: list[str] = []
    city: str | None = None
    area: str | None = None
    school_code: str | None = None
    multiplayer_ok: bool = False


class QuestionIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    topic: str | None = Field(default=None, max_length=255)
    difficulty: Literal["easy", "medium", "hard"] | None = None
    answer_domain: Literal["numeric", "algebraic", "conceptual", "diagram", "other"] = "other"
    solution_steps: list[str] = Field(default_factory=list, max_length=20)
    final_answer: str | None = Field(default=None, max_length=1000)
    common_mistakes: list[str] = Field(default_factory=list, max_length=10)


class HomeworkIn(BaseModel):
    child_id: uuid.UUID | None = None  # none = every child in the family
    title: str = Field(min_length=1, max_length=200)
    subject: str = Field(min_length=1, max_length=100)
    grade: str | None = Field(default=None, max_length=50)
    due_on: date | None = None
    questions: list[QuestionIn] = Field(min_length=1, max_length=50)


class JeePilotIn(BaseModel):
    child_id: uuid.UUID | None = None  # none = every child in the family
    subjects: list[Literal["maths", "physics", "chemistry"]] = Field(default_factory=lambda: ["maths", "physics", "chemistry"], min_length=1, max_length=3)


class ConceptIn(BaseModel):
    child_id: uuid.UUID | None = None  # none = every child in the family
    topic: str = Field(min_length=1, max_length=200)
    subject: str = Field(min_length=1, max_length=100)
    grade: str | None = Field(default=None, max_length=50)  # none = the child's own grade
    due_on: date | None = None
    count: int = Field(default=4, ge=1, le=8)


class LinkCodeOut(BaseModel):
    code: str
    expires_at: str


class StartIn(BaseModel):
    pin: str | None = Field(default=None, max_length=6)


class StartOut(BaseModel):
    access_token: str
    station_id: uuid.UUID
    session_id: uuid.UUID
    done: bool


# ─── Helpers ────────────────────────────────────────────────────────────────

def _child_out(c: Child) -> ChildOut:
    return ChildOut(id=c.id, name=c.name, grade=c.grade, avatar=c.avatar, has_pin=bool(c.pin_hash), age=c.age, school=c.school,
                    reward_minutes=c.reward_minutes or None, reward_label=c.reward_label,
                    answer_after_tries=c.answer_after_tries, interests=list(c.interests or []), city=c.city, area=c.area,
                    school_code=c.school_code, multiplayer_ok=bool(c.multiplayer_ok))


def _apply_profile(c: Child, body) -> None:
    """Validate and store the profile fields a parent sent. Anything that isn't allowed is a clear 422, nothing is half saved."""
    try:
        if body.interests is not None:
            c.interests = personalise.clean_interests(body.interests)
        if body.city is not None:
            c.city = personalise.clean_place(body.city, "City")
        if body.area is not None:
            c.area = personalise.clean_place(body.area, "Area")
        if body.school_code is not None:
            c.school_code = personalise.clean_school_code(body.school_code)
    except personalise.ProfileError as exc:
        raise ACIError("BAD_PROFILE", str(exc), 422) from exc
    if body.multiplayer_ok is not None:
        if body.multiplayer_ok and not c.school_code:
            raise ACIError("SCHOOL_CODE_NEEDED", "Add the school code first, so your child only appears to classmates.", 422)
        c.multiplayer_ok = body.multiplayer_ok
    if not c.school_code:
        c.multiplayer_ok = False  # no school, no classmates


async def _child_for(db, child_id: uuid.UUID, p: Principal) -> Child:
    c = await db.get(Child, child_id)
    if not c or c.parent_id != family_id(p):
        raise ACIError("CHILD_NOT_FOUND", "Child not found", 404)
    return c


async def _homework_for(db, hid: uuid.UUID, p: Principal) -> Session:
    s = await db.get(Session, hid)
    if not s or s.deleted_at is not None or s.teacher_id != family_id(p):
        raise ACIError("HOMEWORK_NOT_FOUND", "Homework not found", 404)
    return s


async def _questions(db, session_id: uuid.UUID) -> list[PracticeQuestion]:
    return list((await db.execute(
        select(PracticeQuestion)
        .where(PracticeQuestion.session_id == session_id, PracticeQuestion.status == "approved")
        .order_by(PracticeQuestion.position, PracticeQuestion.created_at, PracticeQuestion.id)
    )).scalars().all())


async def _solved(db, station_ids: list[uuid.UUID]) -> dict[uuid.UUID, set[uuid.UUID]]:
    """station_id -> question ids that child has solved (live attempts or pruned summaries)."""
    out: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    if not station_ids:
        return out
    rows = await db.execute(
        select(PracticeAttempt.station_id, PracticeAttempt.question_id).where(
            PracticeAttempt.station_id.in_(station_ids), PracticeAttempt.student_state.in_(("solved", "revealed"))
        )
    )
    for sid, qid in rows:
        out[sid].add(qid)
    rows = await db.execute(
        select(PracticeAttemptSummary.station_id, PracticeAttemptSummary.question_id).where(
            PracticeAttemptSummary.station_id.in_(station_ids), PracticeAttemptSummary.solved.is_(True)
        )
    )
    for sid, qid in rows:
        out[sid].add(qid)
    return out


async def _stations(db, session_ids: list[uuid.UUID]) -> list[PracticeStation]:
    if not session_ids:
        return []
    return list((await db.execute(
        select(PracticeStation).where(
            PracticeStation.session_id.in_(session_ids), PracticeStation.child_id.is_not(None)
        )
    )).scalars().all())


def _status(total: int, solved: int) -> str:
    return "done" if total and solved >= total else "in_progress" if solved else "new"


# ─── PIN guard (in-memory, per process: 5 wrong tries lock a child for a minute) ──

_PIN_FAILS: dict[uuid.UUID, tuple[int, float]] = {}


def _check_pin(child: Child, pin: str | None) -> None:
    if not child.pin_hash:
        return
    fails, locked_until = _PIN_FAILS.get(child.id, (0, 0.0))
    if locked_until > time.monotonic():
        raise ACIError("PIN_LOCKED", "Too many tries. Wait a minute.", 429)
    if pin and verify_password(pin, child.pin_hash):
        _PIN_FAILS.pop(child.id, None)
        return
    fails += 1
    _PIN_FAILS[child.id] = (0, time.monotonic() + 60) if fails >= 5 else (fails, 0.0)
    raise ACIError("WRONG_PIN", "That PIN isn't right", 403)


# ─── Guardian: family, children, tablets ──────────────────────────────────────

@router.post("/family/link-code", response_model=LinkCodeOut)
async def create_link_code(db: DB, tid: CurrentGuardian):
    guardian = await db.get(Teacher, tid)
    if not guardian:
        raise ACIError("ACCOUNT_NOT_FOUND", "Account not found", 404)
    code = new_link_code()
    expires = datetime.now(timezone.utc) + LINK_CODE_TTL
    guardian.link_code_hash = hash_link_code(code)
    guardian.link_code_expires_at = expires
    await db.commit()
    return LinkCodeOut(code=code, expires_at=expires.isoformat())


class DeviceOut(BaseModel):
    id: uuid.UUID
    label: str
    description: str | None
    created_at: str
    last_seen_at: str | None


class DeviceRename(BaseModel):
    label: str = Field(min_length=1, max_length=80)


def _device_out(d: Device) -> DeviceOut:
    return DeviceOut(id=d.id, label=d.label, description=d.description, created_at=_utc(d.created_at).isoformat(),
                     last_seen_at=_utc(d.last_seen_at).isoformat() if d.last_seen_at else None)


async def _own_device(db, tid: uuid.UUID, device_id: uuid.UUID) -> Device:
    d = await db.get(Device, device_id)
    if d is None or d.family_id != tid or d.revoked_at is not None:
        raise ACIError("DEVICE_NOT_FOUND", "That tablet was not found.", 404)
    return d


@router.get("/family/devices", response_model=list[DeviceOut])
async def list_devices(db: DB, tid: CurrentGuardian):
    """The tablets and phones linked to this family, newest first. Removing one cuts it off at once."""
    rows = (await db.execute(select(Device).where(Device.family_id == tid, Device.revoked_at.is_(None)).order_by(Device.created_at.desc()))).scalars().all()
    return [_device_out(d) for d in rows]


@router.patch("/family/devices/{device_id}", response_model=DeviceOut)
async def rename_device(device_id: uuid.UUID, body: DeviceRename, db: DB, tid: CurrentGuardian):
    d = await _own_device(db, tid, device_id)
    d.label = body.label.strip()
    await db.commit()
    return _device_out(d)


@router.delete("/family/devices/{device_id}", status_code=204)
async def remove_device(device_id: uuid.UUID, db: DB, tid: CurrentGuardian):
    d = await _own_device(db, tid, device_id)
    d.revoked_at = datetime.now(timezone.utc)
    await db.commit()


@router.post("/family/devices/sign-out-all", status_code=204)
async def sign_out_all_devices(db: DB, tid: CurrentGuardian):
    """Every tablet token issued so far stops working, including tablets linked before devices were listed. Tablets link again with a new code."""
    guardian = await db.get(Teacher, tid)
    if guardian is None:
        raise ACIError("ACCOUNT_NOT_FOUND", "Account not found", 404)
    now = datetime.now(timezone.utc)
    guardian.devices_valid_after = now
    for d in (await db.execute(select(Device).where(Device.family_id == tid, Device.revoked_at.is_(None)))).scalars().all():
        d.revoked_at = now
    await db.commit()


@router.post("/children", status_code=201, response_model=ChildOut)
async def add_child(body: ChildIn, db: DB, tid: CurrentGuardian):
    c = Child(
        parent_id=tid, name=body.name.strip(), grade=body.grade, avatar=body.avatar,
        pin_hash=hash_password(body.pin) if body.pin else None,
        reward_minutes=body.reward_minutes or None, reward_label=(body.reward_label or "").strip() or None,
    )
    _apply_profile(c, body)
    db.add(c)
    await db.commit()
    return _child_out(c)


@router.patch("/children/{child_id}", response_model=ChildOut)
async def update_child(child_id: uuid.UUID, body: ChildPatch, db: DB, p: AnyPrincipal, _: CurrentGuardian):
    c = await _child_for(db, child_id, p)
    for f in ("name", "grade", "avatar"):
        v = getattr(body, f)
        if v is not None:
            setattr(c, f, v.strip() if isinstance(v, str) else v)
    if body.reward_minutes is not None:
        c.reward_minutes = body.reward_minutes or None
    if body.reward_label is not None:
        c.reward_label = body.reward_label.strip() or None
    if body.answer_after_tries is not None:
        c.answer_after_tries = body.answer_after_tries or None
    if body.clear_pin:
        c.pin_hash = None
    elif body.pin:
        c.pin_hash = hash_password(body.pin)
    _apply_profile(c, body)
    await db.commit()
    return _child_out(c)


@router.get("/children", response_model=list[ChildOut])
async def list_children(db: DB, p: AnyPrincipal):
    """Guardian view and kid picker share this: no secrets, just names and avatars."""
    fid = family_id(p)
    rows = (await db.execute(select(Child).where(Child.parent_id == fid).order_by(Child.created_at))).scalars().all()
    return [_child_out(c) for c in rows]


# ─── Guardian: homework ───────────────────────────────────────────────────────

async def _create_homework(db, tid: uuid.UUID, body: HomeworkIn) -> Session:
    s = Session(
        teacher_id=tid, child_id=body.child_id, subject=body.subject, grade=body.grade, title=body.title,
        due_on=body.due_on, status="active",
    )
    db.add(s)
    await db.flush()
    for pos, q in enumerate(body.questions):
        steps = [{"step": t, "description": None} for t in q.solution_steps]
        db.add(PracticeQuestion(
            session_id=s.id, position=pos, subject=body.subject, topic=q.topic, difficulty=q.difficulty, text=q.text,
            answer_domain=q.answer_domain, source="guardian", status="approved",
            expected_solution_graph=[{"label": "standard method", "steps": steps}] if steps else [],
            final_answer={"text": q.final_answer} if q.final_answer else None,
            known_misconceptions=[
                {"code": f"guardian-{i + 1}", "description": m} for i, m in enumerate(q.common_mistakes)
            ],
        ))
    await db.commit()
    return s


@router.post("/homework", status_code=201)
async def add_homework(body: HomeworkIn, db: DB, p: AnyPrincipal, tid: CurrentGuardian):
    """
    Create one homework with its questions, ready for the child to start. Questions
    are approved at once: the guardian (or the assistant acting for them) is the reviewer.
    """
    if body.child_id:
        await _child_for(db, body.child_id, p)
    s = await _create_homework(db, tid, body)
    return {"homework_id": str(s.id), "questions": len(body.questions)}


@router.post("/concepts", status_code=201)
async def add_concept(body: ConceptIn, db: DB, p: AnyPrincipal, tid: CurrentGuardian, settings: Settings = Depends(get_settings)):
    """
    A concept to learn: the AI writes a short lesson at the child's grade and practice questions
    with worked solutions. The child reads the lesson, then answers on paper like homework.
    """
    child = await _child_for(db, body.child_id, p) if body.child_id else None
    grade = body.grade or (child.grade if child else None)
    if demo.enabled(settings):  # DEMO
        lesson, drafted = demo.sample_lesson(body.subject, body.topic), demo.sample_questions(body.subject, body.topic, body.count)  # DEMO
    else:
        from app import llm_client

        lesson, drafted = await practice_service.generate_concept(
            body.subject, body.topic, parse_grade(grade), body.count, llm_client.effective_chat_api_key(settings),
        )
    if not drafted:
        raise ACIError("GENERATION_FAILED", "Couldn't write that lesson right now. Try again in a moment.", 502)
    s = Session(
        teacher_id=tid, child_id=body.child_id, subject=body.subject, grade=grade, title=body.topic,
        due_on=body.due_on, status="active", kind="concept", lesson=lesson,
    )
    db.add(s)
    await db.flush()
    for pos, d in enumerate(drafted):
        db.add(PracticeQuestion(
            session_id=s.id, position=pos, subject=d["subject"], topic=d["topic"], difficulty=d["difficulty"],
            text=d["text"], answer_domain=d["answer_domain"], expected_solution_graph=d["expected_solution_graph"],
            final_answer=d["final_answer"], known_misconceptions=d["known_misconceptions"],
            source="ai_generated", status="approved",
        ))
    await db.commit()
    return {"homework_id": str(s.id), "title": s.title, "subject": s.subject, "kind": s.kind,
            "lesson": lesson, "questions": len(drafted)}


async def _scan_photo(data: bytes, settings: Settings, subject: str | None = None):
    """A photographed worksheet -> its text, by the same offline-first reader the buddy uses (AI only for hard lines)."""
    from app import llm_client
    from app.ocr import scan_pipeline as scan

    try:
        return await scan.scan_page(
            data, api_key=llm_client.effective_chat_api_key(settings),
            model=settings.practice_vision_model, subject=subject,
        )
    except scan.ScanError as exc:
        raise ACIError(exc.code, str(exc), 400) from exc
    except Exception as exc:
        raise ACIError("PHOTO_FAILED", "I couldn't read that photo. Try again with more light, or paste the text.", 502) from exc


@router.post("/homework/jee-pilot", status_code=201)
async def add_jee_pilot(body: JeePilotIn, db: DB, p: AnyPrincipal, tid: CurrentGuardian):
    """Add the JEE pilot set (ten questions each of Maths, Physics and Chemistry) as homework, to try a student on exam-level questions."""
    if body.child_id:
        await _child_for(db, body.child_id, p)
    out = []
    for subject in dict.fromkeys(body.subjects):
        hw = HomeworkIn(child_id=body.child_id, title=jee_pilot.TITLES[subject], subject=subject.capitalize(), grade="JEE",
                        questions=[QuestionIn(**q) for q in jee_pilot.PILOT[subject]])
        s = await _create_homework(db, tid, hw)
        out.append({"homework_id": str(s.id), "title": s.title, "questions": len(hw.questions)})
    return {"added": out}


@router.post("/homework/read")
async def read_homework_photo(
    p: AnyPrincipal, _: CurrentGuardian, settings: Settings = Depends(get_settings),
    subject: str | None = Form(None, max_length=100),
    file: UploadFile = File(...),
):
    """
    Read a photo of a worksheet and hand back the text WITHOUT adding anything, so the parent can check and fix it
    first. Each line says how sure the reader was and whether the device or the AI read it.
    """
    data = await read_limited(file, 20 * 1024 * 1024, "FILE_TOO_LARGE", status=400)
    if not (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"):
        raise ACIError("UNSUPPORTED_FILE", "Choose a photo (JPG or PNG).", 400)
    if demo.enabled(settings):
        lines = [ln for ln in demo.PHOTO_TEXT.splitlines() if ln.strip()]
        return {"text": "\n".join(lines), "scan": {"engine": "demo", "rotation": 0, "ai_calls": 0, "page_fallback": False, "lines": [
            {"text": ln, "conf": 1.0, "source": "offline", "reasons": [], "offline_text": None, "unclear": False} for ln in lines]}}
    result = await _scan_photo(data, settings, subject)
    return {"text": result.text, "scan": result.as_dict()}


@router.post("/homework/import", status_code=201)
async def import_homework(
    db: DB, p: AnyPrincipal, tid: CurrentGuardian, settings: Settings = Depends(get_settings),
    title: str | None = Form(None, max_length=200),
    subject: str | None = Form(None, max_length=100),
    child_id: uuid.UUID | None = Form(None),
    due_on: date | None = Form(None),
    text: str | None = Form(None, max_length=60000),
    file: UploadFile | None = File(None),
):
    """
    Add homework from pasted text (e.g. a forwarded WhatsApp message) or a PDF, with no AI:
    the text is split into questions by their numbering. Questions get no worked solution,
    so the tutor can't check the child's answer against a key until one is added.
    """
    if child_id:
        await _child_for(db, child_id, p)
    raw = text or ""
    if file is not None:
        data = await read_limited(file, 20 * 1024 * 1024, "FILE_TOO_LARGE", status=400)
        if data[:5] == b"%PDF-":
            try:
                raw += "\n" + await asyncio.to_thread(pdf_text, data)
            except Exception as exc:  # corrupt / encrypted PDF
                raise ACIError("PDF_UNREADABLE", "Couldn't read that PDF. Try pasting the text instead.", 400) from exc
        elif data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n":
            if demo.enabled(settings):
                raw += "\n" + demo.PHOTO_TEXT
            else:
                raw += "\n" + (await _scan_photo(data, settings, subject)).text
        else:
            raw += "\n" + data.decode("utf-8", errors="ignore")
    note = parse_note(raw)
    if note.tasks:  # a school note ("MATHS : exercise 12 B ..."): one homework per subject, questions taken from the textbook
        from app.homework_from_note import build as build_from_note

        kids = [await _child_for(db, child_id, p)] if child_id else (
            await db.execute(select(Child).where(Child.parent_id == tid).order_by(Child.created_at))).scalars().all()
        built = await build_from_note(db, tid, list(kids), note.tasks, due_on or guess_meta(raw)[2], sys.modules[__name__])
        return {"homework_id": str(built.homework_ids[0]), "homework_ids": [str(i) for i in built.homework_ids],
                "title": "; ".join(task_title(t) for t in note.tasks), "subject": note.tasks[0].subject,
                "due_on": (due_on or guess_meta(raw)[2]).isoformat() if (due_on or guess_meta(raw)[2]) else None,
                "questions": len(built.homework_ids), "found": built.lines}
    if (why := non_homework_reason(raw)):
        raise ACIError("NOT_HOMEWORK", why, 400)
    questions = split_questions(raw)
    if not questions:
        raise ACIError("NO_QUESTIONS", "I couldn't find any questions in that. Try pasting the text.", 400)
    g_title, g_subject, g_due = guess_meta(raw)
    body = HomeworkIn(
        child_id=child_id, title=(title or "").strip() or g_title, subject=(subject or "").strip() or g_subject,
        due_on=due_on or g_due, questions=[QuestionIn(text=q) for q in questions],
    )
    s = await _create_homework(db, tid, body)
    return {"homework_id": str(s.id), "title": body.title, "subject": body.subject,
            "due_on": body.due_on.isoformat() if body.due_on else None,
            "questions": len(questions), "found": questions}


@router.get("/homework")
async def list_homework(db: DB, p: AnyPrincipal, _: CurrentGuardian, child_id: uuid.UUID | None = Query(None)):
    """Guardian view: every homework, with each child's progress."""
    fid = family_id(p)
    q = select(Session).where(Session.teacher_id == fid, Session.deleted_at.is_(None))
    if child_id:
        await _child_for(db, child_id, p)
        q = q.where((Session.child_id == child_id) | (Session.child_id.is_(None)))
    sessions = list((await db.execute(q.order_by(Session.created_at.desc()).limit(100))).scalars().all())
    children = {c.id: c for c in (await db.execute(select(Child).where(Child.parent_id == fid))).scalars().all()}
    totals = {s.id: len(await _questions(db, s.id)) for s in sessions}
    stations = await _stations(db, [s.id for s in sessions])
    solved = await _solved(db, [st.id for st in stations])
    by_session: dict[uuid.UUID, dict[uuid.UUID, int]] = defaultdict(dict)
    for st in stations:
        by_session[st.session_id][st.child_id] = len(solved.get(st.id, ()))
    out = []
    for s in sessions:
        who = [s.child_id] if s.child_id else list(children)
        if child_id:
            who = [child_id]
        out.append({
            "homework_id": str(s.id), "title": s.title, "subject": s.subject, "kind": s.kind,
            "due_on": s.due_on.isoformat() if s.due_on else None, "total": totals[s.id],
            "children": [
                {"child_id": str(c), "name": children[c].name, "solved": by_session[s.id].get(c, 0),
                 "status": _status(totals[s.id], by_session[s.id].get(c, 0))}
                for c in who if c in children
            ],
        })
    return {"homework": out}


@router.get("/children/{child_id}/progress")
async def child_progress(child_id: uuid.UUID, db: DB, p: AnyPrincipal, _: CurrentGuardian):
    """Guardian view: per homework and question, what the child solved and where they got stuck."""
    child = await _child_for(db, child_id, p)
    sessions = list((await db.execute(
        select(Session).where(
            Session.teacher_id == family_id(p), Session.deleted_at.is_(None),
            (Session.child_id == child.id) | (Session.child_id.is_(None)),
        ).order_by(Session.created_at.desc()).limit(50)
    )).scalars().all())
    stations = [s for s in await _stations(db, [s.id for s in sessions]) if s.child_id == child.id]
    st_by_session = {s.session_id: s for s in stations}
    solved = await _solved(db, [s.id for s in stations])
    attempts = list((await db.execute(
        select(PracticeAttempt).where(PracticeAttempt.station_id.in_([s.id for s in stations] or [uuid.uuid4()]))
        .order_by(PracticeAttempt.created_at)
    )).scalars().all())
    codes = {a.misconception_code for a in attempts if a.misconception_code}
    titles = {}
    if codes:
        titles = {m.code: m.title for m in (await db.execute(
            select(Misconception).where(Misconception.code.in_(codes)))).scalars().all()}
    homework = []
    for s in sessions:
        st = st_by_session.get(s.id)
        qs = await _questions(db, s.id)
        rows = []
        for q in qs:
            mine = [a for a in attempts if st and a.station_id == st.id and a.question_id == q.id]
            struggled = sorted({titles.get(a.misconception_code, a.misconception_code)
                                for a in mine if a.misconception_code})
            rows.append({
                "question_id": str(q.id), "text": q.text,
                "solved": bool(st and q.id in solved.get(st.id, ())),
                "attempts": len(mine), "last_state": mine[-1].student_state if mine else None,
                "struggled_with": struggled,
            })
        done = sum(1 for r in rows if r["solved"])
        homework.append({"homework_id": str(s.id), "title": s.title, "subject": s.subject, "kind": s.kind,
                         "due_on": s.due_on.isoformat() if s.due_on else None,
                         "total": len(rows), "solved": done, "status": _status(len(rows), done), "questions": rows})
    return {"child": _child_out(child).model_dump(mode="json"), "homework": homework}


# ─── Guardian: how independently is the child thinking? ───────────────────────

_MISTAKE_STATES = ("misconception", "stuck", "guardian_required")
PATHS = ("alone", "self_fixed", "after_hint", "answer_shown")


def _utc(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


async def _child_attempts(db, child_id: uuid.UUID) -> list[PracticeAttempt]:
    stations = (await db.execute(select(PracticeStation.id).where(PracticeStation.child_id == child_id))).scalars().all()
    if not stations:
        return []
    return list((await db.execute(
        select(PracticeAttempt).where(PracticeAttempt.station_id.in_(stations), PracticeAttempt.student_state.is_not(None))
        .order_by(PracticeAttempt.created_at)
    )).scalars().all())


MIN_EVIDENCE = 8          # questions in a week before we say anything firm about independence
TREND_WEEKS = 4


def _help_rounds(prior: list[PracticeAttempt]) -> int:
    """How many times help was given on the way to finishing (a guided round or a graded hint). A page seen again with no new work is not help."""
    from app.tutor import CARRIED
    return sum(1 for x in prior if 1 <= (x.hint_level or 0) <= 4 and x.validation_reason_code != CARRIED)


def _finished(attempts: list[PracticeAttempt]) -> list[tuple[datetime, str, int, tuple]]:
    """One (when, path, help rounds, (station, question)) per question the child finished. How they got there:
    alone (no mistakes) / self_fixed (mistakes, no hint) / after_hint / answer_shown. A question the tutor handed the answer over for
    ("revision") counts as answer_shown straight away, whether or not the answer has been opened yet."""
    groups: dict[tuple, list[PracticeAttempt]] = defaultdict(list)
    for a in attempts:
        groups[(a.station_id, a.question_id)].append(a)
    out = []
    for key, g in groups.items():
        prior: list[PracticeAttempt] = []
        for a in g:
            if a.student_state in ("revealed", "revision"):
                out.append((_utc(a.created_at), "answer_shown", _help_rounds(prior), key))
                break
            if a.student_state == "solved":
                hinted = any((x.hint_level or 0) >= 1 for x in prior)
                mistakes = any(x.student_state in _MISTAKE_STATES for x in prior)
                out.append((_utc(a.created_at), "after_hint" if hinted else "self_fixed" if mistakes else "alone", _help_rounds(prior), key))
                break
            prior.append(a)
    return out


def _tally(finished: list[tuple], lo: datetime, hi: datetime) -> dict:
    counts = {k: 0 for k in PATHS}
    for when, path, *_ in finished:
        if lo <= when < hi:
            counts[path] += 1
    total = sum(counts.values())
    return {**counts, "total": total,
            "independent_pct": round(100 * (counts["alone"] + counts["self_fixed"]) / total) if total else None}


def _helps(finished: list[tuple], lo: datetime, hi: datetime) -> int:
    return sum(h for when, _, h, _k in finished if lo <= when < hi)


def _summary(name: str, t: dict, last: dict, helps: int) -> str:
    """Plain sentences with the numbers behind them: never a score, a rank or a label."""
    if t["total"] == 0:
        return f"{name} has not finished a question this week."
    own = t["alone"] + t["self_fixed"]
    s = f"This week {name} got {own} of {t['total']} questions on their own"
    s += f" (last week {last['alone'] + last['self_fixed']} of {last['total']})." if last["total"] else "."
    bits = []
    if t["after_hint"]:
        bits.append(f"a hint was needed on {t['after_hint']}")
    if t["answer_shown"]:
        bits.append(f"the answer was shown on {t['answer_shown']}, which {'is' if t['answer_shown'] == 1 else 'are'} marked for revision")
    if bits:
        s += " " + bits[0][0].upper() + bits[0][1:] + ("".join(", and " + b if i == len(bits) - 2 else ", " + b for i, b in enumerate(bits[1:])) if len(bits) > 1 else "") + "."
    if helps:
        s += f" Drishti gave {helps} help round{'s' if helps != 1 else ''} in all."
    if t["total"] < MIN_EVIDENCE:
        s += f" It is early days: this rests on only {t['total']} question{'s' if t['total'] != 1 else ''}, so treat it as a first look."
    else:
        s += f" This rests on {t['total']} questions and will keep changing as {name} does more."
    s += " This counts help from Drishti only; it cannot see help from a person."
    return s


async def _cards(db, codes: list[str]) -> list[dict]:
    lib = {m.code: m for m in (await db.execute(select(Misconception).where(Misconception.code.in_(codes or [""])))).scalars().all()}
    out = []
    for code in codes:
        ask, home = card_for(code)
        m = lib.get(code)
        out.append({"code": code, "title": m.title if m else code, "what": m.description if m else "", "ask": ask, "try_at_home": home})
    return out


@router.get("/children/{child_id}/learning-record")
async def learning_record_of(child_id: uuid.UUID, db: DB, p: AnyPrincipal, _: CurrentGuardian):
    """What this child has covered so far, how secure each topic is, and what is due for a second look. Built from a history that is kept for years."""
    from app.services import learning_record

    child = await _child_for(db, child_id, p)
    out = await learning_record.record(db, child.id)
    await db.commit()
    return {"child": child.name, **out}


@router.get("/children/{child_id}/independence")
async def independence(child_id: uuid.UUID, db: DB, p: AnyPrincipal, _: CurrentGuardian):
    """
    The proof guardians buy: of the questions finished this week, how many did the child get alone, fix themselves
    after a mistake, get after a hint, or only see the answer for. Plus the mistakes that keep coming back,
    each with something to ask and something to try at home.
    """
    child = await _child_for(db, child_id, p)
    attempts = await _child_attempts(db, child.id)
    now = datetime.now(timezone.utc)
    week = timedelta(days=7)
    done = _finished(attempts)
    this_week = _tally(done, now - week, now + timedelta(minutes=1))
    last_week = _tally(done, now - 2 * week, now - week)
    helps = _helps(done, now - week, now + timedelta(minutes=1))
    name = child.name.split()[0] if child.name else "Your child"
    trend = []
    for i in range(TREND_WEEKS - 1, -1, -1):
        lo, hi = now - (i + 1) * week, (now + timedelta(minutes=1)) if i == 0 else now - i * week
        t = _tally(done, lo, hi)
        trend.append({"week_start": lo.date().isoformat(), "total": t["total"], "independent_pct": t["independent_pct"],
                      "help_per_question": round(_helps(done, lo, hi) / t["total"], 1) if t["total"] else None})
    shown = sorted((d for d in done if d[1] == "answer_shown"), key=lambda d: d[0], reverse=True)[:5]
    texts = {q.id: q for q in (await db.execute(select(PracticeQuestion).where(PracticeQuestion.id.in_([d[3][1] for d in shown] or [uuid.uuid4()])))).scalars()}
    revision = [{"when": d[0].isoformat(), "subject": getattr(texts.get(d[3][1]), "subject", None),
                 "question": (texts[d[3][1]].text[:120] if d[3][1] in texts else "")} for d in shown]
    # mistakes that keep coming back: distinct questions where the same named misconception showed up, last 14 days
    seen: dict[str, set] = defaultdict(set)
    for a in attempts:
        if a.misconception_code and _utc(a.created_at) >= now - 2 * week:
            seen[a.misconception_code].add((a.station_id, a.question_id))
    top = sorted(seen, key=lambda c: -len(seen[c]))[:3]
    cards = await _cards(db, top)
    for c in cards:
        c["times"] = len(seen[c["code"]])
    return {"child": _child_out(child).model_dump(mode="json"), "this_week": this_week, "last_week": last_week, "coach": cards,
            "help_rounds": helps, "enough_evidence": this_week["total"] >= MIN_EVIDENCE, "min_evidence": MIN_EVIDENCE,
            "summary": _summary(name, this_week, last_week, helps), "trend": trend, "revision": revision}


async def _open_mistake_card(db, child_id: uuid.UUID) -> dict | None:
    """Coaching card for the newest named mistake on a question the child hasn't finished yet."""
    attempts = await _child_attempts(db, child_id)
    finished = {(a.station_id, a.question_id) for a in attempts if a.student_state in ("solved", "revealed")}
    for a in reversed(attempts):
        if a.misconception_code and (a.station_id, a.question_id) not in finished:
            return (await _cards(db, [a.misconception_code]))[0]
    return None


def _reward(child: Child, homework: list[dict], today: date) -> dict | None:
    """What finishing today's homework earns. "Today's" = anything due by tomorrow, overdue included.
    ends_at is set once the child has taken today's reward (one claim per day, kept on the server)."""
    if not child.reward_minutes:
        return None
    soon = [h for h in homework if h["due_on"] and date.fromisoformat(h["due_on"]) <= today + timedelta(days=1)]
    left = sum(1 for h in soon if h["status"] != "done")
    claimed = bool(child.reward_claimed_at and child.reward_ends_at and _utc(child.reward_claimed_at).astimezone().date() == today)
    return {"minutes": child.reward_minutes, "label": child.reward_label or "free time",
            "left": left, "earned": bool(soon) and left == 0,
            "ends_at": _utc(child.reward_ends_at).isoformat() if claimed else None}


def _evening(name: str, hws: list[dict], today: date) -> tuple[str, str]:
    """(level, message) for one child: the note a guardian gets at night. level: ok | nudge | help."""
    if not hws:
        return "ok", f"{name} has no homework yet."
    todo = [h for h in hws if h["status"] != "done"]
    if not todo:
        return "ok", f"{name} finished everything ({len(hws)} homework). Nothing needed from you."
    level, parts = "ok", []
    for h in todo:
        days = (date.fromisoformat(h["due_on"]) - today).days if h["due_on"] else None
        when = "" if days is None else " (overdue)" if days < 0 else " (due today)" if days == 0 else " (due tomorrow)" if days == 1 else f" (due {date.fromisoformat(h['due_on']):%a %-d %b})"
        stuck = sorted({m for q in h["questions"] for m in q["struggled_with"]})
        if h["status"] == "new" and not any(q["attempts"] for q in h["questions"]):
            parts.append(f"Hasn't started {h['title']}{when}")
            if days is not None and days <= 1:
                level = "nudge" if level == "ok" else level
        else:
            parts.append(f"Did {h['solved']} of {h['total']} of {h['title']}{when}" + (f", stuck on: {'; '.join(stuck)}" if stuck else ""))
            if stuck:
                level = "help"
    head = {"help": f"{name} could use you for a few minutes.", "nudge": f"{name} is worth a nudge tonight.", "ok": f"{name} is on track."}[level]
    return level, "\n".join([head] + [f"• {x}." for x in parts])


@router.get("/family/tonight")
async def tonight(db: DB, p: AnyPrincipal, _: CurrentGuardian):
    """Guardian's evening view: one line per child saying whether they need anything from the guardian."""
    kids = (await db.execute(select(Child).where(Child.parent_id == family_id(p)).order_by(Child.created_at))).scalars().all()
    out = []
    for c in kids:
        hws = (await child_progress(c.id, db, p, None))["homework"]
        level, message = _evening(c.name, hws, date.today())
        out.append({"child": _child_out(c).model_dump(mode="json"), "level": level, "message": message,
                    "coach": await _open_mistake_card(db, c.id) if level == "help" else None})
    return {"children": out}


# ─── Kid: pick a name, start ────────────────────────────────────────────────

@router.get("/kid/children/{child_id}/homework")
async def kid_homework(child_id: uuid.UUID, db: DB, p: AnyPrincipal):
    child = await _child_for(db, child_id, p)
    sessions = list((await db.execute(
        select(Session).where(
            Session.teacher_id == child.parent_id, Session.deleted_at.is_(None), Session.status == "active",
            (Session.child_id == child.id) | (Session.child_id.is_(None)),
        ).order_by(Session.due_on.is_(None), Session.due_on, Session.created_at.desc()).limit(50)
    )).scalars().all())
    stations = [s for s in await _stations(db, [s.id for s in sessions]) if s.child_id == child.id]
    solved = await _solved(db, [s.id for s in stations])
    st_by_session = {s.session_id: s for s in stations}
    out = []
    for s in sessions:
        total = len(await _questions(db, s.id))
        if not total:
            continue
        st = st_by_session.get(s.id)
        n = len(solved.get(st.id, ())) if st else 0
        out.append({"homework_id": str(s.id), "title": s.title, "subject": s.subject, "kind": s.kind,
                    "due_on": s.due_on.isoformat() if s.due_on else None,
                    "total": total, "solved": n, "status": _status(total, n)})
    return {"homework": out, "reward": _reward(child, out, date.today())}


@router.post("/kid/children/{child_id}/reward/claim")
async def kid_claim_reward(child_id: uuid.UUID, db: DB, p: AnyPrincipal):
    """Take today's reward. Only when the homework due soon is all done, and only once a day."""
    child = await _child_for(db, child_id, p)
    r = (await kid_homework(child_id, db, p))["reward"]
    if r is None:
        raise ACIError("NO_REWARD", "No reward is set up for this child", 404)
    if r["ends_at"]:
        return r  # already taken today: same answer, the clock does not restart
    if not r["earned"]:
        raise ACIError("REWARD_LOCKED", "Finish the homework first", 403)
    now = datetime.now(timezone.utc)
    child.reward_claimed_at, child.reward_ends_at = now, now + timedelta(minutes=child.reward_minutes)
    await db.commit()
    return {**r, "ends_at": child.reward_ends_at.isoformat()}


@router.post("/kid/children/{child_id}/homework/{homework_id}/start", response_model=StartOut)
async def kid_start(child_id: uuid.UUID, homework_id: uuid.UUID, body: StartIn, db: DB, p: AnyPrincipal):
    child = await _child_for(db, child_id, p)
    s = await _homework_for(db, homework_id, p)
    if s.child_id not in (None, child.id):
        raise ACIError("HOMEWORK_NOT_FOUND", "Homework not found", 404)
    _check_pin(child, body.pin)

    qs = await _questions(db, s.id)
    if not qs:
        raise ACIError("HOMEWORK_EMPTY", "This homework has no questions yet", 409)
    st = (await db.execute(
        select(PracticeStation).where(PracticeStation.session_id == s.id, PracticeStation.child_id == child.id)
    )).scalars().first()
    if st is None:
        st = PracticeStation(session_id=s.id, child_id=child.id, label=child.name, status="idle")
        db.add(st)
        await db.flush()
    solved = (await _solved(db, [st.id])).get(st.id, set())
    todo = [q for q in qs if q.id not in solved]
    if st.active_question_id not in {q.id for q in todo}:
        st.active_question_id = (todo or qs)[0].id
    await db.commit()
    return StartOut(
        access_token=create_station_token(st.id, s.id), station_id=st.id, session_id=s.id, done=not todo,
    )


# ─── Station (a child on one homework) ──────────────────────────────────────

async def _tries(db, station_id: uuid.UUID, question_id: uuid.UUID) -> int:
    """Honest tries: graded notebook photos on this question (blurry retakes and answer views don't count)."""
    return (await db.execute(
        select(func.count()).select_from(PracticeAttempt).where(
            PracticeAttempt.station_id == station_id, PracticeAttempt.question_id == question_id,
            PracticeAttempt.status == "complete", PracticeAttempt.capture_quality_status == "ok",
            PracticeAttempt.student_state != "revealed",
        )
    )).scalar_one()


async def _progress_view(db, st: PracticeStation) -> dict:
    qs = await _questions(db, st.session_id)
    solved = (await _solved(db, [st.id])).get(st.id, set())
    hw = await db.get(Session, st.session_id)
    cur = next((q for q in qs if q.id == st.active_question_id), None)
    child = await db.get(Child, st.child_id) if st.child_id else None
    after = child.answer_after_tries if child else None
    tries = await _tries(db, st.id, cur.id) if cur else 0
    can_reveal = bool(
        cur and after and tries >= after and cur.id not in solved
        and (cur.final_answer or {}).get("text")
    )
    settings = get_settings()
    local_grades = settings.local_homework_scan and settings.local_homework_grading
    return {
        "local_homework_scan": settings.local_homework_scan,
        "local_homework_grading": local_grades,
        "can_grade_locally": bool(local_grades and cur and local_grading.can_grade(cur)),
        "question_done": bool(cur and cur.id in solved),
        "reveal_after": after, "tries": tries, "can_reveal": can_reveal,
        "homework_title": hw.title if hw else None,
        "kind": hw.kind if hw else "homework",
        "lesson": hw.lesson if hw else None,
        "total": len(qs),
        "solved": sum(1 for q in qs if q.id in solved),
        "position": (qs.index(cur) + 1) if cur else 0,
        "question_id": str(cur.id) if cur else None,
        "question_text": cur.text if cur else None,
        "done": bool(qs) and all(q.id in solved for q in qs),
    }


@router.get("/practice-stations/{station_id}/progress")
async def station_progress(station_id: uuid.UUID, db: DB, p: StationAny):
    st = await db.get(PracticeStation, station_id)
    return await _progress_view(db, st)


@router.post("/practice-stations/{station_id}/next")
async def station_next(station_id: uuid.UUID, db: DB, p: StationAny):
    """Move on: to the next unsolved question (after a solve, or to skip a hard one)."""
    st = await db.get(PracticeStation, station_id)
    qs = await _questions(db, st.session_id)
    solved = (await _solved(db, [st.id])).get(st.id, set())
    todo = [q for q in qs if q.id not in solved]
    if todo:
        ids = [q.id for q in qs]
        start = ids.index(st.active_question_id) if st.active_question_id in ids else -1
        ordered = qs[start + 1:] + qs[:start + 1]  # cyclic, current question last
        st.active_question_id = next(q for q in ordered if q.id not in solved).id
        await db.commit()
    return await _progress_view(db, st)


class ExplainIn(BaseModel):
    previous: list[str] = Field(default_factory=list, max_length=6)


@router.post("/practice-stations/{station_id}/explain")
async def station_explain(station_id: uuid.UUID, body: ExplainIn, db: DB, p: StationAny, settings: Settings = Depends(get_settings)):
    """
    "I don't understand": the answer explained again, simpler each time (up to 4 times). Only for a question whose answer has
    already been shown, so the guardian's rule about when answers appear still holds.
    """
    if settings.local_homework_scan:
        raise ACIError("SCAN_ONLY", "AI explanations are turned off in local mode.", 409)
    from app import answer_keys

    st = await db.get(PracticeStation, station_id)
    q = await db.get(PracticeQuestion, st.active_question_id) if st and st.active_question_id else None
    if q is None:
        raise ACIError("NO_QUESTION", "There is no question open", 404)
    shown = (await db.execute(select(func.count()).select_from(PracticeAttempt).where(
        PracticeAttempt.station_id == st.id, PracticeAttempt.question_id == q.id, PracticeAttempt.student_state == "revealed"))).scalar_one()
    if not shown:
        raise ACIError("ANSWER_LOCKED", "Look at the answer first, then I can explain it.", 403)
    previous = [t.strip()[:700] for t in body.previous if t.strip()]
    if len(previous) >= answer_keys.MAX_EXPLANATIONS:
        raise ACIError("ENOUGH", "Still tricky? Ask your parent or teacher to sit with you on this one.", 409)
    child = await db.get(Child, st.child_id) if st.child_id else None
    from app import llm_client

    text = await answer_keys.explain(q, child.grade if child else None, previous, llm_client.effective_chat_api_key(settings))
    if not text:
        raise ACIError("EXPLAIN_FAILED", "I couldn't explain it just now. Try once more.", 502)
    return {"text": text, "level": len(previous) + 1}


class AnswerKeysIn(BaseModel):
    answers: dict[str, str] = Field(min_length=1, max_length=200)   # {"1": "75", "2": "B"}: question number to its official answer


@router.put("/family/homework/{session_id}/answer-keys")
async def set_answer_keys(session_id: uuid.UUID, body: AnswerKeysIn, db: DB, tid: CurrentGuardian):
    """
    A parent or teacher enters the OFFICIAL answers (an NTA key, a book's answer page) for a homework, by question number. Those keys are
    marked verified, so grading uses them as fact and the "please check this" warning goes away. Anything not listed is left as it was.
    """
    from app import exam_answer

    sess = await db.get(Session, session_id)
    if sess is None or sess.teacher_id != tid:
        raise ACIError("NOT_FOUND", "That homework wasn't found", 404)
    qs = (await db.execute(select(PracticeQuestion).where(PracticeQuestion.session_id == session_id)
                           .order_by(PracticeQuestion.position, PracticeQuestion.created_at))).scalars().all()
    done, skipped = [], []
    for num, ans in body.answers.items():
        text = ans.strip()[:300]
        if not num.isdigit() or not 1 <= int(num) <= len(qs) or not text:
            skipped.append(num)
            continue
        q = qs[int(num) - 1]
        q.final_answer = {"text": text, "verified": True, "source": "official"}
        if exam_answer.option_index(text) is None and exam_answer.parse_value(text) is not None and (q.answer_domain or "other") == "other":
            q.answer_domain = "numeric"
        done.append(int(num))
    await db.commit()
    return {"updated": sorted(done), "skipped": skipped, "questions": len(qs)}


class HelpIn(BaseModel):
    said: str | None = Field(default=None, max_length=600)   # the child's spoken reply, when they answered aloud


@router.post("/practice-stations/{station_id}/help")
async def station_help(station_id: uuid.UUID, db: DB, p: StationAny, body: HelpIn | None = None, settings: Settings = Depends(get_settings)):
    """
    "Help me" (a tap or a spoken word): guided help for the open question, built on whatever the child last wrote, one round nearer the
    answer each time. The fifth time that help is needed the answer is handed over and the question is marked for revision.
    """
    if settings.local_homework_scan:
        raise ACIError("SCAN_ONLY", "Guided help is turned off in local mode.", 409)
    from app import tutor
    from app.schemas.practice import PracticeAttemptResponse

    st = await db.get(PracticeStation, station_id)
    q = await db.get(PracticeQuestion, st.active_question_id) if st and st.active_question_id else None
    if q is None:
        raise ACIError("NO_QUESTION", "There is no question open", 404)
    prior = list((await db.execute(select(PracticeAttempt).where(
        PracticeAttempt.station_id == st.id, PracticeAttempt.question_id == q.id).order_by(PracticeAttempt.attempt_no.desc()))).scalars())
    if any(a.student_state in ("solved", "revealed") for a in prior):
        raise ACIError("ALREADY_DONE", "This one is already finished.", 409)
    sess = await db.get(Session, q.session_id)
    child = await db.get(Child, st.child_id) if st.child_id else None
    last = next((a for a in prior if a.recognized_steps), None)
    a = PracticeAttempt(question_id=q.id, session_id=st.session_id, station_id=st.id, attempt_no=(prior[0].attempt_no if prior else 0) + 1,
                        status="complete", input_type="text", validation_status="incomplete", validation_reason_code="asked_for_help",
                        student_state="stuck", recognized_steps=last.recognized_steps if last else None)
    said = (body.said or "").strip() if body else ""
    round_no = tutor.count_help(prior) + 1
    if round_no > tutor.MAX_GUIDED and not said:
        tutor.hand_over(a)
    else:
        written = said or " ".join(x.get("text", "") for x in (a.recognized_steps or []))
        if said:
            a.validation_reason_code = "spoken_reply"
            a.recognized_steps = [{"text": said, "bbox": None, "confidence": 1.0}]
        from app import llm_client

        await tutor.respond(db, a, q, written, round_no, sess.teacher_id if sess else None, (child.grade if child else None) or (sess.grade if sess else None),
                            list(dict.fromkeys(x.hint_text for x in prior if x.hint_text and x.validation_reason_code != tutor.CARRIED))[:3],
                            llm_client.effective_chat_api_key(settings), still_stuck=not said, spoken=bool(said))
        if a.student_state == "stuck" and said and round_no > tutor.MAX_GUIDED:
            tutor.hand_over(a)       # the fifth try, and still not there
    db.add(a)
    await db.commit()
    await db.refresh(a)
    return PracticeAttemptResponse.from_orm(a, q.text)


@router.post("/practice-stations/{station_id}/reveal")
async def station_reveal(station_id: uuid.UUID, db: DB, p: StationAny, settings: Settings = Depends(get_settings)):
    """
    Show the worked answer, only when the guardian allowed it for this child and the child has made enough honest
    tries. It is recorded (and counts as finishing the question) so the guardian's report says the answer was shown.
    """
    st = await db.get(PracticeStation, station_id)
    child = await db.get(Child, st.child_id) if st.child_id else None
    after = child.answer_after_tries if child else None
    q = await db.get(PracticeQuestion, st.active_question_id) if st.active_question_id else None
    if q is None:
        raise ACIError("NO_QUESTION", "There is no question open", 404)
    # After four guided rounds the tutor hands the answer over (student_state "revision"), whatever the guardian's setting: that is
    # the point of guiding first. The question is then marked for revision, which the guardian sees.
    handed_over = (await db.execute(select(func.count()).select_from(PracticeAttempt).where(
        PracticeAttempt.station_id == st.id, PracticeAttempt.question_id == q.id,
        PracticeAttempt.student_state == "revision"))).scalar_one()
    if not after and not handed_over:
        raise ACIError("ANSWER_LOCKED", "The answers stay hidden for this one. Try a hint, or skip for now.", 403)
    already = (await db.execute(select(func.count()).select_from(PracticeAttempt).where(
        PracticeAttempt.station_id == st.id, PracticeAttempt.question_id == q.id,
        PracticeAttempt.student_state == "revealed"))).scalar_one()
    if not already and not handed_over:
        tries = await _tries(db, st.id, q.id)
        if tries < after:
            raise ACIError("ANSWER_LOCKED", f"Give it {after - tries} more {'tries' if after - tries > 1 else 'try'} first. You can do it!", 403)
        if q.id in (await _solved(db, [st.id])).get(st.id, set()):
            raise ACIError("ALREADY_SOLVED", "You already solved this one!", 409)
    if not (q.final_answer or {}).get("text"):   # no key yet: the AI works out the best answer, from the textbook where there is one
        from app import answer_keys
        sess_row = await db.get(Session, q.session_id)
        from app import llm_client

        await answer_keys.ensure_key(db, q, sess_row.teacher_id, llm_client.effective_chat_api_key(settings), sess_row.grade)
    text = (q.final_answer or {}).get("text")
    if not text:
        raise ACIError("NO_ANSWER_KEY", "I couldn't work out the answer to this one. Ask your parent or teacher.", 404)
    if not already:
        n = (await db.execute(select(func.count()).select_from(PracticeAttempt).where(
            PracticeAttempt.station_id == st.id, PracticeAttempt.question_id == q.id))).scalar_one()
        db.add(PracticeAttempt(question_id=q.id, session_id=st.session_id, station_id=st.id, attempt_no=n + 1,
                               status="complete", input_type="text", student_state="revealed"))
        await db.commit()
    graph = q.expected_solution_graph or []
    steps = [x.get("step") for x in (graph[0].get("steps") if graph else []) if x.get("step")]
    out = {"answer": text, "steps": steps}
    from app import answer_keys as _keys

    if _keys.is_unverified(q):
        out["verified"], out["note"] = False, _keys.UNVERIFIED_NOTE
    return out
