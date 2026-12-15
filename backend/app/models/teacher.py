import uuid
from datetime import datetime
from sqlalchemy import String, Boolean, DateTime, func, Uuid
from sqlalchemy.orm import Mapped, mapped_column
from app.models.base import Base


class Teacher(Base):
    """
    The guardian's account (parent or other guardian). Children and homework hang off it.
    The table keeps its old name, teachers, so existing databases need no rename.
    """

    __tablename__ = "teachers"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)  # null for families who registered by QR (phone only)
    # bcrypt hash. Null until a password is set.
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Self-registration from the QR code in the box. phone is digits only with country code, e.g. 919876543210.
    phone: Mapped[str | None] = mapped_column(String(20), unique=True, nullable=True)
    place: Mapped[str | None] = mapped_column(String(120), nullable=True)
    accepted_terms_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_privacy_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Set when the parent's first WhatsApp message arrives from this phone. Until then a QR-registered family's tablet is locked.
    whatsapp_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    # Family tablet linking: sha256 of a short-lived single-use code (never the code itself).
    link_code_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    link_code_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Every tablet token issued before this moment stops working ("sign out all tablets"). Covers tablets linked before devices were registered.
    devices_valid_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
