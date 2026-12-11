"""Namma Bengaluru neighbourhood: per-child switch, friend codes, friendships, activity log

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("children") as t:
        t.add_column(sa.Column("town_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        "friend_codes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("child_id", sa.Uuid(), sa.ForeignKey("children.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_friend_codes_child_id", "friend_codes", ["child_id"])
    op.create_table(
        "friendships",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("inviter_id", sa.Uuid(), sa.ForeignKey("children.id", ondelete="CASCADE"), nullable=False),
        sa.Column("joiner_id", sa.Uuid(), sa.ForeignKey("children.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("ended_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("inviter_id", "joiner_id", name="uq_friendship_pair"),
    )
    op.create_index("ix_friendships_inviter_id", "friendships", ["inviter_id"])
    op.create_index("ix_friendships_joiner_id", "friendships", ["joiner_id"])
    op.create_table(
        "town_log",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("child_id", sa.Uuid(), sa.ForeignKey("children.id", ondelete="CASCADE"), nullable=False),
        sa.Column("other_child_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("detail", sa.String(120), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_town_log_child_id", "town_log", ["child_id"])


def downgrade() -> None:
    op.drop_table("town_log")
    op.drop_table("friendships")
    op.drop_table("friend_codes")
    with op.batch_alter_table("children") as t:
        t.drop_column("town_enabled")
