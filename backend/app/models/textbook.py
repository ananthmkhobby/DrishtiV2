import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Textbook(Base):
    """A soft copy (PDF) of a school textbook a parent uploaded. The child can read it; homework is matched to it."""

    __tablename__ = "textbooks"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    parent_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("teachers.id", ondelete="CASCADE"), nullable=False, index=True)
    # Whose book it is. NULL = every child in the family (same grade, e.g. twins).
    child_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("children.id", ondelete="CASCADE"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    subject: Mapped[str] = mapped_column(String(100), nullable=False)
    grade: Mapped[str] = mapped_column(String(20), nullable=False)
    publisher: Mapped[str | None] = mapped_column(String(160), nullable=True)
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)  # under UPLOAD_DIR
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # The text of each page ("" for a scanned page with no text layer), so homework can be found in the book. No AI.
    pages_text: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
