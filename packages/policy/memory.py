"""In-memory stores for tests and local development.

Each method yields to the event loop first (`sleep(0)`) so tests can interleave concurrent
callers; the check-and-set that follows has no further await, which makes it atomic.
"""

import asyncio
from uuid import UUID

from packages.policy.approvals import ApprovalRequest, ApprovalStatus
from packages.policy.models import AuditEvent


class InMemoryApprovalStore:
    def __init__(self) -> None:
        self.requests: dict[UUID, ApprovalRequest] = {}

    async def add(self, request: ApprovalRequest) -> bool:
        await asyncio.sleep(0)
        if self._find(request.tool, request.idempotency_key) is not None:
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

    def _find(self, tool: str, key: str) -> ApprovalRequest | None:
        for request in self.requests.values():
            if request.tool == tool and request.idempotency_key == key:
                return request
        return None


class InMemoryAuditLog:
    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    async def append(self, event: AuditEvent) -> None:
        await asyncio.sleep(0)
        self.events.append(event)
