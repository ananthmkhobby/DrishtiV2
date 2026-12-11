"""Reward claim lives on the server: when it was taken and when it ends

Revision ID: 0033
Revises: 0032
Create Date: 2026-11-09
"""
from alembic import op
import sqlalchemy as sa

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("children", sa.Column("reward_claimed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("children", sa.Column("reward_ends_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("children", "reward_ends_at")
    op.drop_column("children", "reward_claimed_at")
