"""Rides, delivery tasks, races, buddy challenges, Market Day, learner model and the child profile (ported from the ACI street).

Revision ID: 0038
Revises: 0037
"""
import sqlalchemy as sa
from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None

# Keep parent tables before children: upgrade creates in this order and downgrade drops in reverse.
TABLES = (
    "child_skills",
    "content_cache",
    "daily_plans",
    "friend_chats",
    "buddies",
    "buddy_invites",
    "showdowns",
    "delivery_jobs",
    "duels",
    "races",
    "market_orders",
    "child_learner_profile",
    "child_topic_state",
    "learning_events",
    "practice_tutor_messages",
    "question_ai_cache",
)


def upgrade() -> None:
    import app.models  # noqa: F401  (registers every table)
    from app.models.base import Base

    bind = op.get_bind()
    for name in TABLES:
        if name in Base.metadata.tables:
            Base.metadata.tables[name].create(bind, checkfirst=True)
    cols = {c["name"] for c in sa.inspect(bind).get_columns("children")}
    for name, col in (
        ("consent_at", sa.Column("consent_at", sa.DateTime(timezone=True), nullable=True)),
        ("consent_version", sa.Column("consent_version", sa.String(20), nullable=True)),
        ("interests", sa.Column("interests", sa.JSON(), nullable=True)),
        ("city", sa.Column("city", sa.String(40), nullable=True)),
        ("area", sa.Column("area", sa.String(40), nullable=True)),
        ("school_code", sa.Column("school_code", sa.String(20), nullable=True)),
        ("multiplayer_ok", sa.Column("multiplayer_ok", sa.Boolean(), nullable=False, server_default=sa.false())),
    ):
        if name not in cols:
            op.add_column("children", col)


def downgrade() -> None:
    for name in ("multiplayer_ok", "school_code", "area", "city", "interests", "consent_version", "consent_at"):
        op.drop_column("children", name)
    for name in reversed(TABLES):
        op.execute(sa.text(f"DROP TABLE IF EXISTS {name}"))
