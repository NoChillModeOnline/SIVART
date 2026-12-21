"""work order type create_note

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-20

Widens `ck_work_orders_type` so a work order may be a `create_note` (ADR 0009): one `obsidian.write`
step that creates a note in the vault's Inbox folder. No table, column, trigger or grant changes, so
`sivart_app` gains no privilege. Downgrade restores the narrow check and fails while any
`create_note` order exists, which is the safe outcome: nothing is deleted.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_work_orders_type", "work_orders", type_="check")
    op.create_check_constraint(
        "ck_work_orders_type", "work_orders", "type IN ('create_task', 'create_note')"
    )


def downgrade() -> None:
    op.drop_constraint("ck_work_orders_type", "work_orders", type_="check")
    op.create_check_constraint("ck_work_orders_type", "work_orders", "type IN ('create_task')")
