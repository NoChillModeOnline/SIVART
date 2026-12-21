"""Table definitions for runs. Schema changes go through Alembic migrations (see 0006)."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from packages.core.db import metadata
from packages.runs.models import EventKind, EventSource, RunStatus
from packages.runs.proposals import ProposalStatus


def _in_list(values: type[RunStatus] | type[EventKind] | type[EventSource]) -> str:
    return ", ".join(f"'{member.value}'" for member in values)


runs_table = Table(
    "runs",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("skill_id", Text, nullable=False),
    Column("skill_version", Text, nullable=False),
    Column("manifest_hash", Text, nullable=False),
    Column("input", JSONB, nullable=False),
    Column("requested_by", Text, nullable=False),
    # The run that started this one as a sub-agent. Fixed at insert: sivart_app has no UPDATE on it.
    Column(
        "parent_run_id", UUID(as_uuid=True), ForeignKey("runs.id", name="fk_runs_parent_run_id")
    ),
    Column("status", Text, nullable=False),
    Column("provider", Text),
    Column("model", Text),
    Column("routing_reason", Text),
    Column("usage", JSONB),
    Column("error_type", Text),
    Column("cancel_requested", Boolean, nullable=False, server_default=text("false")),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("started_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)),
    CheckConstraint(f"status IN ({_in_list(RunStatus)})", name="ck_runs_status"),
    Index("ix_runs_status_created_at", "status", "created_at"),
    Index("ix_runs_parent_run_id", "parent_run_id"),
)

# Append-only: UPDATE, DELETE and TRUNCATE are rejected by database triggers (see migration 0006).
run_events_table = Table(
    "run_events",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column(
        "run_id",
        UUID(as_uuid=True),
        ForeignKey("runs.id", name="fk_run_events_run_id"),
        nullable=False,
    ),
    Column("seq", Integer, nullable=False),
    Column("kind", Text, nullable=False),
    Column("source", Text, nullable=False),
    Column("payload", JSONB, nullable=False),
    Column("at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("run_id", "seq", name="uq_run_events_run_id_seq"),
    CheckConstraint(f"kind IN ({_in_list(EventKind)})", name="ck_run_events_kind"),
    CheckConstraint(f"source IN ({_in_list(EventSource)})", name="ck_run_events_source"),
)

artifacts_table = Table(
    "artifacts",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "run_id",
        UUID(as_uuid=True),
        ForeignKey("runs.id", name="fk_artifacts_run_id"),
        nullable=False,
    ),
    Column("relpath", Text, nullable=False),
    Column("sha256", Text, nullable=False),
    Column("media_type", Text, nullable=False),
    Column("size_bytes", BigInteger, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("run_id", "relpath", name="uq_artifacts_run_id_relpath"),
)

_PROPOSAL_STATUSES = ", ".join(f"'{s.value}'" for s in ProposalStatus)

# Tool calls runs parked for the owner (ADR 0009, migration 0016). sivart_app may change only the
# lifecycle columns; a trigger enforces the transitions and drops the ciphertext once closed.
run_proposals_table = Table(
    "run_proposals",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "run_id",
        UUID(as_uuid=True),
        ForeignKey("runs.id", name="fk_run_proposals_run_id"),
        nullable=False,
    ),
    Column(
        "root_run_id",
        UUID(as_uuid=True),
        ForeignKey("runs.id", name="fk_run_proposals_root_run_id"),
        nullable=False,
    ),
    Column("tool", Text, nullable=False),
    Column("fingerprint", Text, nullable=False),
    Column("idempotency_key", Text, nullable=False),
    Column("arguments_redacted", JSONB, nullable=False),
    Column("hidden_fields", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("sealed_arguments", Text),  # Fernet ciphertext while open, then NULL
    Column("status", Text, nullable=False),
    Column(
        "approval_request_id",
        UUID(as_uuid=True),
        ForeignKey("approvals.id", name="fk_run_proposals_approval_request_id"),
    ),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("decided_at", DateTime(timezone=True)),
    UniqueConstraint("tool", "idempotency_key", name="uq_run_proposals_tool_idempotency_key"),
    CheckConstraint(f"status IN ({_PROPOSAL_STATUSES})", name="ck_run_proposals_status"),
    Index("ix_run_proposals_status_created_at", "status", "created_at"),
    Index("ix_run_proposals_root_run_id", "root_run_id"),
    Index("ix_run_proposals_run_id", "run_id"),
)
