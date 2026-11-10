"""Table definition for verification results. Schema changes go through Alembic (see 0011)."""

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Table,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from packages.core.db import metadata
from packages.verification.models import VerificationStatus

_STATUSES = ", ".join(f"'{s.value}'" for s in VerificationStatus)

# Insert-only for sivart_app: a recorded verdict is never rewritten.
verification_results_table = Table(
    "verification_results",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column(
        "work_order_id",
        UUID(as_uuid=True),
        ForeignKey("work_orders.id", name="fk_verification_results_work_order"),
        nullable=False,
    ),
    Column("verifier", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("reason", Text, nullable=False),
    Column("checked_at", DateTime(timezone=True), nullable=False),
    Column("evidence", JSONB, nullable=False),
    CheckConstraint(f"status IN ({_STATUSES})", name="ck_verification_results_status"),
    Index("ix_verification_results_work_order", "work_order_id"),
)
