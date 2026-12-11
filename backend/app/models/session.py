import uuid
from datetime import date, datetime
from sqlalchemy import String, Text, Date, DateTime, func, Uuid, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from app.models.base import Base


class Session(Base):
    """One homework or concept a guardian set. The account that owns it is teacher_id (a Teacher row = guardian)."""

    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)

    teacher_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("teachers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Home use: a Session is one homework. child_id null = for every child in the family.
    child_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("children.id", ondelete="SET NULL"), nullable=True, index=True
    )
    due_on: Mapped[date | None] = mapped_column(Date, nullable=True)

    subject: Mapped[str | None] = mapped_column(String(100), nullable=True)
    grade: Mapped[str | None] = mapped_column(String(50), nullable=True)
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # "homework" = questions the guardian gave; "concept" = learn a topic (lesson, then practice).
    kind: Mapped[str] = mapped_column(String(20), default="homework", server_default="homework", nullable=False)
    # The short explanation a child reads first, for kind="concept".
    lesson: Mapped[str | None] = mapped_column(Text, nullable=True)

    # active | completed
    status: Mapped[str] = mapped_column(String(30), default="active")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Soft delete: deleted homework is excluded from every listing and lookup, but the data stays.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
