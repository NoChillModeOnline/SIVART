"""In-memory stores for tests and local development.

Each method yields to the event loop first (`sleep(0)`) so tests can interleave concurrent
callers; the check-and-set that follows has no further await, which makes it atomic.
"""

import asyncio
from datetime import datetime
from uuid import UUID

from packages.policy.approvals import (
    DEAD_STATUSES,
    ApprovalRequest,
    ApprovalStatus,
    expire_if_due,
)
from packages.policy.models import AuditEvent


class InMemoryApprovalStore:
    def __init__(self) -> None:
        self.requests: dict[UUID, ApprovalRequest] = {}

    async def add(self, request: ApprovalRequest) -> bool:
        await asyncio.sleep(0)
        if self._find(request.tool, request.idempotency_key, live_only=True) is not None:
            return False
        self.requests[request.id] = request
        return True

    async def get(self, request_id: UUID) -> ApprovalRequest | None:
        await asyncio.sleep(0)
        return self.requests.get(request_id)

    async def find_by_idempotency(self, tool: str, key: str) -> ApprovalRequest | None:
        await asyncio.sleep(0)
        return self._find(tool, key)

    async def list_requests(
        self, *, status: ApprovalStatus | None = None, limit: int = 50
    ) -> list[ApprovalRequest]:
        await asyncio.sleep(0)
        matching = [r for r in self.requests.values() if status is None or r.status is status]
        return sorted(matching, key=lambda r: r.created_at, reverse=True)[:limit]

    async def transition(self, updated: ApprovalRequest, *, expected: ApprovalStatus) -> bool:
        await asyncio.sleep(0)
        current = self.requests.get(updated.id)
        if current is None or current.status is not expected:
            return False
        self.requests[updated.id] = updated
        return True

    async def expire_due(self, now: datetime) -> int:
        await asyncio.sleep(0)
        due = {r.id: expire_if_due(r, now) for r in self.requests.values()}
        changed = {i: r for i, r in due.items() if r.status is not self.requests[i].status}
        self.requests.update(changed)
        return len(changed)

    def _find(self, tool: str, key: str, *, live_only: bool = False) -> ApprovalRequest | None:
        """The newest request for the key; `live_only` skips expired and failed ones."""
        matching = [
            r
            for r in self.requests.values()
            if r.tool == tool
            and r.idempotency_key == key
            and not (live_only and r.status in DEAD_STATUSES)
        ]
        return max(matching, key=lambda r: r.created_at, default=None)


class InMemoryAuditLog:
    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    async def append(self, event: AuditEvent) -> None:
        await asyncio.sleep(0)
        self.events.append(event)
