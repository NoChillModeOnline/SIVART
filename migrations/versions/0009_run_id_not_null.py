"""run_events.run_id and artifacts.run_id are required

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-04

UNIQUE (run_id, seq) and UNIQUE (run_id, relpath) do not apply to NULL run_ids, so a NULL would
slip past the per-run ordering and path guarantees. The code never writes one. This fails loudly
if any such row exists: run_events is append-only, so it could not be repaired from here.
Grants are unchanged (SET NOT NULL is not an UPDATE, so the append-only triggers stay quiet).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("run_events", "artifacts")

# Literal statements, one per table: no SQL is built from strings.
_CHECK = {
    "run_events": """
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM run_events WHERE run_id IS NULL) THEN
                RAISE EXCEPTION 'run_events has rows with a NULL run_id; fix them first';
            END IF;
        END $$
    """,
    "artifacts": """
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM artifacts WHERE run_id IS NULL) THEN
                RAISE EXCEPTION 'artifacts has rows with a NULL run_id; fix them first';
            END IF;
        END $$
    """,
}


def upgrade() -> None:
    for table in TABLES:
        op.execute(_CHECK[table])
        op.alter_column(table, "run_id", nullable=False)


def downgrade() -> None:
    for table in TABLES:
        op.alter_column(table, "run_id", nullable=True)
