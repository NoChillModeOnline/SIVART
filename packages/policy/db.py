"""Table definitions for policy persistence. Schema changes go through Alembic migrations."""

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    Identity,
    Index,
    Table,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from packages.core.db import metadata
from packages.policy.approvals import DEAD_STATUSES, ApprovalStatus

# The role the application connects as. It is not the table owner; see migration 0002 for grants.
APP_ROLE = "sivart_app"

_STATUS_LIST = ", ".join(f"'{status.value}'" for status in ApprovalStatus)
LIVE_PREDICATE = "status NOT IN ({})".format(", ".join(f"'{s.value}'" for s in DEAD_STATUSES))

approvals_table = Table(
    "approvals",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("tool", Text, nullable=False),
    Column("fingerprint", Text, nullable=False),
    Column("idempotency_key", Text, nullable=False),
    Column("arguments_redacted", JSONB, nullable=False),
    Column("hidden_fields", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("requested_by", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("decided_at", DateTime(timezone=True)),
    Column("decided_by", Text),
    Column("sealed_arguments", Text),  # Fernet ciphertext of the original arguments, or NULL
    # One live request per (tool, key); expired and failed ones free the key (migration 0008).
    Index(
        "uq_approvals_tool_idempotency_key",
        "tool",
        "idempotency_key",
        unique=True,
        postgresql_where=text(LIVE_PREDICATE),
    ),
    CheckConstraint(f"status IN ({_STATUS_LIST})", name="ck_approvals_status"),
    Index("ix_approvals_status", "status"),
)

# Append-only: UPDATE, DELETE and TRUNCATE are rejected by database triggers (see migration 0001).
audit_log_table = Table(
    "audit_log",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("at", DateTime(timezone=True), nullable=False),
    Column("event_type", Text, nullable=False),
    Column("actor", Text, nullable=False),
    Column("tool", Text),
    Column("fingerprint", Text),
    Column("request_id", UUID(as_uuid=True)),
    Column("decision", Text),
    Column("reason", Text),
    Index("ix_audit_log_fingerprint", "fingerprint"),
    Index("ix_audit_log_request_id", "request_id"),
)
