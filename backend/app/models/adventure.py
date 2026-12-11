import uuid
from datetime import date, datetime

from sqlalchemy import JSON, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, UniqueConstraint, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

_JsonType = JSONB().with_variant(JSON(), "sqlite")


class ChildSkill(Base):
    """
    What one child can do, per skill (see app/services/skills.py). `mastery` is a running 0-1 estimate; a skill is
    `secure` once it is high AND seen enough times, and only then does the plan move to the next skill in the strand
    and start spacing out reviews of this one.
    """

    __tablename__ = "child_skills"
    __table_args__ = (UniqueConstraint("child_id", "skill_key", name="uq_child_skill"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    child_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("children.id", ondelete="CASCADE"), nullable=False, index=True)
    skill_key: Mapped[str] = mapped_column(String(60), nullable=False)
    strand: Mapped[str] = mapped_column(String(20), nullable=False)
    mastery: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    observations: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    secure: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    review_gap_days: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_review_on: Mapped[date | None] = mapped_column(Date, nullable=True)


class DailyPlan(Base):
    """One child's plan for one day: a handful of short activities, plus how they said they felt."""

    __tablename__ = "daily_plans"
    __table_args__ = (UniqueConstraint("child_id", "day", name="uq_daily_plan"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    child_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("children.id", ondelete="CASCADE"), nullable=False, index=True)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    # [{id, type, strand, skill, difficulty, variant, content_key, status, results: {step: {...}}, score}]
    items: Mapped[list] = mapped_column(_JsonType, nullable=False, default=list)
    mood: Mapped[str | None] = mapped_column(String(20), nullable=True)
    stars: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Gentle notes for the parent: [{level: "note"|"high", item, text, at}]
    flags: Mapped[list] = mapped_column(_JsonType, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ContentCache(Base):
    """Generated activities and explore cards that depend on the skill, level and grade band, not on one child. Made once, shared."""

    __tablename__ = "content_cache"
    __table_args__ = (UniqueConstraint("kind", "key", name="uq_content_cache"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    key: Mapped[str] = mapped_column(String(200), nullable=False)
    payload: Mapped[dict] = mapped_column(_JsonType, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FriendChat(Base):
    """
    One conversation between a child and a PRETEND friend (an AI character; see app/services/friends_service.py).
      mode "ask":  the child asks an older friend (a senior) a question.
      mode "help": a younger friend (a junior) asks the child a question, and the child clarifies and explains.
    The whole transcript is kept so a parent can read it. Never a real child on the other end.
    """

    __tablename__ = "friend_chats"
    __table_args__ = (UniqueConstraint("child_id", "friend_id", "day", "mode", name="uq_friend_chat"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    child_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("children.id", ondelete="CASCADE"), nullable=False, index=True)
    friend_id: Mapped[str] = mapped_column(String(20), nullable=False)
    mode: Mapped[str] = mapped_column(String(6), nullable=False)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    turns: Mapped[list] = mapped_column(_JsonType, nullable=False, default=list)  # [{role: "child"|"friend", text, at}]
    seed: Mapped[dict | None] = mapped_column(_JsonType, nullable=True)  # help mode: the younger friend's question and what they misunderstand
    status: Mapped[str] = mapped_column(String(8), nullable=False, default="open")
    gets_it: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    stars: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    flags: Mapped[list] = mapped_column(_JsonType, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
