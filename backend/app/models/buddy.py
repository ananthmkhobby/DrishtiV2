import uuid
from datetime import date, datetime

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class BuddyInvite(Base):
    """
    A one-time code a parent makes for their child so another family can pair a child with them (see app/services/buddy_service.py).
    Only a hash of the code is kept. A child never makes or sees one: the code goes from one grown-up to another.
    """

    __tablename__ = "buddy_invites"
    __table_args__ = (Index("ix_buddy_invites_code", "code_hash", unique=True),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    child_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("children.id", ondelete="CASCADE"), nullable=False, index=True)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    school_code: Mapped[str] = mapped_column(String(20), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Buddy(Base):
    """
    Two children whose parents both said yes. child_a_id is always the smaller id, so a pair has exactly one row however it was made.
    status: active | ended. An ended pair stays as a row (so the history is honest) and can be made again with a new code.
    """

    __tablename__ = "buddies"
    __table_args__ = (UniqueConstraint("child_a_id", "child_b_id", name="uq_buddy_pair"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    child_a_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("children.id", ondelete="CASCADE"), nullable=False, index=True)
    child_b_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("children.id", ondelete="CASCADE"), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(8), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Race(Base):
    """
    A two-seat race between buddies (see app/services/race_service.py). Each checkpoint asks BOTH children one question at their own level
    (a MarketOrder with this race_id); the car moves on when both have finished theirs. Only counts are kept here.

    status: lobby (waiting for the buddy to join) | running | finished (reached the last checkpoint) | timeup | cancelled | expired (nobody joined)
    progress is the checkpoint the car reached, written when the race is settled.
    """

    __tablename__ = "races"
    __table_args__ = (
        # a pair has at most ONE race waiting or running, however many times "start" is pressed in the same instant
        Index("uq_race_one_open", "buddy_id", unique=True, sqlite_where=text("status in ('lobby','running')"), postgresql_where=text("status in ('lobby','running')")),
        Index("ix_races_school_status", "school_code", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    buddy_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("buddies.id", ondelete="CASCADE"), nullable=False, index=True)
    school_code: Mapped[str] = mapped_column(String(20), nullable=False)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("children.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="lobby")
    checkpoints: Mapped[int] = mapped_column(Integer, nullable=False, default=6)
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Duel(Base):
    """
    A Buddy Challenge between two buddies (see app/services/duel_service.py): each learns one half of a concept, sends the other a challenge
    built from a fixed menu, and the pair finish when both have answered. Nothing a child types is kept: only small picks.

    The starter learns half 0 and the guest half 1. starter_challenge / guest_challenge are the picks each SENT (null until sent); the
    question a child answers is a MarketOrder with this duel_id, owned by the child who answers it.
    status: lobby (waiting for the buddy) | running | finished | cancelled | expired
    """

    __tablename__ = "duels"
    __table_args__ = (
        Index("uq_duel_one_open", "buddy_id", unique=True, sqlite_where=text("status in ('lobby','running')"), postgresql_where=text("status in ('lobby','running')")),
        Index("ix_duels_school_status", "school_code", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    buddy_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("buddies.id", ondelete="CASCADE"), nullable=False, index=True)
    school_code: Mapped[str] = mapped_column(String(20), nullable=False)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("children.id", ondelete="CASCADE"), nullable=False)
    concept: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="lobby")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    starter_ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # has read their own half
    guest_ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    starter_challenge: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    guest_challenge: Mapped[dict | None] = mapped_column(JSON, nullable=True)
