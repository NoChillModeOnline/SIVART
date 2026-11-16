"""integration accounts, calendars, calendar events, calendar syncs

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-16

Storage for the Phase 2 calendar integration (ADR 0006). A sync fetches events for one account and
stores them here; the GUI and skills read only these tables.

- Accounts never share rows: the event key is (account, calendar, provider event id), and an event
  references its calendar together with the calendar's account, so it cannot name another account's
  calendar. The same meeting in two accounts is two events.
- No token or credential is stored. `msal_account_id` is the identifier the token cache knows the
  account by.
- The application role may read and insert everywhere. It may update only what changes over time:
  an account's label, tenant kind and status; a calendar's name and enabled flag; an event's
  refreshable content and removed flag. Keys and created_at are fixed at insert.
- Nothing is deletable by the application role, and `calendar_syncs` is insert-only. Events that
  disappear at the provider, and the events of a disconnected account, are marked removed.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACCOUNT_STATUSES = (
    "'disconnected', 'connected', 'syncing', 'stale', 'rate_limited', 'expired', "
    "'consent_required', 'error'"
)
SYNC_OUTCOMES = "'ok', 'rate_limited', 'expired', 'consent_required', 'error'"
EVENT_COLUMNS = (
    "series_id, subject, location, organizer, attendees, all_day, starts_at, ends_at, "
    "start_date, end_date, time_zone, source_link, fetched_at, removed"
)


def upgrade() -> None:
    op.create_table(
        "integration_accounts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("tenant_kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("msal_account_id", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("provider", "msal_account_id", name="uq_integration_accounts_sign_in"),
        sa.CheckConstraint(
            "provider IN ('outlook', 'fake')", name="ck_integration_accounts_provider"
        ),
        sa.CheckConstraint(
            "tenant_kind IN ('work', 'school', 'personal', 'unknown')",
            name="ck_integration_accounts_tenant_kind",
        ),
        sa.CheckConstraint(
            f"status IN ({ACCOUNT_STATUSES})", name="ck_integration_accounts_status"
        ),
    )
    op.create_table(
        "calendars",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider_calendar_id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"], ["integration_accounts.id"], name="fk_calendars_account"
        ),
        sa.UniqueConstraint("account_id", "provider_calendar_id", name="uq_calendars_provider_id"),
        sa.UniqueConstraint("id", "account_id", name="uq_calendars_id_account"),
    )
    op.create_table(
        "calendar_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("calendar_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider_event_id", sa.Text(), nullable=False),
        sa.Column("series_id", sa.Text()),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("location", sa.Text()),
        sa.Column("organizer", sa.Text()),
        sa.Column("attendees", postgresql.JSONB(), nullable=False),
        sa.Column("all_day", sa.Boolean(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True)),
        sa.Column("ends_at", sa.DateTime(timezone=True)),
        sa.Column("start_date", sa.Date()),
        sa.Column("end_date", sa.Date()),
        sa.Column("time_zone", sa.Text()),
        sa.Column("source_link", sa.Text()),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("removed", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["calendar_id", "account_id"],
            ["calendars.id", "calendars.account_id"],
            name="fk_calendar_events_calendar_account",
        ),
        sa.UniqueConstraint(
            "account_id", "calendar_id", "provider_event_id", name="uq_calendar_events_key"
        ),
        sa.CheckConstraint(
            "(all_day AND start_date IS NOT NULL AND end_date IS NOT NULL "
            "AND end_date > start_date AND starts_at IS NULL AND ends_at IS NULL) "
            "OR (NOT all_day AND starts_at IS NOT NULL AND ends_at IS NOT NULL "
            "AND ends_at >= starts_at AND start_date IS NULL AND end_date IS NULL)",
            name="ck_calendar_events_shape",
        ),
    )
    op.create_index(
        "ix_calendar_events_account_starts_at", "calendar_events", ["account_id", "starts_at"]
    )
    op.create_table(
        "calendar_syncs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("fetched", sa.Integer(), nullable=False),
        sa.Column("retry_after_seconds", sa.Integer()),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"], ["integration_accounts.id"], name="fk_calendar_syncs_account"
        ),
        sa.CheckConstraint(f"outcome IN ({SYNC_OUTCOMES})", name="ck_calendar_syncs_outcome"),
        sa.CheckConstraint("fetched >= 0", name="ck_calendar_syncs_fetched"),
        sa.CheckConstraint("finished_at >= started_at", name="ck_calendar_syncs_order"),
        sa.CheckConstraint(
            "retry_after_seconds IS NULL "
            "OR (outcome = 'rate_limited' AND retry_after_seconds >= 0)",
            name="ck_calendar_syncs_retry_after",
        ),
    )
    op.create_index(
        "ix_calendar_syncs_account_started", "calendar_syncs", ["account_id", "started_at"]
    )

    op.execute(
        "GRANT SELECT, INSERT ON integration_accounts, calendars, calendar_events, "
        "calendar_syncs TO sivart_app"
    )
    op.execute(
        "GRANT UPDATE (label, tenant_kind, status, updated_at) ON integration_accounts "
        "TO sivart_app"
    )
    op.execute("GRANT UPDATE (name, enabled, updated_at) ON calendars TO sivart_app")
    op.execute(f"GRANT UPDATE ({EVENT_COLUMNS}) ON calendar_events TO sivart_app")


def downgrade() -> None:
    op.execute(
        "REVOKE ALL ON integration_accounts, calendars, calendar_events, calendar_syncs "
        "FROM sivart_app"
    )
    op.drop_index("ix_calendar_syncs_account_started", table_name="calendar_syncs")
    op.drop_table("calendar_syncs")
    op.drop_index("ix_calendar_events_account_starts_at", table_name="calendar_events")
    op.drop_table("calendar_events")
    op.drop_table("calendars")
    op.drop_table("integration_accounts")
