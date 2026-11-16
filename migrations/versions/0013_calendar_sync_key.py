"""calendar_syncs.idempotency_key: one recorded sync per request

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-16

A calendar sync runs through the gate and executor (ADR 0006, Phase 2 slice 5). The gate mints a
fresh action every time an allowed call is submitted, so "a sync runs once per request" cannot rest
on the executor's replay guard. The handler instead looks up the request's idempotency key here
before it does any work, and the unique constraint is the backstop if two requests with one key
race.

The column is nullable: rows recorded without a request (`record_sync`, slice 3) have no key, and
PostgreSQL allows many NULLs under a unique constraint. `calendar_syncs` stays insert-only for the
application role; the table-level INSERT grant from 0012 already covers the new column, so no grant
changes here.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("calendar_syncs", sa.Column("idempotency_key", sa.Text()))
    op.create_unique_constraint("uq_calendar_syncs_key", "calendar_syncs", ["idempotency_key"])


def downgrade() -> None:
    op.drop_constraint("uq_calendar_syncs_key", "calendar_syncs", type_="unique")
    op.drop_column("calendar_syncs", "idempotency_key")
