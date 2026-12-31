import uuid
from datetime import date, datetime

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class MarketOrder(Base):
    """
    One customer's order at the child's Market Day stall (see app/services/market_service.py). Orders are made in code, so the right
    answer is known exactly and is kept here on the server: it is only ever sent to the child once the order is over.

    status: open (waiting) | served (right) | learned (the answer was shown after help) | skipped
    A stage of a delivery job is an order with a job_id: the question is only asked once the child has reached that stage's place.
    """

    __tablename__ = "market_orders"
    __table_args__ = (
        UniqueConstraint("child_id", "day", "seq", name="uq_market_order_seq"),
        Index("ix_market_orders_day_status", "day", "status"),
        Index("ix_market_orders_child_day", "child_id", "day"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    child_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("children.id", ondelete="CASCADE"), nullable=False, index=True)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)  # 0, 1, 2 ... within the day
    skill_key: Mapped[str] = mapped_column(String(60), nullable=False)
    level: Mapped[int] = mapped_column(Integer, nullable=False, default=1)  # 1 easier .. 3 harder, from what the child can already do
    stall: Mapped[str] = mapped_column(String(40), nullable=False)
    customer: Mapped[str] = mapped_column(String(40), nullable=False)
    customer_emoji: Mapped[str] = mapped_column(String(8), nullable=False)
    text: Mapped[str] = mapped_column(String(600), nullable=False)
    unit: Mapped[str | None] = mapped_column(String(8), nullable=True)
    answer: Mapped[str] = mapped_column(String(40), nullable=False)
    hint1: Mapped[str] = mapped_column(String(300), nullable=False)
    hint2: Mapped[str] = mapped_column(String(300), nullable=False)
    explain: Mapped[str] = mapped_column(String(400), nullable=False)
    tries: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # wrong answers
    hints_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="open")
    tip: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # coins earned: only a number on the screen
    bloom: Mapped[str | None] = mapped_column(String(10), nullable=True)  # the level of thinking the question asks for (remember, understand, apply, analyze, evaluate)
    item_key: Mapped[str | None] = mapped_column(String(20), nullable=True)  # which exact question this is, so a child does not meet it again too soon
    shown_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # when the child's screen showed it: the clock for how long they took
    last_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # the last answer or hint on it
    options: Mapped[list | None] = mapped_column(JSON, nullable=True)  # a multiple-choice question: the choices, answered by position ("0", "1", ...)
    subject: Mapped[str] = mapped_column(String(10), nullable=False, default="maths")  # maths | science | life
    job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("delivery_jobs.id", ondelete="CASCADE"), nullable=True, index=True)  # a stage of a delivery job
    stage: Mapped[int | None] = mapped_column(Integer, nullable=True)  # which stage of that job
    showdown_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("showdowns.id", ondelete="SET NULL"), nullable=True, index=True)  # set when the order is part of a Street Showdown
    race_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("races.id", ondelete="SET NULL"), nullable=True, index=True)  # set when the order is a checkpoint of a buddy race
    race_cp: Mapped[int | None] = mapped_column(Integer, nullable=True)  # which checkpoint of that race (0, 1, 2 ...)
    duel_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("duels.id", ondelete="SET NULL"), nullable=True, index=True)  # set when the order is a buddy's challenge
    fare_kind: Mapped[str | None] = mapped_column(String(8), nullable=True)  # "metro" or "auto" when the order is a fare question before a ride
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Showdown(Base):
    """
    One live round of Street Showdown for a school: everyone who joins serves up to 5 customers against a shared clock, and the street
    wins together when enough orders are served. Only counts are kept: who served what is never shown to other children.

    status: running | won | timeup
    """

    __tablename__ = "showdowns"
    __table_args__ = (
        UniqueConstraint("school_code", "day", "round_no", name="uq_showdown_round"),
        # a school has at most ONE running round, however many children press "start" in the same instant
        Index("uq_showdown_one_running", "school_code", unique=True, sqlite_where=text("status = 'running'"), postgresql_where=text("status = 'running'")),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    school_code: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    round_no: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="running")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    served: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # the count when the round was settled
    players: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    goal: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class DeliveryJob(Base):
    """
    One delivery job: an order that arrives as a notification, is collected at one place and handed over at another, with something that
    happens on the way (see app/jobs). The plan is in `stages`; the questions and situations themselves are never sent to the browser until
    the child has reached the stage they belong to.

    status: offered (the notification, not yet accepted) | active | delivered | declined | abandoned | expired
    stages: [{"i": 0, "type": "visit", "role": "pickup", "place": id, "reached": bool, "order_id": uuid},
             {"i": 1, "type": "event", "at": {x, z, name}, "situation": id, "reached": bool, "answered": bool, "choice": int | None, "score": int | None},
             {"i": 2, "type": "visit", "role": "dropoff", ...}]
    """

    __tablename__ = "delivery_jobs"
    __table_args__ = (
        Index("ix_delivery_jobs_child_status", "child_id", "status"),
        Index("ix_delivery_jobs_child_day", "child_id", "day"),
        # a child has at most ONE open job (an offer or one under way), however many times the screen asks in the same instant
        Index("uq_delivery_job_open", "child_id", unique=True, sqlite_where=text("status in ('offered','active')"), postgresql_where=text("status in ('offered','active')")),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    child_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("children.id", ondelete="CASCADE"), nullable=False)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    template: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="offered")
    item: Mapped[str] = mapped_column(String(80), nullable=False)
    seed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # the questions are rebuilt from this, so an offer needs no rows of their own
    stages: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    tip: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # the total earned, set when delivered
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
