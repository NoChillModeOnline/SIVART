"""Table definitions for work orders. Schema changes go through Alembic migrations (see 0011)."""

from sqlalchemy import (
    BigInteger,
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
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from packages.core.db import metadata
from packages.orchestrator.models import EventKind, WorkOrderStatus, WorkOrderType


def _in_list(values: type[WorkOrderStatus] | type[WorkOrderType] | type[EventKind]) -> str:
    return ", ".join(f"'{member.value}'" for member in values)


signals_table = Table(
    "signals",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("source", Text, nullable=False),
    Column("text", Text, nullable=False),
    Column("dedupe_key", Text, nullable=False),
    Column("received_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("dedupe_key", name="uq_signals_dedupe_key"),
)

# Identity columns are fixed at insert; sivart_app may update only the lifecycle columns.
work_orders_table = Table(
    "work_orders",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("signal_id", UUID(as_uuid=True), ForeignKey("signals.id", name="fk_work_orders_signal")),
    Column("type", Text),
    Column("status", Text, nullable=False),
    Column("params", JSONB, nullable=False),
    Column("requested_by", Text, nullable=False),
    Column("reason", Text),
    Column("approval_request_id", UUID(as_uuid=True)),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("signal_id", name="uq_work_orders_signal_id"),
    CheckConstraint(f"status IN ({_in_list(WorkOrderStatus)})", name="ck_work_orders_status"),
    CheckConstraint(f"type IN ({_in_list(WorkOrderType)})", name="ck_work_orders_type"),
    Index("ix_work_orders_status_created_at", "status", "created_at"),
)

work_order_steps_table = Table(
    "work_order_steps",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "work_order_id",
        UUID(as_uuid=True),
        ForeignKey("work_orders.id", name="fk_work_order_steps_work_order"),
        nullable=False,
    ),
    Column("seq", Integer, nullable=False),
    Column("tool", Text, nullable=False),
    Column("arguments", JSONB, nullable=False),
    Column("idempotency_key", Text, nullable=False),
    Column("verifier", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("work_order_id", "seq", name="uq_work_order_steps_seq"),
)

# Append-only: UPDATE, DELETE and TRUNCATE are rejected by database triggers (see migration 0011).
work_order_events_table = Table(
    "work_order_events",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column(
        "work_order_id",
        UUID(as_uuid=True),
        ForeignKey("work_orders.id", name="fk_work_order_events_work_order"),
        nullable=False,
    ),
    Column("seq", Integer, nullable=False),
    Column("kind", Text, nullable=False),
    Column("from_status", Text),
    Column("to_status", Text),
    Column("reason", Text),
    Column("detail", JSONB, nullable=False),
    Column("at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("work_order_id", "seq", name="uq_work_order_events_seq"),
    CheckConstraint(f"kind IN ({_in_list(EventKind)})", name="ck_work_order_events_kind"),
)

receipts_table = Table(
    "receipts",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "work_order_id",
        UUID(as_uuid=True),
        ForeignKey("work_orders.id", name="fk_receipts_work_order"),
        nullable=False,
    ),
    Column("step_id", UUID(as_uuid=True), nullable=False),
    Column("tool", Text, nullable=False),
    Column("idempotency_key", Text, nullable=False),
    Column("approval_request_id", UUID(as_uuid=True)),
    Column("source", Text, nullable=False),
    Column("adapter", Text, nullable=False),
    Column("recorded_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("work_order_id", "step_id", name="uq_receipts_step"),
    CheckConstraint("source IN ('executor', 'reconciled')", name="ck_receipts_source"),
)
