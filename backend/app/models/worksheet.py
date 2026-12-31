import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Worksheet(Base):
    """A worksheet or practice paper the AI wrote for a parent: from a textbook chapter, or modelled on a paper they uploaded.
    Each question carries its type, Bloom's level, skill tags, marks and a model answer."""

    __tablename__ = "worksheets"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    parent_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("teachers.id", ondelete="CASCADE"), nullable=False, index=True)
    child_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("children.id", ondelete="SET NULL"), nullable=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    subject: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    grade: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    chapter: Mapped[str | None] = mapped_column(String(200), nullable=True)
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="chapter")   # "chapter" | "model_paper"
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ready")     # "making" | "ready" | "failed"
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    question_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    questions: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
