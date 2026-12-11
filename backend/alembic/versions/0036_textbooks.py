"""Textbook library: soft copies of school textbooks per child / grade / subject

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "textbooks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("parent_id", sa.Uuid(), sa.ForeignKey("teachers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("child_id", sa.Uuid(), sa.ForeignKey("children.id", ondelete="CASCADE"), nullable=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("subject", sa.String(100), nullable=False),
        sa.Column("grade", sa.String(20), nullable=False),
        sa.Column("publisher", sa.String(160), nullable=True),
        sa.Column("file_path", sa.String(500), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("pages_text", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_textbooks_parent_id", "textbooks", ["parent_id"])
    op.create_index("ix_textbooks_child_id", "textbooks", ["child_id"])


def downgrade() -> None:
    op.drop_index("ix_textbooks_child_id", "textbooks")
    op.drop_index("ix_textbooks_parent_id", "textbooks")
    op.drop_table("textbooks")
