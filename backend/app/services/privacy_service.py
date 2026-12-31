"""
A family's control over its child's data: see all of it, erase it, and have homework photos expire on their own.

Why these three: India's DPDP Act 2023 asks for a parent's verifiable consent before processing a child's data, and gives them the right to
access and to erase it. Consent is recorded on the child (children.consent_at). This file is the access, erasure and retention part.
It is a working implementation of those controls, NOT a legal opinion and NOT a certification. See docs/safety/child-safety-and-privacy.md.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.adventure import ChildSkill, DailyPlan, FriendChat
from app.models.child import Child
from app.models.practice_attempt import PracticeAttempt
from app.models.practice_attempt_summary import PracticeAttemptSummary
from app.models.practice_question import PracticeQuestion
from app.models.practice_station import PracticeStation
from app.models.practice_tutor_message import PracticeTutorMessage
from app.services import storage_service

logger = logging.getLogger(__name__)

CONSENT_VERSION = "2026-11-v1"


async def _station_ids(db: AsyncSession, child_id: uuid.UUID) -> list[uuid.UUID]:
    return list((await db.execute(select(PracticeStation.id).where(PracticeStation.child_id == child_id))).scalars().all())


def _iso(dt):
    return dt.isoformat() if dt else None


async def export_child(db: AsyncSession, child: Child) -> dict:
    """Everything held about one child, as plain JSON a parent can read or keep."""
    stations = await _station_ids(db, child.id)
    skills = (await db.execute(select(ChildSkill).where(ChildSkill.child_id == child.id))).scalars().all()
    plans = (await db.execute(select(DailyPlan).where(DailyPlan.child_id == child.id).order_by(DailyPlan.day))).scalars().all()
    attempts = []
    messages = []
    if stations:
        rows = (await db.execute(
            select(PracticeAttempt, PracticeQuestion.text)
            .join(PracticeQuestion, PracticeQuestion.id == PracticeAttempt.question_id, isouter=True)
            .where(PracticeAttempt.station_id.in_(stations)).order_by(PracticeAttempt.created_at)
        )).all()
        attempts = [{
            "at": _iso(a.created_at), "question": qtext, "what_was_read": a.recognized_steps, "state": a.student_state,
            "feedback": a.hint_text, "has_photo": bool(a.image_path),
        } for a, qtext in rows]
        msgs = (await db.execute(select(PracticeTutorMessage).where(PracticeTutorMessage.station_id.in_(stations)).order_by(PracticeTutorMessage.created_at))).scalars().all()
        messages = [{"at": _iso(m.created_at), "kind": m.role, "text": m.text if m.role != "page" else "(a scanned page: text kept)"} for m in msgs]
    return {
        "child": {"name": child.name, "grade": child.grade, "avatar": child.avatar, "created_at": _iso(child.created_at)},
        "profile": {"interests": child.interests or [], "city": child.city, "area": child.area, "school_code": child.school_code,
                    "shown_to_classmates": bool(child.multiplayer_ok)},
        "consent": {"given_at": _iso(child.consent_at), "version": child.consent_version},
        "skills": [{"skill": s.skill_key, "mastery": s.mastery, "times_practised": s.observations, "secure": s.secure} for s in skills],
        "daily_plans": [{"day": p.day.isoformat(), "feeling": p.mood, "stars": p.stars,
                         "activities": [{"type": i["type"], "title": i.get("title"), "status": i["status"], "score": i.get("score")} for i in p.items],
                         "notes_for_parent": [f["text"] for f in p.flags]} for p in plans],
        "friend_chats": [{"day": c.day.isoformat(), "friend": c.friend_id, "mode": c.mode, "stars": c.stars,
                          "turns": [{"role": t["role"], "text": t["text"]} for t in c.turns], "notes_for_parent": [f["text"] for f in c.flags]}
                         for c in (await db.execute(select(FriendChat).where(FriendChat.child_id == child.id).order_by(FriendChat.day))).scalars().all()],
        "learning": await _learning_export(db, child.id),
        "homework_attempts": attempts,
        "tutor_and_study_messages": messages,
        "exported_at": datetime.now(timezone.utc).isoformat(),
    }


async def _learning_export(db: AsyncSession, child_id: uuid.UUID) -> dict:
    from app.learner import insights

    return await insights.export(db, child_id)


async def erase_child_data(db: AsyncSession, child: Child) -> dict:
    """Delete what has been learned about the child: skills, plans, attempts and their photos, study chats. The profile stays."""
    stations = await _station_ids(db, child.id)
    counts = {"skills": 0, "plans": 0, "attempts": 0, "photos": 0, "messages": 0, "friend_chats": 0}
    if stations:
        attempts = (await db.execute(select(PracticeAttempt).where(PracticeAttempt.station_id.in_(stations)))).scalars().all()
        for a in attempts:
            for path in (a.image_path, a.audio_path):
                if path:
                    await storage_service.delete_blob(path)
                    counts["photos"] += 1
        counts["attempts"] = len(attempts)
        msgs = (await db.execute(select(PracticeTutorMessage).where(PracticeTutorMessage.station_id.in_(stations)))).scalars().all()
        for m in msgs:
            if m.image_path:
                await storage_service.delete_blob(m.image_path)
                counts["photos"] += 1
        counts["messages"] = len(msgs)
        await db.execute(delete(PracticeTutorMessage).where(PracticeTutorMessage.station_id.in_(stations)))
        await db.execute(delete(PracticeAttempt).where(PracticeAttempt.station_id.in_(stations)))
        await db.execute(delete(PracticeAttemptSummary).where(PracticeAttemptSummary.station_id.in_(stations)))
    counts["skills"] = len((await db.execute(select(ChildSkill.id).where(ChildSkill.child_id == child.id))).scalars().all())
    counts["plans"] = len((await db.execute(select(DailyPlan.id).where(DailyPlan.child_id == child.id))).scalars().all())
    counts["friend_chats"] = len((await db.execute(select(FriendChat.id).where(FriendChat.child_id == child.id))).scalars().all())
    await db.execute(delete(FriendChat).where(FriendChat.child_id == child.id))
    await db.execute(delete(ChildSkill).where(ChildSkill.child_id == child.id))
    await db.execute(delete(DailyPlan).where(DailyPlan.child_id == child.id))
    from app.learner import store as learner_store

    counts["learning"] = await learner_store.erase(db, child.id)  # the learner model and its event log
    await db.commit()
    return counts


async def purge_old_photos(db: AsyncSession, days: int) -> int:
    """Delete homework photos (and scanned-page photos) older than `days`. What was READ from them is kept. 0 days = keep forever."""
    if days <= 0:
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    n = 0
    attempts = (await db.execute(select(PracticeAttempt).where(PracticeAttempt.image_path.is_not(None), PracticeAttempt.created_at < cutoff))).scalars().all()
    for a in attempts:
        await storage_service.delete_blob(a.image_path)
        a.image_path = None
        n += 1
    msgs = (await db.execute(select(PracticeTutorMessage).where(PracticeTutorMessage.image_path.is_not(None), PracticeTutorMessage.created_at < cutoff))).scalars().all()
    for m in msgs:
        await storage_service.delete_blob(m.image_path)
        m.image_path = None
        m.had_image = False
        n += 1
    await db.commit()
    return n
