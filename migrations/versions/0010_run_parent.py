"""runs.parent_run_id: the run that started a sub-agent

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-05

A skill may start specialist skills as child runs. The child names its parent so the GUI can group
them and cancel/recovery can reason about them. The parent is part of the run's identity, so
`sivart_app` gets no UPDATE on the column (the existing column-level UPDATE grant does not include
it); the table-level SELECT and INSERT grants already cover it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("parent_run_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_runs_parent_run_id", "runs", "runs", ["parent_run_id"], ["id"])
    op.create_index("ix_runs_parent_run_id", "runs", ["parent_run_id"])


def downgrade() -> None:
    op.drop_index("ix_runs_parent_run_id", table_name="runs")
    op.drop_constraint("fk_runs_parent_run_id", "runs", type_="foreignkey")
    op.drop_column("runs", "parent_run_id")
