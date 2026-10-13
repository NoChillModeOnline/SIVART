"""encrypted original arguments on approvals

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-12

Holds the Fernet-encrypted arguments of a call that is waiting for approval, so an approved
action can be executed later without anyone re-sending them. The application role may insert and
read this column (table-level grants from 0002) but has no UPDATE privilege on it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("approvals", sa.Column("sealed_arguments", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("approvals", "sealed_arguments")
