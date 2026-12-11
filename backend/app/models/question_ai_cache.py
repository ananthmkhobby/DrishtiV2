import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, JSON, String, UniqueConstraint, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

_JsonType = JSONB().with_variant(JSON(), "sqlite")


class QuestionAICache(Base):
    """
    AI output that depends on the QUESTION (and the child's situation), not on the child, kept once and reused for
    everyone. Two reasons: every child in the same spot gets the same hint or building-block check (consistency), and
    the AI is called once instead of once per child per press (cost).

      reference_answer   the answer key to check hints against when the parent did not type one
      prereq_map         the chain of building blocks under the question (see study_service.prereq_map)
      hint               a hint, keyed by level + status + misconception + grade band
    """

    __tablename__ = "question_ai_cache"
    __table_args__ = (UniqueConstraint("question_id", "kind", "key", name="uq_question_ai_cache"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    question_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("practice_questions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    key: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    payload: Mapped[dict] = mapped_column(_JsonType, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
