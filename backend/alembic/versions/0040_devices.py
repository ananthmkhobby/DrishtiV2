"""Registered tablets and phones, and "sign out all tablets".

Revision ID: 0040
Revises: 0039
"""
import sqlalchemy as sa
from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    import app.models  # noqa: F401
    from app.models.base import Base

    bind = op.get_bind()
    for name in ("devices", "learning_summaries"):
        Base.metadata.tables[name].create(bind, checkfirst=True)
    cols = {c["name"] for c in sa.inspect(bind).get_columns("teachers")}
    if "devices_valid_after" not in cols:
        op.add_column("teachers", sa.Column("devices_valid_after", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("teachers", "devices_valid_after")
    op.drop_table("learning_summaries")
    op.drop_table("devices")
