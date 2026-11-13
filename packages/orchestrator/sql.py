"""Postgres-backed WorkOrderStore. Each call runs in one short transaction, events included."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from packages.orchestrator.db import (
    receipts_table,
    signals_table,
    work_order_events_table,
    work_order_steps_table,
    work_orders_table,
)
from packages.orchestrator.models import (
    ActionReceipt,
    EventKind,
    Signal,
    Step,
    WorkOrder,
    WorkOrderEvent,
    WorkOrderStatus,
)
from packages.orchestrator.transitions import (
    EVIDENCE_STATES,
    IllegalTransitionError,
    can_transition,
)
from packages.verification.db import verification_results_table
from packages.verification.models import VerificationResult

_ORDER = work_orders_table.c
_EVENTS = work_order_events_table.c


def _order(row: Mapping[Any, Any]) -> WorkOrder:
    return WorkOrder.model_validate(dict(row))


class SqlWorkOrderStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def create(self, signal: Signal, work_order: WorkOrder) -> tuple[WorkOrder, bool]:
        claim = (
            pg_insert(signals_table)
            .values(**signal.model_dump())
            .on_conflict_do_nothing(constraint="uq_signals_dedupe_key")
        )
        async with self._engine.begin() as connection:
            if (await connection.execute(claim)).rowcount == 0:
                existing = (
                    (
                        await connection.execute(
                            select(work_orders_table)
                            .join(signals_table, signals_table.c.id == _ORDER.signal_id)
                            .where(signals_table.c.dedupe_key == signal.dedupe_key)
                        )
                    )
                    .mappings()
                    .one()
                )
                return _order(existing), False
            values = {**work_order.model_dump(), "status": work_order.status.value}
            values["type"] = None if work_order.type is None else work_order.type.value
            await connection.execute(insert(work_orders_table).values(**values))
            await self._event(
                connection,
                work_order.id,
                EventKind.STATUS,
                work_order.created_at,
                to_status=work_order.status,
            )
        return work_order, True

    async def get(self, work_order_id: UUID) -> WorkOrder | None:
        statement = select(work_orders_table).where(_ORDER.id == work_order_id)
        async with self._engine.connect() as connection:
            row = (await connection.execute(statement)).mappings().first()
        return None if row is None else _order(row)

    async def signal(self, work_order_id: UUID) -> Signal | None:
        statement = select(signals_table).where(
            signals_table.c.id
            == select(_ORDER.signal_id).where(_ORDER.id == work_order_id).scalar_subquery()
        )
        async with self._engine.connect() as connection:
            row = (await connection.execute(statement)).mappings().first()
        return None if row is None else Signal.model_validate(dict(row))

    async def approval_is_linked(self, approval_request_id: UUID) -> bool:
        statement = select(_ORDER.id).where(_ORDER.approval_request_id == approval_request_id)
        async with self._engine.connect() as connection:
            return (await connection.execute(statement.limit(1))).first() is not None

    async def has_step(self, tool: str, idempotency_key: str) -> bool:
        steps = work_order_steps_table.c
        statement = select(steps.id).where(
            steps.tool == tool, steps.idempotency_key == idempotency_key
        )
        async with self._engine.connect() as connection:
            return (await connection.execute(statement.limit(1))).first() is not None

    async def list_recent(
        self, limit: int, status: WorkOrderStatus | None = None
    ) -> list[WorkOrder]:
        statement = select(work_orders_table).order_by(_ORDER.created_at.desc()).limit(limit)
        if status is not None:
            statement = statement.where(_ORDER.status == status.value)
        async with self._engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()
        return [_order(row) for row in rows]

    async def add_steps(self, work_order_id: UUID, steps: Sequence[Step]) -> None:
        values = [{**step.model_dump(), "work_order_id": work_order_id} for step in steps]
        async with self._engine.begin() as connection:
            await connection.execute(
                pg_insert(work_order_steps_table)
                .values(values)
                .on_conflict_do_nothing(constraint="uq_work_order_steps_seq")  # a racing resume
            )

    async def steps(self, work_order_id: UUID) -> list[Step]:
        statement = (
            select(work_order_steps_table)
            .where(work_order_steps_table.c.work_order_id == work_order_id)
            .order_by(work_order_steps_table.c.seq)
        )
        async with self._engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()
        return [Step.model_validate(dict(row)) for row in rows]

    async def transition(
        self,
        work_order_id: UUID,
        *,
        expected: WorkOrderStatus,
        to: WorkOrderStatus,
        at: datetime,
        reason: str | None = None,
        approval_request_id: UUID | None = None,
        detail: dict[str, str | int | bool | None] | None = None,
    ) -> WorkOrder | None:
        if not can_transition(expected, to):  # the database trigger enforces the same table
            raise IllegalTransitionError(expected, to)
        values: dict[str, Any] = {"status": to.value, "reason": reason, "updated_at": at}
        if approval_request_id is not None:
            values["approval_request_id"] = approval_request_id
        statement = (
            update(work_orders_table)
            .where(_ORDER.id == work_order_id, _ORDER.status == expected.value)
            .values(**values)
            .returning(*work_orders_table.c)
        )
        async with self._engine.begin() as connection:
            row = (await connection.execute(statement)).mappings().first()
            if row is None:
                return None  # the row lock from the UPDATE also orders the event seq below
            await self._event(
                connection,
                work_order_id,
                EventKind.STATUS,
                at,
                from_status=expected,
                to_status=to,
                reason=reason,
                detail=detail,
            )
        return _order(row)

    async def add_receipt(self, receipt: ActionReceipt) -> bool:
        insert_receipt = (
            pg_insert(receipts_table)
            .values(**receipt.model_dump())
            .on_conflict_do_nothing(constraint="uq_receipts_step")
        )
        async with self._engine.begin() as connection:
            if not await self._attachable(connection, receipt.work_order_id):
                return False
            if (await connection.execute(insert_receipt)).rowcount == 0:
                return False
            await self._event(
                connection,
                receipt.work_order_id,
                EventKind.ACTION_COMPLETED,
                receipt.recorded_at,
                detail={"tool": receipt.tool, "source": receipt.source, "adapter": receipt.adapter},
            )
        return True

    async def receipt(self, work_order_id: UUID) -> ActionReceipt | None:
        statement = select(receipts_table).where(receipts_table.c.work_order_id == work_order_id)
        async with self._engine.connect() as connection:
            row = (await connection.execute(statement)).mappings().first()
        return None if row is None else ActionReceipt.model_validate(dict(row))

    async def add_verification(self, result: VerificationResult) -> bool:
        async with self._engine.begin() as connection:
            if not await self._attachable(connection, result.work_order_id):
                return False
            await connection.execute(
                insert(verification_results_table).values(
                    **{**result.model_dump(), "status": result.status.value}
                )
            )
            await self._event(
                connection,
                result.work_order_id,
                EventKind.VERIFICATION,
                result.checked_at,
                reason=result.reason,
                detail={"verifier": result.verifier, "status": result.status.value},
            )
        return True

    async def verification(self, work_order_id: UUID) -> VerificationResult | None:
        table = verification_results_table
        statement = (
            select(table)
            .where(table.c.work_order_id == work_order_id)
            .order_by(table.c.id.desc())
            .limit(1)
        )
        async with self._engine.connect() as connection:
            row = (await connection.execute(statement)).mappings().first()
        if row is None:
            return None
        return VerificationResult.model_validate({k: v for k, v in row.items() if k != "id"})

    async def events(self, work_order_id: UUID) -> list[WorkOrderEvent]:
        statement = (
            select(work_order_events_table)
            .where(_EVENTS.work_order_id == work_order_id)
            .order_by(_EVENTS.seq)
        )
        async with self._engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()
        return [
            WorkOrderEvent.model_validate({k: v for k, v in r.items() if k != "id"}) for r in rows
        ]

    @staticmethod
    async def _attachable(connection: AsyncConnection, work_order_id: UUID) -> bool:
        """Lock the order (so event seq numbers never collide) and check evidence may attach."""
        status = (
            await connection.execute(
                select(_ORDER.status).where(_ORDER.id == work_order_id).with_for_update()
            )
        ).scalar_one_or_none()
        return status is not None and WorkOrderStatus(status) in EVIDENCE_STATES

    @staticmethod
    async def _event(
        connection: AsyncConnection,
        work_order_id: UUID,
        kind: EventKind,
        at: datetime,
        *,
        from_status: WorkOrderStatus | None = None,
        to_status: WorkOrderStatus | None = None,
        reason: str | None = None,
        detail: dict[str, str | int | bool | None] | None = None,
    ) -> None:
        next_seq = select(func.coalesce(func.max(_EVENTS.seq), 0) + 1).where(
            _EVENTS.work_order_id == work_order_id
        )
        seq = (await connection.execute(next_seq)).scalar_one()
        await connection.execute(
            insert(work_order_events_table).values(
                work_order_id=work_order_id,
                seq=seq,
                kind=kind.value,
                from_status=None if from_status is None else from_status.value,
                to_status=None if to_status is None else to_status.value,
                reason=reason,
                detail=detail or {},
                at=at,
            )
        )
