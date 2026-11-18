"""Allow Google and local iCloud calendar accounts.

Revision ID: 0014
Revises: 0013
"""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

_TABLE = "integration_accounts"
_CONSTRAINT = "ck_integration_accounts_provider"


def upgrade() -> None:
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(
        _CONSTRAINT, _TABLE, "provider IN ('outlook', 'fake', 'icloud', 'google')"
    )


def downgrade() -> None:
    # Refuse downgrade while new provider rows exist. Keep retained event data intact.
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(_CONSTRAINT, _TABLE, "provider IN ('outlook', 'fake')")
