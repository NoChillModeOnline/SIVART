from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from packages.policy.approvals import ApprovalRequest, ApprovalStatus
from packages.tools.calls import ValidatedCall


class AuditEvent(BaseModel):
    """One append-only record. Carries fingerprints, never argument values."""

    model_config = ConfigDict(frozen=True)

    at: datetime
    event_type: str
    actor: str
    tool: str | None = None
    fingerprint: str | None = None
    request_id: UUID | None = None
    decision: str | None = None
    reason: str | None = None


class AuthorizedAction(BaseModel):
    """The only thing an executor may accept. Produced solely by the ActionGate.

    `seal` is the gate's signature over the call, route and request (see packages.policy.seal);
    the executor refuses any action whose seal does not verify.
    """

    model_config = ConfigDict(frozen=True)

    call: ValidatedCall
    via: Literal["policy", "approval"]
    seal: str
    nonce: str  # unique per minted action: the executor runs each one at most once
    issued_at: datetime  # the executor refuses actions older than its maximum age
    request_id: UUID | None = None


class ApprovalStore(Protocol):
    async def add(self, request: ApprovalRequest) -> bool:
        """Store a new request. False if a live (not expired or failed) one has the same key."""
        ...

    async def get(self, request_id: UUID) -> ApprovalRequest | None: ...

    async def find_by_idempotency(self, tool: str, key: str) -> ApprovalRequest | None:
        """The newest request stored for (tool, key), whatever its status."""
        ...

    async def list_requests(
        self, *, status: ApprovalStatus | None = None, limit: int = 50
    ) -> list[ApprovalRequest]:
        """Newest first, optionally only requests stored with `status`."""
        ...

    async def transition(self, updated: ApprovalRequest, *, expected: ApprovalStatus) -> bool:
        """Atomic compare-and-set: persist `updated` only if the stored status is `expected`."""
        ...

    async def expire_due(self, now: datetime) -> int:
        """Persist `expired` on open requests past their deadline; returns how many changed."""
        ...


class AuditLog(Protocol):
    async def append(self, event: AuditEvent) -> None: ...
