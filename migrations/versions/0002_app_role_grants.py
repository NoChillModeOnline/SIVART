"""least-privilege application role

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-12

The application connects as `sivart_app`, which is not the table owner: it cannot drop tables,
disable the audit triggers, delete anything, or rewrite what an approval was for. Every later
migration must grant this role explicitly; nothing is granted by default.

The role is created NOLOGIN here. Its password comes from .env through
`scripts/provision_db_role.py`, never from a migration.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Roles are cluster-wide, so this may already exist from another database.
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'sivart_app') THEN
                CREATE ROLE sivart_app NOLOGIN;
            END IF;
        END
        $$
        """
    )
    op.execute("GRANT USAGE ON SCHEMA public TO sivart_app")
    op.execute("GRANT SELECT, INSERT ON approvals TO sivart_app")
    # Only the decision columns may change; tool, fingerprint, arguments and key are immutable.
    op.execute("GRANT UPDATE (status, decided_at, decided_by) ON approvals TO sivart_app")
    op.execute("GRANT SELECT, INSERT ON audit_log TO sivart_app")


def downgrade() -> None:
    # The role itself is left in place: it is cluster-wide and may serve other databases.
    op.execute("REVOKE ALL ON audit_log FROM sivart_app")
    op.execute("REVOKE ALL ON approvals FROM sivart_app")
    op.execute("REVOKE USAGE ON SCHEMA public FROM sivart_app")
