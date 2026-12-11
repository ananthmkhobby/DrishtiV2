"""Parent self-registration: phone, place, consents, WhatsApp verification; child age and school

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("teachers") as t:
        t.alter_column("email", existing_type=sa.String(255), nullable=True)
        t.add_column(sa.Column("phone", sa.String(20), nullable=True))
        t.add_column(sa.Column("place", sa.String(120), nullable=True))
        t.add_column(sa.Column("accepted_terms_at", sa.DateTime(timezone=True), nullable=True))
        t.add_column(sa.Column("accepted_privacy_at", sa.DateTime(timezone=True), nullable=True))
        t.add_column(sa.Column("whatsapp_verified_at", sa.DateTime(timezone=True), nullable=True))
        t.create_unique_constraint("uq_teachers_phone", ["phone"])
    with op.batch_alter_table("children") as t:
        t.add_column(sa.Column("age", sa.Integer(), nullable=True))
        t.add_column(sa.Column("school", sa.String(160), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("children") as t:
        t.drop_column("school")
        t.drop_column("age")
    with op.batch_alter_table("teachers") as t:
        t.drop_constraint("uq_teachers_phone", type_="unique")
        for c in ("whatsapp_verified_at", "accepted_privacy_at", "accepted_terms_at", "place", "phone"):
            t.drop_column(c)
        t.alter_column("email", existing_type=sa.String(255), nullable=False)
