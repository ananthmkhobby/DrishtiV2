import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Uuid, false, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Child(Base):
    """
    A child profile inside a family. The family account is a Teacher row (the
    parent); no password for the child, just an optional short PIN so a sibling
    can't open their homework.
    """

    __tablename__ = "children"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    parent_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("teachers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    grade: Mapped[str | None] = mapped_column(String(20), nullable=True)
    age: Mapped[int | None] = mapped_column(Integer, nullable=True)
    school: Mapped[str | None] = mapped_column(String(160), nullable=True)
    avatar: Mapped[str] = mapped_column(String(20), nullable=False, default="star")
    pin_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Reward earned by finishing the homework that is due soon, e.g. 30 minutes of "Drawing".
    reward_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reward_label: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # How many honest tries before "Show me the answer" appears. NULL = the answer is never shown (thinking first).
    answer_after_tries: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Today's claim of the reward: when it was taken and when the free time runs out (server clock, not the browser's).
    # The neighbourhood (meeting approved friends on the idle screen). Off until a parent turns it on for this child.
    town_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    reward_claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reward_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
