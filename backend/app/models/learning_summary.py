"""The long memory: one row per child, month, subject and topic. Kept after the detailed history is gone, so a year on we still know what was covered."""
import uuid
from datetime import date, datetime

from sqlalchemy import Date, DateTime, Float, ForeignKey, Index, Integer, String, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class LearningSummary(Base):
    __tablename__ = "learning_summaries"
    __table_args__ = (
        UniqueConstraint("child_id", "month", "subject", "topic", name="uq_learning_summary"),
        Index("ix_learning_summary_child_month", "child_id", "month"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    child_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("children.id", ondelete="CASCADE"), nullable=False)
    month: Mapped[date] = mapped_column(Date, nullable=False)                      # the first day of the month
    subject: Mapped[str] = mapped_column(String(10), nullable=False)
    topic: Mapped[str] = mapped_column(String(60), nullable=False)
    finished: Mapped[int] = mapped_column(Integer, nullable=False, default=0)       # questions finished that month
    alone: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    self_fixed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    after_hint: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    answer_shown: Mapped[int] = mapped_column(Integer, nullable=False, default=0)   # needed revision
    help_rounds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    theta_end: Mapped[float | None] = mapped_column(Float, nullable=True)           # ability at the end of the month
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
