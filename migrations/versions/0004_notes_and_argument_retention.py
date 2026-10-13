"""notes table; drop stored arguments at terminal states

Revision ID: 0004
Revises: 0003
Create Date: 2026-10-12

1. `notes`, the storage for the notes.create tool. The application role may read and insert;
   it cannot change or delete a note.
2. A trigger that clears `approvals.sealed_arguments` as soon as a request is consumed, denied
   or expired, so encrypted arguments are not retained once they can no longer be used. It is
   enforced here rather than by granting the application UPDATE on that column.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "notes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("idempotency_key", name="uq_notes_idempotency_key"),
    )
    op.execute("GRANT SELECT, INSERT ON notes TO sivart_app")

    op.execute(
        """
        CREATE FUNCTION approvals_drop_sealed_arguments() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.status IN ('consumed', 'denied', 'expired') THEN
                NEW.sealed_arguments := NULL;
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER approvals_drop_sealed_arguments
        BEFORE INSERT OR UPDATE ON approvals
        FOR EACH ROW EXECUTE FUNCTION approvals_drop_sealed_arguments()
        """
    )
    # Rows that reached a terminal state before this trigger existed.
    op.execute(
        "UPDATE approvals SET sealed_arguments = NULL "
        "WHERE status IN ('consumed', 'denied', 'expired') AND sealed_arguments IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER approvals_drop_sealed_arguments ON approvals")
    op.execute("DROP FUNCTION approvals_drop_sealed_arguments()")
    op.execute("REVOKE ALL ON notes FROM sivart_app")
    op.drop_table("notes")
