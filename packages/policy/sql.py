"""Postgres-backed ApprovalStore and AuditLog. Each call runs in its own short transaction."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from packages.policy.approvals import ApprovalRequest, ApprovalStatus
from packages.policy.db import LIVE_PREDICATE, approvals_table, audit_log_table
from packages.policy.models import AuditEvent


def _row_values(request: ApprovalRequest) -> dict[str, Any]:
    values = request.model_dump(mode="python")
    values["status"] = request.status.value
    values["hidden_fields"] = list(request.hidden_fields)
    values["sealed_arguments"] = request.sealed_arguments  # excluded from model_dump by design
    return values


class SqlApprovalStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def add(self, request: ApprovalRequest) -> bool:
        statement = (
            pg_insert(approvals_table)
            .values(**_row_values(request))
            .on_conflict_do_nothing(
                index_elements=["tool", "idempotency_key"], index_where=text(LIVE_PREDICATE)
            )
        )
        async with self._engine.begin() as connection:
            result = await connection.execute(statement)
        return result.rowcount == 1

    async def get(self, request_id: UUID) -> ApprovalRequest | None:
        return await self._fetch_one(approvals_table.c.id == request_id)

    async def find_by_idempotency(self, tool: str, key: str) -> ApprovalRequest | None:
        return await self._fetch_one(
            (approvals_table.c.tool == tool) & (approvals_table.c.idempotency_key == key)
        )

    async def list_requests(
        self, *, status: ApprovalStatus | None = None, limit: int = 50
    ) -> list[ApprovalRequest]:
        statement = (
            select(approvals_table).order_by(approvals_table.c.created_at.desc()).limit(limit)
        )
        if status is not None:
            statement = statement.where(approvals_table.c.status == status.value)
        async with self._engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()
        return [ApprovalRequest.model_validate(dict(row)) for row in rows]

    async def transition(self, updated: ApprovalRequest, *, expected: ApprovalStatus) -> bool:
        """Compare-and-set in one UPDATE: exactly one concurrent caller can win a transition."""
        statement = (
            update(approvals_table)
            .where(approvals_table.c.id == updated.id)
            .where(approvals_table.c.status == expected.value)
            .values(
                status=updated.status.value,
                decided_at=updated.decided_at,
                decided_by=updated.decided_by,
            )
        )
        async with self._engine.begin() as connection:
            result = await connection.execute(statement)
        return result.rowcount == 1

    async def expire_due(self, now: datetime) -> int:
        """One UPDATE; the table's trigger clears sealed_arguments on the way to `expired`."""
        statement = (
            update(approvals_table)
            .where(approvals_table.c.status.in_([ApprovalStatus.PENDING, ApprovalStatus.APPROVED]))
            .where(approvals_table.c.expires_at < now)
            .values(status=ApprovalStatus.EXPIRED.value)
        )
        async with self._engine.begin() as connection:
            result = await connection.execute(statement)
        return result.rowcount

    async def _fetch_one(self, condition: Any) -> ApprovalRequest | None:
        async with self._engine.connect() as connection:
            # Newest first: after a retry the key has several rows and the live one is the latest.
            statement = select(approvals_table).where(condition)
            result = await connection.execute(
                statement.order_by(approvals_table.c.created_at.desc()).limit(1)
            )
            row = result.mappings().first()
        return None if row is None else ApprovalRequest.model_validate(dict(row))


class SqlAuditLog:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def append(self, event: AuditEvent) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(insert(audit_log_table).values(**event.model_dump()))
