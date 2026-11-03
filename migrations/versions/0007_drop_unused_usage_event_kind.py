"""drop the unused 'usage' run event kind

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-02

Usage is stored on the run record; the service never writes a `usage` event. The check constraint
is replaced so the database allows exactly the kinds the code writes. Nothing wrote a usage event,
so no row is affected (run_events is append-only, so none could be removed here anyway).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = "'status', 'commentary', 'artifact', 'error'"
KINDS_WITH_USAGE = "'status', 'commentary', 'artifact', 'usage', 'error'"


def upgrade() -> None:
    op.drop_constraint("ck_run_events_kind", "run_events", type_="check")
    op.create_check_constraint("ck_run_events_kind", "run_events", f"kind IN ({KINDS})")


def downgrade() -> None:
    op.drop_constraint("ck_run_events_kind", "run_events", type_="check")
    op.create_check_constraint("ck_run_events_kind", "run_events", f"kind IN ({KINDS_WITH_USAGE})")
