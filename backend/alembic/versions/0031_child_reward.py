"""Per-child reward for finishing the homework that is due soon

Revision ID: 0031
Revises: 0030
Create Date: 2026-11-06
"""
from alembic import op
import sqlalchemy as sa

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("children", sa.Column("reward_minutes", sa.Integer(), nullable=True))
    op.add_column("children", sa.Column("reward_label", sa.String(80), nullable=True))


def downgrade() -> None:
    op.drop_column("children", "reward_label")
    op.drop_column("children", "reward_minutes")
