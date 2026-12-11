"""Family/homework model: children, tablet link codes; drop classroom pairing

Revision ID: 0030
Revises: 0029
Create Date: 2026-11-06
"""
from alembic import op
import sqlalchemy as sa

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "children",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("parent_id", sa.Uuid(), sa.ForeignKey("teachers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("grade", sa.String(20), nullable=True),
        sa.Column("avatar", sa.String(20), nullable=False, server_default="star"),
        sa.Column("pin_hash", sa.String(255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_children_parent_id", "children", ["parent_id"])

    op.add_column("teachers", sa.Column("link_code_hash", sa.String(64), nullable=True))
    op.add_column("teachers", sa.Column("link_code_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_teachers_link_code_hash", "teachers", ["link_code_hash"])

    op.add_column("sessions", sa.Column("child_id", sa.Uuid(), sa.ForeignKey("children.id", ondelete="SET NULL"), nullable=True))
    op.add_column("sessions", sa.Column("due_on", sa.Date(), nullable=True))
    op.create_index("ix_sessions_child_id", "sessions", ["child_id"])

    op.add_column("practice_stations", sa.Column("child_id", sa.Uuid(), sa.ForeignKey("children.id", ondelete="SET NULL"), nullable=True))
    op.create_index("ix_practice_stations_child_id", "practice_stations", ["child_id"])

    op.add_column("practice_questions", sa.Column("position", sa.Integer(), nullable=False, server_default="0"))

    op.drop_index("ix_practice_stations_pair_code_hash", table_name="practice_stations")
    op.drop_column("practice_stations", "pair_code_expires_at")
    op.drop_column("practice_stations", "pair_code_hash")


def downgrade() -> None:
    op.drop_column("practice_questions", "position")
    op.add_column("practice_stations", sa.Column("pair_code_hash", sa.String(64), nullable=True))
    op.add_column("practice_stations", sa.Column("pair_code_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_practice_stations_pair_code_hash", "practice_stations", ["pair_code_hash"])
    op.drop_index("ix_practice_stations_child_id", table_name="practice_stations")
    op.drop_column("practice_stations", "child_id")
    op.drop_index("ix_sessions_child_id", table_name="sessions")
    op.drop_column("sessions", "due_on")
    op.drop_column("sessions", "child_id")
    op.drop_index("ix_teachers_link_code_hash", table_name="teachers")
    op.drop_column("teachers", "link_code_expires_at")
    op.drop_column("teachers", "link_code_hash")
    op.drop_index("ix_children_parent_id", table_name="children")
    op.drop_table("children")
