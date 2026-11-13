"""In-memory WorkOrderStore for unit tests. Same contract as the SQL store.

Each method yields to the event loop first so tests can interleave callers; the check-and-set
that follows has no further await, which makes it atomic.
"""

import asyncio
from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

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
from packages.verification.models import VerificationResult


class InMemoryWorkOrderStore:
    def __init__(self) -> None:
        self._orders: dict[UUID, WorkOrder] = {}
        self._signals: dict[UUID, Signal] = {}
        self._by_dedupe: dict[str, UUID] = {}
        self._steps: dict[UUID, list[Step]] = {}
        self._events: dict[UUID, list[WorkOrderEvent]] = {}
        self._receipts: dict[UUID, ActionReceipt] = {}
        self._verifications: dict[UUID, list[VerificationResult]] = {}

    def _append(
        self,
        work_order_id: UUID,
        kind: EventKind,
        at: datetime,
        *,
        from_status: WorkOrderStatus | None = None,
        to_status: WorkOrderStatus | None = None,
        reason: str | None = None,
        detail: dict[str, str | int | bool | None] | None = None,
    ) -> None:
        events = self._events.setdefault(work_order_id, [])
        events.append(
            WorkOrderEvent(
                work_order_id=work_order_id,
                seq=len(events) + 1,
                kind=kind,
                from_status=from_status,
                to_status=to_status,
                reason=reason,
                detail=detail or {},
                at=at,
            )
        )

    async def create(self, signal: Signal, work_order: WorkOrder) -> tuple[WorkOrder, bool]:
        await asyncio.sleep(0)
        existing = self._by_dedupe.get(signal.dedupe_key)
        if existing is not None:
            return self._orders[existing], False
        self._by_dedupe[signal.dedupe_key] = work_order.id
        self._orders[work_order.id] = work_order
        self._signals[work_order.id] = signal
        self._append(
            work_order.id, EventKind.STATUS, work_order.created_at, to_status=work_order.status
        )
        return work_order, True

    async def get(self, work_order_id: UUID) -> WorkOrder | None:
        await asyncio.sleep(0)
        return self._orders.get(work_order_id)

    async def signal(self, work_order_id: UUID) -> Signal | None:
        await asyncio.sleep(0)
        return self._signals.get(work_order_id)

    async def approval_is_linked(self, approval_request_id: UUID) -> bool:
        await asyncio.sleep(0)
        return any(o.approval_request_id == approval_request_id for o in self._orders.values())

    async def has_step(self, tool: str, idempotency_key: str) -> bool:
        await asyncio.sleep(0)
        return any(
            s.tool == tool and s.idempotency_key == idempotency_key
            for steps in self._steps.values()
            for s in steps
        )

    async def list_recent(
        self, limit: int, status: WorkOrderStatus | None = None
    ) -> list[WorkOrder]:
        await asyncio.sleep(0)
        matching = [o for o in self._orders.values() if status is None or o.status is status]
        return sorted(matching, key=lambda o: o.created_at, reverse=True)[:limit]

    async def add_steps(self, work_order_id: UUID, steps: Sequence[Step]) -> None:
        await asyncio.sleep(0)
        have = self._steps.setdefault(work_order_id, [])
        have.extend(s for s in steps if all(s.seq != h.seq for h in have))

    async def steps(self, work_order_id: UUID) -> list[Step]:
        await asyncio.sleep(0)
        return sorted(self._steps.get(work_order_id, []), key=lambda s: s.seq)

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
        await asyncio.sleep(0)
        current = self._orders.get(work_order_id)
        if current is None or current.status is not expected:
            return None
        if not can_transition(expected, to):
            raise IllegalTransitionError(expected, to)
        changes: dict[str, object] = {"status": to, "reason": reason, "updated_at": at}
        if approval_request_id is not None:
            changes["approval_request_id"] = approval_request_id
        updated = WorkOrder.model_validate({**current.model_dump(), **changes})
        self._orders[work_order_id] = updated
        self._append(
            work_order_id,
            EventKind.STATUS,
            at,
            from_status=expected,
            to_status=to,
            reason=reason,
            detail=detail,
        )
        return updated

    async def add_receipt(self, receipt: ActionReceipt) -> bool:
        await asyncio.sleep(0)
        order = self._orders.get(receipt.work_order_id)
        if order is None or order.status not in EVIDENCE_STATES:
            return False
        if receipt.work_order_id in self._receipts:
            return False
        self._receipts[receipt.work_order_id] = receipt
        self._append(
            receipt.work_order_id,
            EventKind.ACTION_COMPLETED,
            receipt.recorded_at,
            detail={"tool": receipt.tool, "source": receipt.source, "adapter": receipt.adapter},
        )
        return True

    async def receipt(self, work_order_id: UUID) -> ActionReceipt | None:
        await asyncio.sleep(0)
        return self._receipts.get(work_order_id)

    async def add_verification(self, result: VerificationResult) -> bool:
        await asyncio.sleep(0)
        order = self._orders.get(result.work_order_id)
        if order is None or order.status not in EVIDENCE_STATES:
            return False
        self._verifications.setdefault(result.work_order_id, []).append(result)
        self._append(
            result.work_order_id,
            EventKind.VERIFICATION,
            result.checked_at,
            reason=result.reason,
            detail={"verifier": result.verifier, "status": result.status.value},
        )
        return True

    async def verification(self, work_order_id: UUID) -> VerificationResult | None:
        await asyncio.sleep(0)
        results = self._verifications.get(work_order_id)
        return results[-1] if results else None

    async def events(self, work_order_id: UUID) -> list[WorkOrderEvent]:
        await asyncio.sleep(0)
        return list(self._events.get(work_order_id, []))
