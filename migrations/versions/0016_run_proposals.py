"""run_proposals: tool calls a skill run parks for the owner (ADR 0009)

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-09

A sub-agent may propose an approval-gated tool call (today `obsidian.write`). The worker never
touches the approvals table: it writes a `held` proposal here, which the run releases to
`proposed` when its top-level run succeeds, or `withdrawn` when it fails. The owner API turns a
proposal into an ordinary approval request only when the owner approves it.

- sivart_app may read and insert, and update only `status`, `decided_at` and
  `approval_request_id`. It can delete nothing and never rewrite what was proposed.
- A trigger allows exactly the transitions of `packages.runs.proposals.TRANSITIONS`, only `held`
  on insert, and `approval_request_id` only once, from NULL, when the proposal is approved.
- The same trigger drops `sealed_arguments` (the Fernet ciphertext) on every closed status, like
  migration 0004 does for approvals.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES = "'held', 'proposed', 'approved', 'rejected', 'withdrawn', 'expired'"


def upgrade() -> None:
    op.create_table(
        "run_proposals",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("root_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("arguments_redacted", postgresql.JSONB(), nullable=False),
        sa.Column(
            "hidden_fields",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("sealed_arguments", sa.Text()),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("approval_request_id", postgresql.UUID(as_uuid=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["run_id"], ["runs.id"], name="fk_run_proposals_run_id"),
        sa.ForeignKeyConstraint(["root_run_id"], ["runs.id"], name="fk_run_proposals_root_run_id"),
        sa.ForeignKeyConstraint(
            ["approval_request_id"],
            ["approvals.id"],
            name="fk_run_proposals_approval_request_id",
        ),
        sa.UniqueConstraint(
            "tool", "idempotency_key", name="uq_run_proposals_tool_idempotency_key"
        ),
        sa.CheckConstraint(f"status IN ({STATUSES})", name="ck_run_proposals_status"),
    )
    op.create_index("ix_run_proposals_status_created_at", "run_proposals", ["status", "created_at"])
    op.create_index("ix_run_proposals_root_run_id", "run_proposals", ["root_run_id"])
    op.create_index("ix_run_proposals_run_id", "run_proposals", ["run_id"])

    # The pairs below must equal packages/runs/proposals.py TRANSITIONS. The integration test
    # `test_the_trigger_allows_exactly_the_transition_table` checks every status pair against it.
    op.execute(
        """
        CREATE FUNCTION run_proposals_enforce_transitions() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.status <> 'held' THEN
                    RAISE EXCEPTION 'proposals must be created held (got %)', NEW.status;
                END IF;
                IF NEW.approval_request_id IS NOT NULL THEN
                    RAISE EXCEPTION 'a new proposal has no approval request';
                END IF;
                RETURN NEW;
            END IF;
            IF NEW.approval_request_id IS DISTINCT FROM OLD.approval_request_id
               AND (OLD.approval_request_id IS NOT NULL OR NEW.status <> 'approved') THEN
                RAISE EXCEPTION 'approval_request_id is set once, when a proposal is approved';
            END IF;
            IF NEW.status NOT IN ('held', 'proposed') THEN
                NEW.sealed_arguments := NULL;
            END IF;
            IF NEW.status = OLD.status AND OLD.status IN ('held', 'proposed') THEN
                RETURN NEW;  -- a closed proposal is never rewritten in place
            END IF;
            IF (OLD.status, NEW.status) IN (
                ('held', 'proposed'),
                ('held', 'withdrawn'),
                ('held', 'expired'),
                ('proposed', 'approved'),
                ('proposed', 'rejected'),
                ('proposed', 'expired')
            ) THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'illegal proposal transition % -> %', OLD.status, NEW.status;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER run_proposals_enforce_transitions
        BEFORE INSERT OR UPDATE ON run_proposals
        FOR EACH ROW EXECUTE FUNCTION run_proposals_enforce_transitions()
        """
    )
    op.execute("GRANT SELECT, INSERT ON run_proposals TO sivart_app")
    op.execute(
        "GRANT UPDATE (status, decided_at, approval_request_id) ON run_proposals TO sivart_app"
    )


def downgrade() -> None:
    op.execute("REVOKE ALL ON run_proposals FROM sivart_app")
    op.execute("DROP TRIGGER run_proposals_enforce_transitions ON run_proposals")
    op.execute("DROP FUNCTION run_proposals_enforce_transitions()")
    op.drop_table("run_proposals")
