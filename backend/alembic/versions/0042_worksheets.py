"""Worksheets and practice papers the AI writes from a textbook chapter or a model paper.

Revision ID: 0042
Revises: 0041
"""
import sqlalchemy as sa
from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "worksheets",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("parent_id", sa.Uuid(), sa.ForeignKey("teachers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("child_id", sa.Uuid(), sa.ForeignKey("children.id", ondelete="SET NULL"), nullable=True),
        sa.Column("title", sa.String(240), nullable=False),
        sa.Column("subject", sa.String(100), nullable=False, server_default=""),
        sa.Column("grade", sa.String(20), nullable=False, server_default=""),
        sa.Column("chapter", sa.String(200), nullable=True),
        sa.Column("source", sa.String(20), nullable=False, server_default="chapter"),
        sa.Column("status", sa.String(20), nullable=False, server_default="ready"),
        sa.Column("error", sa.String(300), nullable=True),
        sa.Column("question_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("questions", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_worksheets_parent_id", "worksheets", ["parent_id"])


def downgrade() -> None:
    op.drop_index("ix_worksheets_parent_id", table_name="worksheets")
    op.drop_table("worksheets")
