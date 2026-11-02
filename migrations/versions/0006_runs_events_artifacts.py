"""runs, run_events, artifacts

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-02

Storage for skill runs. The application role may read and insert everywhere, but:
- `runs` can only change its lifecycle columns. Identity (skill, version, manifest hash, input,
  requester, created_at) is fixed at creation, so a run cannot be rewritten to look approved.
- `run_events` is append-only, enforced by triggers like `audit_log`.
- `artifacts` rows are immutable; the files they point at are hashed.
Nothing here is deletable by the application role.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RUN_STATUSES = (
    "'queued', 'running', 'awaiting_approval', 'succeeded', 'failed', 'cancelling', 'cancelled'"
)
EVENT_KINDS = "'status', 'commentary', 'artifact', 'usage', 'error'"
EVENT_SOURCES = "'system', 'model'"


def upgrade() -> None:
    op.create_table(
        "runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("skill_id", sa.Text(), nullable=False),
        sa.Column("skill_version", sa.Text(), nullable=False),
        sa.Column("manifest_hash", sa.Text(), nullable=False),
        sa.Column("input", postgresql.JSONB(), nullable=False),
        sa.Column("requested_by", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("provider", sa.Text()),
        sa.Column("model", sa.Text()),
        sa.Column("routing_reason", sa.Text()),
        sa.Column("usage", postgresql.JSONB()),
        sa.Column("error_type", sa.Text()),
        sa.Column(
            "cancel_requested", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(f"status IN ({RUN_STATUSES})", name="ck_runs_status"),
    )
    op.create_index("ix_runs_status_created_at", "runs", ["status", "created_at"])

    op.create_table(
        "run_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("run_id", postgresql.UUID(as_uuid=True)),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["runs.id"], name="fk_run_events_run_id"),
        sa.UniqueConstraint("run_id", "seq", name="uq_run_events_run_id_seq"),
        sa.CheckConstraint(f"kind IN ({EVENT_KINDS})", name="ck_run_events_kind"),
        sa.CheckConstraint(f"source IN ({EVENT_SOURCES})", name="ck_run_events_source"),
    )

    op.create_table(
        "artifacts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("run_id", postgresql.UUID(as_uuid=True)),
        sa.Column("relpath", sa.Text(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("media_type", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["runs.id"], name="fk_artifacts_run_id"),
        sa.UniqueConstraint("run_id", "relpath", name="uq_artifacts_run_id_relpath"),
    )

    op.execute(
        """
        CREATE FUNCTION run_events_reject_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'run_events is append-only (% not allowed)', TG_OP;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER run_events_no_row_mutation
        BEFORE UPDATE OR DELETE ON run_events
        FOR EACH ROW EXECUTE FUNCTION run_events_reject_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER run_events_no_truncate
        BEFORE TRUNCATE ON run_events
        FOR EACH STATEMENT EXECUTE FUNCTION run_events_reject_mutation()
        """
    )

    op.execute("GRANT SELECT, INSERT ON runs, run_events, artifacts TO sivart_app")
    op.execute(
        "GRANT UPDATE (status, provider, model, routing_reason, usage, error_type, "
        "cancel_requested, started_at, finished_at) ON runs TO sivart_app"
    )


def downgrade() -> None:
    op.execute("REVOKE ALL ON runs, run_events, artifacts FROM sivart_app")
    op.execute("DROP TRIGGER run_events_no_truncate ON run_events")
    op.execute("DROP TRIGGER run_events_no_row_mutation ON run_events")
    op.execute("DROP FUNCTION run_events_reject_mutation()")
    op.drop_table("artifacts")
    op.drop_table("run_events")
    op.drop_index("ix_runs_status_created_at", table_name="runs")
    op.drop_table("runs")
