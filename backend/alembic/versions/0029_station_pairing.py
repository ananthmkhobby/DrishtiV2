"""Add tablet pairing columns to practice_stations

Revision ID: 0029
Revises: 0028
Create Date: 2026-11-06
"""
from alembic import op
import sqlalchemy as sa

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("practice_stations", sa.Column("pair_code_hash", sa.String(64), nullable=True))
    op.add_column("practice_stations", sa.Column("pair_code_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_practice_stations_pair_code_hash", "practice_stations", ["pair_code_hash"])


def downgrade() -> None:
    op.drop_index("ix_practice_stations_pair_code_hash", table_name="practice_stations")
    op.drop_column("practice_stations", "pair_code_expires_at")
    op.drop_column("practice_stations", "pair_code_hash")
