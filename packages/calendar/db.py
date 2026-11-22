"""Tables for the unified calendar (migration 0015). Schema changes go through Alembic.

The application role (`sivart_app`) can delete nothing here: a disconnected connection keeps its
row, an event gone from a month is flagged `removed`, and the fetch log is insert-only. Tokens are
never stored in any of these tables.
"""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Table,
    Text,
    UniqueConstraint,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from packages.calendar.models import ConnectionStatus, FetchOutcome
from packages.core.db import metadata


def in_list(values: type[ConnectionStatus] | type[FetchOutcome]) -> str:
    return ", ".join(f"'{member.value}'" for member in values)


PROVIDERS = "'outlook', 'google', 'icloud', 'demo'"
MONTH_PATTERN = "^[0-9]{4}-[0-9]{2}$"

# (provider, subject) is the account's identity and is fixed at insert. sivart_app may update only
# the label, email, status and updated_at.
calendar_connections_table = Table(
    "calendar_connections",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("provider", Text, nullable=False),
    Column("subject", Text, nullable=False),  # the provider's stable account id; not a credential
    Column("label", Text, nullable=False),
    Column("kind", Text, nullable=False),
    Column("email", Text),
    Column("status", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("provider", "subject", name="uq_calendar_connections_subject"),
    CheckConstraint(f"provider IN ({PROVIDERS})", name="ck_calendar_connections_provider"),
    CheckConstraint(
        "kind IN ('work', 'school', 'personal', 'unknown')", name="ck_calendar_connections_kind"
    ),
    CheckConstraint(
        f"status IN ({in_list(ConnectionStatus)})", name="ck_calendar_connections_status"
    ),
)

# sivart_app may update only name, is_default, enabled and updated_at.
calendar_sources_table = Table(
    "calendar_sources",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "connection_id",
        UUID(as_uuid=True),
        ForeignKey("calendar_connections.id", name="fk_calendar_sources_connection"),
        nullable=False,
    ),
    Column("provider_calendar_id", Text, nullable=False),
    Column("name", Text, nullable=False),
    Column("is_default", Boolean, nullable=False),
    Column("enabled", Boolean, nullable=False),
    # False once the provider's listing no longer has it (removed or unshared upstream).
    Column("available", Boolean, nullable=False, server_default=true()),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint(
        "connection_id", "provider_calendar_id", name="uq_calendar_sources_provider_id"
    ),
    # Lets an event reference (source, connection) together, so it cannot name another
    # connection's calendar.
    UniqueConstraint("id", "connection_id", name="uq_calendar_sources_id_connection"),
)

# One row per event per fetched month. The key (connection, calendar, month, provider event id) is
# fixed at insert; every other column is refreshed by the next fetch of that month. Text columns
# hold provider text and are read back as UntrustedText.
calendar_month_events_table = Table(
    "calendar_month_events",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("connection_id", UUID(as_uuid=True), nullable=False),
    Column("calendar_id", UUID(as_uuid=True), nullable=False),
    Column("month", Text, nullable=False),
    Column("provider_event_id", Text, nullable=False),
    Column("series_id", Text),
    Column("title", Text, nullable=False),
    Column("location", Text),
    Column("organizer", Text),
    Column("attendees", JSONB, nullable=False),
    Column("all_day", Boolean, nullable=False),
    Column("starts_at", DateTime(timezone=True)),
    Column("ends_at", DateTime(timezone=True)),
    Column("start_date", Date),
    Column("end_date", Date),
    Column("time_zone", Text),
    Column("web_link", Text),
    Column("meeting_link", Text),
    Column("removed", Boolean, nullable=False),
    ForeignKeyConstraint(
        ["calendar_id", "connection_id"],
        ["calendar_sources.id", "calendar_sources.connection_id"],
        name="fk_calendar_month_events_source",
    ),
    UniqueConstraint(
        "connection_id",
        "calendar_id",
        "month",
        "provider_event_id",
        name="uq_calendar_month_events_key",
    ),
    CheckConstraint(f"month ~ '{MONTH_PATTERN}'", name="ck_calendar_month_events_month"),
    CheckConstraint(
        "(all_day AND start_date IS NOT NULL AND end_date IS NOT NULL AND end_date > start_date "
        "AND starts_at IS NULL AND ends_at IS NULL) "
        "OR (NOT all_day AND starts_at IS NOT NULL AND ends_at IS NOT NULL "
        "AND ends_at >= starts_at AND start_date IS NULL AND end_date IS NULL)",
        name="ck_calendar_month_events_shape",
    ),
    CheckConstraint(
        "(web_link IS NULL OR web_link LIKE 'https://%') "
        "AND (meeting_link IS NULL OR meeting_link LIKE 'https://%')",
        name="ck_calendar_month_events_links",
    ),
    Index("ix_calendar_month_events_connection_month", "connection_id", "month"),
)

# Insert-only for sivart_app. One row per fetch request (its idempotency key), so a replayed
# request is answered from the row instead of running again. Outcome codes only, never text.
calendar_month_fetches_table = Table(
    "calendar_month_fetches",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column(
        "connection_id",
        UUID(as_uuid=True),
        ForeignKey("calendar_connections.id", name="fk_calendar_month_fetches_connection"),
        nullable=False,
    ),
    Column("month", Text, nullable=False),
    Column("outcome", Text, nullable=False),
    Column("fetched", Integer, nullable=False),
    Column("retry_after_seconds", Integer),
    Column("started_at", DateTime(timezone=True), nullable=False),
    Column("finished_at", DateTime(timezone=True), nullable=False),
    Column("idempotency_key", Text, nullable=False),
    UniqueConstraint("idempotency_key", name="uq_calendar_month_fetches_key"),
    CheckConstraint(f"month ~ '{MONTH_PATTERN}'", name="ck_calendar_month_fetches_month"),
    CheckConstraint(
        f"outcome IN ({in_list(FetchOutcome)})", name="ck_calendar_month_fetches_outcome"
    ),
    CheckConstraint("fetched >= 0", name="ck_calendar_month_fetches_fetched"),
    CheckConstraint("finished_at >= started_at", name="ck_calendar_month_fetches_order"),
    CheckConstraint(
        "retry_after_seconds IS NULL OR (outcome = 'rate_limited' AND retry_after_seconds >= 0)",
        name="ck_calendar_month_fetches_retry_after",
    ),
    Index(
        "ix_calendar_month_fetches_connection_month",
        "connection_id",
        "month",
        "finished_at",
    ),
)
