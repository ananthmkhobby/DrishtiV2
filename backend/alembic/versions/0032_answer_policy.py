"""Per-child answer policy: show the answer only after N honest tries

Revision ID: 0032
Revises: 0031
Create Date: 2026-11-06
"""
from alembic import op
import sqlalchemy as sa

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("children", sa.Column("answer_after_tries", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("children", "answer_after_tries")
