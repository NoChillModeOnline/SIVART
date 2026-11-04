"""approval state machine in the database; expired and failed requests free their key

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-04

1. The unique (tool, idempotency_key) constraint becomes a partial unique index that ignores
   `expired` and `failed` rows. Idempotency keys are stable for a UTC day, so a request that
   lapsed or whose action failed could not be asked for again until tomorrow. Handlers are
   idempotent on the key, so a fresh request for a failed action is safe. Expired and failed rows
   stay on record.
2. A trigger allows exactly the transitions the code makes, so a bug or a hand-written UPDATE
   cannot revive a spent approval or insert one that starts out approved:
     INSERT as pending; pending -> approved | denied | expired;
     approved -> consumed | expired | denied; consumed -> failed.
   denied, expired and failed are terminal; nothing else is allowed.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LIVE = "status NOT IN ('expired', 'failed')"


def upgrade() -> None:
    op.drop_constraint("uq_approvals_tool_idempotency_key", "approvals", type_="unique")
    op.create_index(
        "uq_approvals_tool_idempotency_key",
        "approvals",
        ["tool", "idempotency_key"],
        unique=True,
        postgresql_where=LIVE,
    )

    op.execute(
        """
        CREATE FUNCTION approvals_enforce_transitions() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.status <> 'pending' THEN
                    RAISE EXCEPTION 'approvals must be created as pending (got %)', NEW.status;
                END IF;
                RETURN NEW;
            END IF;
            IF (OLD.status, NEW.status) IN (
                ('pending', 'approved'),
                ('pending', 'denied'),
                ('pending', 'expired'),
                ('approved', 'consumed'),
                ('approved', 'expired'),
                ('approved', 'denied'),
                ('consumed', 'failed')
            ) THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'illegal approval transition % -> %', OLD.status, NEW.status;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER approvals_enforce_transitions
        BEFORE INSERT OR UPDATE ON approvals
        FOR EACH ROW EXECUTE FUNCTION approvals_enforce_transitions()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER approvals_enforce_transitions ON approvals")
    op.execute("DROP FUNCTION approvals_enforce_transitions()")
    op.drop_index("uq_approvals_tool_idempotency_key", table_name="approvals")
    # Fails loudly if a retried key now has several rows: resolve those by hand first.
    op.create_unique_constraint(
        "uq_approvals_tool_idempotency_key", "approvals", ["tool", "idempotency_key"]
    )
