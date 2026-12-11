"""Home learning only: drop the classroom tables and columns, add concept tasks

Drishti is now an app for children doing homework and learning concepts that a
guardian sets. The classroom product (board capture, OCR, AI notes, lesson plans,
textbooks, sync, voice, TiQer export, radar, tutor) is gone, so are its tables.

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-01
"""
from alembic import op
import sqlalchemy as sa

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None

# Children before parents, so a plain DROP works on SQLite too (Postgres also gets CASCADE).
DEAD_TABLES = [
    "textbook_figures", "textbook_chapters", "textbooks",
    "practice_radar_alerts", "practice_tutor_messages",
    "quiz_questions", "missing_concepts", "experiment_suggestions", "classroom_memory",
    "tiqer_export_log", "jobs", "ocr_results", "frames",
    "lesson_plans", "session_audios", "audience_metrics",
    "sync_events", "sync_queue", "voice_events", "devices",
    "ai_outputs", "classrooms", "programs", "schools",
]

DEAD_COLUMNS = {
    "sessions": [
        "classroom_id", "local_session_id", "instructor_name", "board_type", "capture_mode",
        "capture_interval_sec", "frame_count", "sync_status", "board_roi", "started_at", "completed_at",
    ],
    "teachers": ["school_id", "phone", "role", "is_verified"],
    "practice_questions": ["ai_output_id"],
}


def upgrade() -> None:
    bind = op.get_bind()
    pg = bind.dialect.name == "postgresql"
    inspector = sa.inspect(bind)

    for table, cols in DEAD_COLUMNS.items():
        present = {c["name"] for c in inspector.get_columns(table)}
        cols = [c for c in cols if c in present]
        if not cols:
            continue
        # Postgres drops a column's indexes and constraints with it. SQLite rebuilds
        # the table, so indexes on a dropped column must go first.
        if not pg:
            for ix in inspector.get_indexes(table):
                if set(ix["column_names"]) & set(cols):
                    op.drop_index(ix["name"], table_name=table)
        with op.batch_alter_table(table) as batch:
            if not pg:
                # SQLite rebuilds the table; drop FKs and uniques that name a dead column first.
                for fk in inspector.get_foreign_keys(table):
                    if fk.get("name") and set(fk["constrained_columns"]) & set(cols):
                        batch.drop_constraint(fk["name"], type_="foreignkey")
                for uq in inspector.get_unique_constraints(table):
                    if uq.get("name") and set(uq["column_names"]) & set(cols):
                        batch.drop_constraint(uq["name"], type_="unique")
            for col in cols:
                batch.drop_column(col)

    for table in DEAD_TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table}{' CASCADE' if pg else ''}")

    op.add_column("sessions", sa.Column("kind", sa.String(20), nullable=False, server_default="homework"))
    op.add_column("sessions", sa.Column("lesson", sa.Text(), nullable=True))

    # "teacher" and "parent" are now "guardian" in values the API returns.
    op.execute("UPDATE practice_attempts SET student_state = 'guardian_required' WHERE student_state = 'teacher_required'")
    op.execute("UPDATE practice_attempts SET post_hint_outcome = 'escalated_to_guardian' WHERE post_hint_outcome = 'escalated_to_teacher'")
    op.execute("UPDATE practice_questions SET source = 'guardian' WHERE source = 'parent'")


def downgrade() -> None:
    # The dropped classroom data cannot be brought back; restore from a backup taken before 0034.
    raise NotImplementedError("0034 drops the classroom tables for good. Restore a pre-0034 backup instead.")
