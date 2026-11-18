"""Table definitions for the calendar integration. Schema changes go through Alembic (see 0012).

Nothing here is deletable by the application role: removed events are flagged, and a disconnected
account keeps its rows. Tokens are never stored in any of these tables.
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
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from packages.core.db import metadata
from packages.integrations.outlook.models import AccountStatus, SyncOutcome


def _in_list(values: type[AccountStatus] | type[SyncOutcome]) -> str:
    return ", ".join(f"'{member.value}'" for member in values)


# Identity (provider, msal_account_id, created_at) is fixed at insert; sivart_app may update only
# the label, tenant kind, status and updated_at.
integration_accounts_table = Table(
    "integration_accounts",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("provider", Text, nullable=False),
    Column("label", Text, nullable=False),
    Column("tenant_kind", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("msal_account_id", Text),  # MSAL's account identifier, not a credential
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("provider", "msal_account_id", name="uq_integration_accounts_sign_in"),
    CheckConstraint(
        "provider IN ('outlook', 'fake', 'icloud', 'google')",
        name="ck_integration_accounts_provider",
    ),
    CheckConstraint(
        "tenant_kind IN ('work', 'school', 'personal', 'unknown')",
        name="ck_integration_accounts_tenant_kind",
    ),
    CheckConstraint(
        f"status IN ({_in_list(AccountStatus)})", name="ck_integration_accounts_status"
    ),
)

# sivart_app may update only name, enabled and updated_at.
calendars_table = Table(
    "calendars",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "account_id",
        UUID(as_uuid=True),
        ForeignKey("integration_accounts.id", name="fk_calendars_account"),
        nullable=False,
    ),
    Column("provider_calendar_id", Text, nullable=False),
    Column("name", Text, nullable=False),
    Column("enabled", Boolean, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("account_id", "provider_calendar_id", name="uq_calendars_provider_id"),
    # Lets an event reference (calendar, account) together, so it cannot name another account's
    # calendar.
    UniqueConstraint("id", "account_id", name="uq_calendars_id_account"),
)

# The key (account, calendar, provider event id) is fixed at insert; every other column is
# refreshed by a sync. Text columns hold provider-supplied text and are read back as
# UntrustedText.
calendar_events_table = Table(
    "calendar_events",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("account_id", UUID(as_uuid=True), nullable=False),
    Column("calendar_id", UUID(as_uuid=True), nullable=False),
    Column("provider_event_id", Text, nullable=False),
    Column("series_id", Text),
    Column("subject", Text, nullable=False),
    Column("location", Text),
    Column("organizer", Text),
    Column("attendees", JSONB, nullable=False),
    Column("all_day", Boolean, nullable=False),
    Column("starts_at", DateTime(timezone=True)),
    Column("ends_at", DateTime(timezone=True)),
    Column("start_date", Date),
    Column("end_date", Date),
    Column("time_zone", Text),
    Column("source_link", Text),
    Column("fetched_at", DateTime(timezone=True), nullable=False),
    Column("removed", Boolean, nullable=False),
    ForeignKeyConstraint(
        ["calendar_id", "account_id"],
        ["calendars.id", "calendars.account_id"],
        name="fk_calendar_events_calendar_account",
    ),
    UniqueConstraint(
        "account_id", "calendar_id", "provider_event_id", name="uq_calendar_events_key"
    ),
    CheckConstraint(
        "(all_day AND start_date IS NOT NULL AND end_date IS NOT NULL AND end_date > start_date "
        "AND starts_at IS NULL AND ends_at IS NULL) "
        "OR (NOT all_day AND starts_at IS NOT NULL AND ends_at IS NOT NULL "
        "AND ends_at >= starts_at AND start_date IS NULL AND end_date IS NULL)",
        name="ck_calendar_events_shape",
    ),
    Index("ix_calendar_events_account_starts_at", "account_id", "starts_at"),
)

# Insert-only for sivart_app: a recorded sync is never rewritten, and the GUI's "last synced"
# line is read from the latest row. Outcome codes only, never upstream error text.
calendar_syncs_table = Table(
    "calendar_syncs",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column(
        "account_id",
        UUID(as_uuid=True),
        ForeignKey("integration_accounts.id", name="fk_calendar_syncs_account"),
        nullable=False,
    ),
    Column("outcome", Text, nullable=False),
    Column("fetched", Integer, nullable=False),
    Column("retry_after_seconds", Integer),
    Column("started_at", DateTime(timezone=True), nullable=False),
    Column("finished_at", DateTime(timezone=True), nullable=False),
    # The request's idempotency key: one recorded sync per key, so a replayed request is answered
    # from the row instead of running again. NULL for rows recorded without a request (slice 3).
    Column("idempotency_key", Text),
    UniqueConstraint("idempotency_key", name="uq_calendar_syncs_key"),
    CheckConstraint(f"outcome IN ({_in_list(SyncOutcome)})", name="ck_calendar_syncs_outcome"),
    CheckConstraint("fetched >= 0", name="ck_calendar_syncs_fetched"),
    CheckConstraint("finished_at >= started_at", name="ck_calendar_syncs_order"),
    CheckConstraint(
        "retry_after_seconds IS NULL OR (outcome = 'rate_limited' AND retry_after_seconds >= 0)",
        name="ck_calendar_syncs_retry_after",
    ),
    Index("ix_calendar_syncs_account_started", "account_id", "started_at"),
)
