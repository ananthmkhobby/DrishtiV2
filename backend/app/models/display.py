"""
Connect: a second screen (a TV or laptop browser) that shows what the phone-on-a-stand is working on. The phone stays the camera, the
microphone and the controller; the receiver only displays.

  DisplayReceiver  one browser that asked for a pairing code. Its secret (kept only in that browser) is its bearer token; the 6-digit code
                   is only the handle a phone uses to claim it. Both are stored hashed.
  DisplayEvent     what the phone told the screen, in order. Kept for a few minutes only.
  DisplayState     the latest picture of the screen for a station: a new or reconnecting receiver starts from this.
"""
import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class DisplayReceiver(Base):
    __tablename__ = "display_receivers"
    __table_args__ = (Index("ix_display_receivers_code", "code_hash"), Index("ix_display_receivers_net", "net_hash"))

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    secret_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")  # cleared once claimed: a code works once
    code_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Which network the screen asked from (a one-way fingerprint of the caller's address) and the name it shows, so a phone on the same Wi-Fi can offer it.
    net_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    label: Mapped[str] = mapped_column(String(40), nullable=False, default="", server_default="")
    station_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("practice_stations.id", ondelete="CASCADE"), nullable=True, index=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class DisplayEvent(Base):
    __tablename__ = "display_events"
    __table_args__ = (UniqueConstraint("station_id", "seq", name="uq_display_event_seq"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    station_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("practice_stations.id", ondelete="CASCADE"), nullable=False, index=True)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    type: Mapped[str] = mapped_column(String(30), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class DisplayState(Base):
    __tablename__ = "display_state"

    station_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("practice_stations.id", ondelete="CASCADE"), primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    state: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    phone_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
