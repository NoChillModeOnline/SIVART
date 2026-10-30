"""failed approval status

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-30

An approval whose action ran and failed is spent, but it was not "consumed" in the sense of
"executed". `failed` lets a replay say so. The application role already has UPDATE on `status`
(0002), so no new grant is needed. The argument-dropping trigger covers the new state too.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_STATUSES = "'pending', 'approved', 'denied', 'expired', 'consumed'"
NEW_STATUSES = f"{OLD_STATUSES}, 'failed'"


def _set_statuses(statuses: str) -> None:
    op.drop_constraint("ck_approvals_status", "approvals", type_="check")
    op.create_check_constraint("ck_approvals_status", "approvals", f"status IN ({statuses})")


def upgrade() -> None:
    _set_statuses(NEW_STATUSES)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION approvals_drop_sealed_arguments() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.status IN ('consumed', 'denied', 'expired', 'failed') THEN
                NEW.sealed_arguments := NULL;
            END IF;
            RETURN NEW;
        END
        $$
        """
    )


def downgrade() -> None:
    op.execute("UPDATE approvals SET status = 'consumed' WHERE status = 'failed'")
    _set_statuses(OLD_STATUSES)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION approvals_drop_sealed_arguments() RETURNS trigger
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
