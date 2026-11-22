"""unified calendar: connections, sources, month events, month fetches

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-21

Replaces the Phase 2 calendar tables (ADR 0007). Events are now fetched per calendar month on
demand, through `calendar.fetch_month`, instead of a fixed sync window.

- `calendar_connections`: one row per provider account, identified by (provider, subject), where
  subject is the provider's stable account id (MSAL's home account id for Outlook; an id derived
  from Google's `sub`). `email` is what the provider confirmed at sign-in, for display and as a
  sign-in hint only. No token or credential is stored.
- `calendar_sources`: a connection's calendars, with the owner's enabled choice.
- `calendar_month_events`: one row per event per fetched month; refreshing a month flags events
  that disappeared `removed`.
- `calendar_month_fetches`: insert-only log of fetch outcomes (codes and counts) by request key.

Existing accounts and calendars are carried over with their ids, so tokens already in the
encrypted caches (keyed by MSAL home account id or connection id) keep working; events are not
carried over, because the first view of a month fetches it. Shared-mailbox calendars are not
carried over (their id format changed); the next fetch lists them again, off by default.

sivart_app may read and insert everywhere and update only what changes over time. It can delete
nothing. Downgrade is refused: the old tables' event history is not reconstructable.
"""

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES = (
    "'connected', 'reconnect_required', 'consent_required', 'rate_limited', 'unavailable', "
    "'disconnected'"
)
OUTCOMES = "'ok', 'rate_limited', 'reconnect_required', 'consent_required', 'unavailable'"
PROVIDERS = "'outlook', 'google', 'icloud', 'demo'"
MONTH = "^[0-9]{4}-[0-9]{2}$"
EVENT_COLUMNS = (
    "series_id, title, location, organizer, attendees, all_day, starts_at, ends_at, "
    "start_date, end_date, time_zone, web_link, meeting_link, removed"
)


def _timestamps() -> list[sa.Column[datetime]]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "calendar_connections",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        *_timestamps(),
        sa.UniqueConstraint("provider", "subject", name="uq_calendar_connections_subject"),
        sa.CheckConstraint(f"provider IN ({PROVIDERS})", name="ck_calendar_connections_provider"),
        sa.CheckConstraint(
            "kind IN ('work', 'school', 'personal', 'unknown')",
            name="ck_calendar_connections_kind",
        ),
        sa.CheckConstraint(f"status IN ({STATUSES})", name="ck_calendar_connections_status"),
    )
    op.create_table(
        "calendar_sources",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "connection_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("calendar_connections.id", name="fk_calendar_sources_connection"),
            nullable=False,
        ),
        sa.Column("provider_calendar_id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("available", sa.Boolean(), nullable=False, server_default=sa.true()),
        *_timestamps(),
        sa.UniqueConstraint(
            "connection_id", "provider_calendar_id", name="uq_calendar_sources_provider_id"
        ),
        sa.UniqueConstraint("id", "connection_id", name="uq_calendar_sources_id_connection"),
    )
    op.create_table(
        "calendar_month_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("connection_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("calendar_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("month", sa.Text(), nullable=False),
        sa.Column("provider_event_id", sa.Text(), nullable=False),
        sa.Column("series_id", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("location", sa.Text(), nullable=True),
        sa.Column("organizer", sa.Text(), nullable=True),
        sa.Column("attendees", postgresql.JSONB(), nullable=False),
        sa.Column("all_day", sa.Boolean(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("start_date", sa.Date(), nullable=True),
        sa.Column("end_date", sa.Date(), nullable=True),
        sa.Column("time_zone", sa.Text(), nullable=True),
        sa.Column("web_link", sa.Text(), nullable=True),
        sa.Column("meeting_link", sa.Text(), nullable=True),
        sa.Column("removed", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["calendar_id", "connection_id"],
            ["calendar_sources.id", "calendar_sources.connection_id"],
            name="fk_calendar_month_events_source",
        ),
        sa.UniqueConstraint(
            "connection_id",
            "calendar_id",
            "month",
            "provider_event_id",
            name="uq_calendar_month_events_key",
        ),
        sa.CheckConstraint(f"month ~ '{MONTH}'", name="ck_calendar_month_events_month"),
        sa.CheckConstraint(
            "(all_day AND start_date IS NOT NULL AND end_date IS NOT NULL "
            "AND end_date > start_date AND starts_at IS NULL AND ends_at IS NULL) "
            "OR (NOT all_day AND starts_at IS NOT NULL AND ends_at IS NOT NULL "
            "AND ends_at >= starts_at AND start_date IS NULL AND end_date IS NULL)",
            name="ck_calendar_month_events_shape",
        ),
        sa.CheckConstraint(
            "(web_link IS NULL OR web_link LIKE 'https://%') "
            "AND (meeting_link IS NULL OR meeting_link LIKE 'https://%')",
            name="ck_calendar_month_events_links",
        ),
    )
    op.create_index(
        "ix_calendar_month_events_connection_month",
        "calendar_month_events",
        ["connection_id", "month"],
    )
    op.create_table(
        "calendar_month_fetches",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column(
            "connection_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("calendar_connections.id", name="fk_calendar_month_fetches_connection"),
            nullable=False,
        ),
        sa.Column("month", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("fetched", sa.Integer(), nullable=False),
        sa.Column("retry_after_seconds", sa.Integer(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.UniqueConstraint("idempotency_key", name="uq_calendar_month_fetches_key"),
        sa.CheckConstraint(f"month ~ '{MONTH}'", name="ck_calendar_month_fetches_month"),
        sa.CheckConstraint(f"outcome IN ({OUTCOMES})", name="ck_calendar_month_fetches_outcome"),
        sa.CheckConstraint("fetched >= 0", name="ck_calendar_month_fetches_fetched"),
        sa.CheckConstraint("finished_at >= started_at", name="ck_calendar_month_fetches_order"),
        sa.CheckConstraint(
            "retry_after_seconds IS NULL "
            "OR (outcome = 'rate_limited' AND retry_after_seconds >= 0)",
            name="ck_calendar_month_fetches_retry_after",
        ),
    )
    op.create_index(
        "ix_calendar_month_fetches_connection_month",
        "calendar_month_fetches",
        ["connection_id", "month", "finished_at"],
    )

    # Carry accounts and calendars over with their ids (see the module docstring).
    op.execute(
        "INSERT INTO calendar_connections "
        "(id, provider, subject, label, kind, email, status, created_at, updated_at) "
        "SELECT id, CASE provider WHEN 'fake' THEN 'demo' ELSE provider END, "
        "COALESCE(msal_account_id, id::text), label, tenant_kind, NULL, "
        "CASE status WHEN 'disconnected' THEN 'disconnected' "
        "WHEN 'expired' THEN 'reconnect_required' WHEN 'consent_required' THEN 'consent_required' "
        "WHEN 'rate_limited' THEN 'rate_limited' WHEN 'error' THEN 'unavailable' "
        "ELSE 'connected' END, created_at, updated_at FROM integration_accounts"
    )
    op.execute(
        "INSERT INTO calendar_sources "
        "(id, connection_id, provider_calendar_id, name, is_default, enabled, created_at, "
        "updated_at) "
        "SELECT id, account_id, provider_calendar_id, name, false, enabled, created_at, "
        "updated_at FROM calendars WHERE provider_calendar_id NOT LIKE 'shared:%'"
    )
    op.execute("DROP TABLE calendar_events")
    op.execute("DROP TABLE calendar_syncs")
    op.execute("DROP TABLE calendars")
    op.execute("DROP TABLE integration_accounts")

    op.execute(
        "GRANT SELECT, INSERT ON calendar_connections, calendar_sources, calendar_month_events, "
        "calendar_month_fetches TO sivart_app"
    )
    op.execute(
        "GRANT UPDATE (label, email, status, updated_at) ON calendar_connections TO sivart_app"
    )
    op.execute(
        "GRANT UPDATE (name, is_default, enabled, available, updated_at) "
        "ON calendar_sources TO sivart_app"
    )
    op.execute(f"GRANT UPDATE ({EVENT_COLUMNS}) ON calendar_month_events TO sivart_app")


def downgrade() -> None:
    raise RuntimeError(
        "0015 cannot be downgraded: the Phase 2 calendar tables were replaced. Restore a backup "
        "taken before the upgrade instead (docs/recovery-runbook.md)."
    )
