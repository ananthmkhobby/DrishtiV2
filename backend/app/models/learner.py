import uuid
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class LearningEvent(Base):
    """
    One thing a child did with a question: answered it, asked for a hint, or skipped it. Append-only. Everything the learner model knows
    can be rebuilt from this log, so the model can get better without losing history.

    response_ms is the time from the question being shown (or from the previous event on it) to this one. It is NULL when we do not know
    (never guessed), and the model ignores it then.
    """

    __tablename__ = "learning_events"
    __table_args__ = (
        Index("ix_learning_events_child_ts", "child_id", "ts"),
        Index("ix_learning_events_child_subject_ts", "child_id", "subject", "ts"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    child_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("children.id", ondelete="CASCADE"), nullable=False)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    source: Mapped[str] = mapped_column(String(10), nullable=False)  # market | job | showdown | race | ride
    kind: Mapped[str] = mapped_column(String(8), nullable=False)  # answer | hint | skip
    order_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("market_orders.id", ondelete="SET NULL"), nullable=True)
    subject: Mapped[str] = mapped_column(String(10), nullable=False)  # maths | science | life
    topic: Mapped[str] = mapped_column(String(60), nullable=False)  # a skill key (maths.middle.times) or a topic (science.hot)
    bloom: Mapped[str | None] = mapped_column(String(10), nullable=True)  # remember | understand | apply | analyze | evaluate | create
    level: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    item_key: Mapped[str | None] = mapped_column(String(20), nullable=True)  # which exact question, so it is not served again too soon
    correct: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    picked: Mapped[str | None] = mapped_column(String(40), nullable=True)  # what was chosen or typed: wrong choices say which misconception
    response_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tries_before: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    hints_before: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    final: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)  # this event finished the question
    guess: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)  # wrong, and too fast to have read it
    context: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # hour of day, the job's kind, ... small and plain


class ChildTopicState(Base):
    """
    What one child can do with one topic: an ability estimate on the same scale as the questions' difficulty, how sure we are, how they do
    at each level of thinking, and how fluent they are. See app/learner/model.py for the arithmetic: it is deliberately simple.
    """

    __tablename__ = "child_topic_state"
    __table_args__ = (UniqueConstraint("child_id", "subject", "topic", name="uq_child_topic"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    child_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("children.id", ondelete="CASCADE"), nullable=False, index=True)
    subject: Mapped[str] = mapped_column(String(10), nullable=False)
    topic: Mapped[str] = mapped_column(String(60), nullable=False)
    theta: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)  # ability on the difficulty scale (about -3 to 3)
    n: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # questions finished
    bloom: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)  # {"remember": 0.9, "apply": 0.5}: share right at each level, recent-weighted
    fluency: Mapped[float | None] = mapped_column(Float, nullable=True)  # typical time taken against the time a question needs (1 is typical, below is quicker)
    streak: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # right first time, in a row
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_outcome: Mapped[str | None] = mapped_column(String(8), nullable=True)


class ChildLearnerProfile(Base):
    """
    How a child tends to learn, from what they actually do (never from a label): each signal is a running average of a plain behaviour.
    Shown to parents in words, never as a score, and never to other children.
    """

    __tablename__ = "child_learner_profile"

    child_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("children.id", ondelete="CASCADE"), primary_key=True)
    persistence: Mapped[float | None] = mapped_column(Float, nullable=True)  # after a mistake, did they try again (1) or move on (0)
    help_seeking: Mapped[float | None] = mapped_column(Float, nullable=True)  # asked for a hint before trying (1) or not (0)
    guessing: Mapped[float | None] = mapped_column(Float, nullable=True)  # wrong answers that came faster than the question could be read
    stretch: Mapped[float | None] = mapped_column(Float, nullable=True)  # how they do when a question is hard for them
    affinity: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)  # engagement by subject: {"maths": 0.6, "science": 0.8}
    counts: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)  # how many observations each signal rests on
    band_shift: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)  # {"maths": 1}: working a band above (or below) their grade
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
