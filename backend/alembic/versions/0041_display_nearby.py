"""Second screens can be found by phones on the same network: a network fingerprint and a friendly name per screen.

Revision ID: 0041
Revises: 0040
"""
import sqlalchemy as sa
from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 0039 creates display_receivers from the current model, so fresh upgrades already have these.
    insp = sa.inspect(op.get_bind())
    cols = {c["name"] for c in insp.get_columns("display_receivers")}
    indexes = {ix["name"] for ix in insp.get_indexes("display_receivers")}
    if "net_hash" not in cols:
        op.add_column(
            "display_receivers",
            sa.Column("net_hash", sa.String(64), nullable=False, server_default=""),
        )
    if "label" not in cols:
        op.add_column(
            "display_receivers",
            sa.Column("label", sa.String(40), nullable=False, server_default=""),
        )
    if "ix_display_receivers_net" not in indexes:
        op.create_index("ix_display_receivers_net", "display_receivers", ["net_hash"])


def downgrade() -> None:
    op.drop_index("ix_display_receivers_net", table_name="display_receivers")
    op.drop_column("display_receivers", "label")
    op.drop_column("display_receivers", "net_hash")
