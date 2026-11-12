"""signals, work orders, steps, events, receipts, verification results, fake_tasks

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-10

Storage for the Phase 1 work-order pipeline (signal -> work order -> gate -> executor -> receipt ->
independent verification), plus `fake_tasks`, the demo-only table behind the FAKE adapter.

The application role may read and insert everywhere, but:
- `work_orders` may only change its lifecycle columns (status, reason, approval_request_id,
  updated_at). Identity (signal, type, params, requester, created_at) is fixed at creation.
- The trigger also requires a passed verification row before `completed`, and lets
  `approval_request_id` change only from NULL.
- A trigger allows exactly the status transitions of packages/orchestrator/transitions.py, and
  only `captured` as the initial state, so a bug or a hand-written UPDATE cannot revive a
  finished work order. It does not force approval: the allowed (planned, ready) pair lets a
  direct UPDATE reach `ready`, and with an inserted passed verification, `completed`, with no
  side effect run. Running a tool still needs the ActionGate and Executor.
- `work_order_events` is append-only, enforced by triggers like `run_events`.
- Steps, receipts, verification results and signals are immutable; so is `fake_tasks`.
Nothing here is deletable by the application role.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES = (
    "'captured', 'planned', 'awaiting_approval', 'ready', 'running', 'verifying', 'completed', "
    "'blocked', 'denied', 'cancelled', 'failed', 'needs_reconciliation'"
)


def upgrade() -> None:
    op.create_table(
        "signals",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("dedupe_key", sa.Text(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("dedupe_key", name="uq_signals_dedupe_key"),
    )
    op.create_table(
        "work_orders",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("signal_id", postgresql.UUID(as_uuid=True)),
        sa.Column("type", sa.Text()),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("params", postgresql.JSONB(), nullable=False),
        sa.Column("requested_by", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text()),
        sa.Column("approval_request_id", postgresql.UUID(as_uuid=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["signal_id"], ["signals.id"], name="fk_work_orders_signal"),
        sa.UniqueConstraint("signal_id", name="uq_work_orders_signal_id"),
        sa.CheckConstraint(f"status IN ({STATUSES})", name="ck_work_orders_status"),
        sa.CheckConstraint("type IN ('create_task')", name="ck_work_orders_type"),
    )
    op.create_index("ix_work_orders_status_created_at", "work_orders", ["status", "created_at"])
    op.create_table(
        "work_order_steps",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("work_order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("arguments", postgresql.JSONB(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("verifier", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["work_order_id"], ["work_orders.id"], name="fk_work_order_steps_work_order"
        ),
        sa.UniqueConstraint("work_order_id", "seq", name="uq_work_order_steps_seq"),
    )
    op.create_table(
        "work_order_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("work_order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("from_status", sa.Text()),
        sa.Column("to_status", sa.Text()),
        sa.Column("reason", sa.Text()),
        sa.Column("detail", postgresql.JSONB(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["work_order_id"], ["work_orders.id"], name="fk_work_order_events_work_order"
        ),
        sa.UniqueConstraint("work_order_id", "seq", name="uq_work_order_events_seq"),
        sa.CheckConstraint(
            "kind IN ('status', 'action_completed', 'verification')",
            name="ck_work_order_events_kind",
        ),
    )
    op.create_table(
        "receipts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("work_order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("step_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("approval_request_id", postgresql.UUID(as_uuid=True)),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("adapter", sa.Text(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["work_order_id"], ["work_orders.id"], name="fk_receipts_work_order"
        ),
        sa.UniqueConstraint("work_order_id", "step_id", name="uq_receipts_step"),
        sa.CheckConstraint("source IN ('executor', 'reconciled')", name="ck_receipts_source"),
    )
    op.create_table(
        "verification_results",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("work_order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("verifier", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("evidence", postgresql.JSONB(), nullable=False),
        sa.ForeignKeyConstraint(
            ["work_order_id"], ["work_orders.id"], name="fk_verification_results_work_order"
        ),
        sa.CheckConstraint(
            "status IN ('passed', 'failed', 'inconclusive')",
            name="ck_verification_results_status",
        ),
    )
    op.create_index("ix_verification_results_work_order", "verification_results", ["work_order_id"])
    op.create_table(  # FAKE adapter storage: demo-only, for tests and the Phase 1 GUI
        "fake_tasks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("idempotency_key", name="uq_fake_tasks_idempotency_key"),
    )

    # The pairs below must equal packages/orchestrator/transitions.py. The integration test
    # `test_database_trigger_matches_the_transition_table` checks every status pair against it.
    op.execute(
        """
        CREATE FUNCTION work_orders_enforce_transitions() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.status <> 'captured' THEN
                    RAISE EXCEPTION 'work orders must be created as captured (got %)', NEW.status;
                END IF;
                RETURN NEW;
            END IF;
            IF OLD.approval_request_id IS NOT NULL
               AND NEW.approval_request_id IS DISTINCT FROM OLD.approval_request_id THEN
                RAISE EXCEPTION 'approval_request_id can only be set once';
            END IF;
            IF NEW.status = 'completed' AND NOT EXISTS (
                SELECT 1 FROM verification_results v
                WHERE v.work_order_id = NEW.id AND v.status = 'passed'
            ) THEN
                RAISE EXCEPTION 'a work order cannot complete without a passed verification';
            END IF;
            IF (OLD.status, NEW.status) IN (
                ('captured', 'planned'),
                ('captured', 'blocked'),
                ('captured', 'cancelled'),
                ('captured', 'failed'),
                ('planned', 'awaiting_approval'),
                ('planned', 'ready'),
                ('planned', 'blocked'),
                ('planned', 'denied'),
                ('planned', 'cancelled'),
                ('planned', 'failed'),
                ('awaiting_approval', 'ready'),
                ('awaiting_approval', 'denied'),
                ('awaiting_approval', 'cancelled'),
                ('awaiting_approval', 'failed'),
                ('awaiting_approval', 'needs_reconciliation'),
                ('ready', 'running'),
                ('ready', 'awaiting_approval'),
                ('ready', 'needs_reconciliation'),
                ('ready', 'denied'),
                ('ready', 'cancelled'),
                ('ready', 'failed'),
                ('running', 'verifying'),
                ('running', 'needs_reconciliation'),
                ('running', 'cancelled'),
                ('running', 'failed'),
                ('verifying', 'completed'),
                ('verifying', 'needs_reconciliation'),
                ('verifying', 'cancelled'),
                ('verifying', 'failed'),
                ('needs_reconciliation', 'verifying'),
                ('needs_reconciliation', 'failed'),
                ('blocked', 'cancelled')
            ) THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'illegal work order transition % -> %', OLD.status, NEW.status;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER work_orders_enforce_transitions
        BEFORE INSERT OR UPDATE ON work_orders
        FOR EACH ROW EXECUTE FUNCTION work_orders_enforce_transitions()
        """
    )
    op.execute(
        """
        CREATE FUNCTION work_order_events_reject_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'work_order_events is append-only (% not allowed)', TG_OP;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER work_order_events_no_row_mutation
        BEFORE UPDATE OR DELETE ON work_order_events
        FOR EACH ROW EXECUTE FUNCTION work_order_events_reject_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER work_order_events_no_truncate
        BEFORE TRUNCATE ON work_order_events
        FOR EACH STATEMENT EXECUTE FUNCTION work_order_events_reject_mutation()
        """
    )

    op.execute(
        "GRANT SELECT, INSERT ON signals, work_orders, work_order_steps, work_order_events, "
        "receipts, verification_results, fake_tasks TO sivart_app"
    )
    op.execute(
        "GRANT UPDATE (status, reason, approval_request_id, updated_at) ON work_orders "
        "TO sivart_app"
    )


def downgrade() -> None:
    op.execute(
        "REVOKE ALL ON signals, work_orders, work_order_steps, work_order_events, receipts, "
        "verification_results, fake_tasks FROM sivart_app"
    )
    op.execute("DROP TRIGGER work_order_events_no_truncate ON work_order_events")
    op.execute("DROP TRIGGER work_order_events_no_row_mutation ON work_order_events")
    op.execute("DROP FUNCTION work_order_events_reject_mutation()")
    op.execute("DROP TRIGGER work_orders_enforce_transitions ON work_orders")
    op.execute("DROP FUNCTION work_orders_enforce_transitions()")
    op.drop_table("fake_tasks")
    op.drop_index("ix_verification_results_work_order", table_name="verification_results")
    op.drop_table("verification_results")
    op.drop_table("receipts")
    op.drop_table("work_order_events")
    op.drop_table("work_order_steps")
    op.drop_index("ix_work_orders_status_created_at", table_name="work_orders")
    op.drop_table("work_orders")
    op.drop_table("signals")
