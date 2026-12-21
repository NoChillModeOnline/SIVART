"""Proposals: tool calls a skill run parks for the owner to approve later (ADR 0009).

A run never touches the ActionGate, the approvals table or the sealer. It can only write a
proposal here, through the ProposalSink, which validates the call, derives its idempotency key in
code and encrypts its arguments. The owner API turns a proposal into an ordinary approval request
only when the owner approves it, so every gate step still runs and is audited.

Lifecycle (the database trigger in migration 0016 enforces the same pairs):

    held -> proposed       the top-level run succeeded: the owner sees it
    held -> withdrawn      the run (or its parent) failed, was cancelled or timed out
    held -> expired        never settled (a crash) and its lifetime ran out
    proposed -> approved   the owner approved; it now has an approval request
    proposed -> rejected   the owner said no; no approval request is ever created
    proposed -> expired    the owner did not decide in time
"""

import hashlib
from collections.abc import Callable
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Protocol
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from packages.observability.logging import redact
from packages.policy.crypto import ArgumentCipher
from packages.skills.registry import ProposalUnavailableError, ProposeDeniedError
from packages.tools.calls import (
    InvalidCallError,
    ToolCall,
    ValidatedCall,
    compute_fingerprint,
    validate_call,
)
from packages.tools.registry import RiskTier, ToolRegistry

# How long a proposal waits for the owner. Approval requests last 15 minutes because the owner is
# deciding right now; a run leaves its proposals for whenever the owner next looks.
DEFAULT_PROPOSAL_TTL = timedelta(days=7)


class ProposalStatus(StrEnum):
    HELD = "held"
    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"
    EXPIRED = "expired"


# Only these keep their encrypted arguments; every other status drops them (trigger in 0016).
OPEN_STATUSES = frozenset({ProposalStatus.HELD, ProposalStatus.PROPOSED})

# The allowed status changes. Migration 0016's trigger lists exactly these pairs.
TRANSITIONS: frozenset[tuple[ProposalStatus, ProposalStatus]] = frozenset(
    {
        (ProposalStatus.HELD, ProposalStatus.PROPOSED),
        (ProposalStatus.HELD, ProposalStatus.WITHDRAWN),
        (ProposalStatus.HELD, ProposalStatus.EXPIRED),
        (ProposalStatus.PROPOSED, ProposalStatus.APPROVED),
        (ProposalStatus.PROPOSED, ProposalStatus.REJECTED),
        (ProposalStatus.PROPOSED, ProposalStatus.EXPIRED),
    }
)


class ProposalError(Exception):
    """A proposal transition was refused. `code` is a stable machine-readable reason."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Proposal(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    run_id: UUID  # the run that proposed (may be a child)
    root_run_id: UUID  # its top-level run (itself when it has no parent)
    tool: str
    fingerprint: str
    idempotency_key: str
    arguments_redacted: dict[str, Any]  # what the owner reads; never the raw values
    hidden_fields: tuple[str, ...] = ()
    status: ProposalStatus
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None = None
    approval_request_id: UUID | None = None
    # Encrypted original arguments. Like ApprovalRequest.sealed_arguments, never serialized or
    # repr'd: stores persist it explicitly and it cannot leak through a response or a log line.
    sealed_arguments: str | None = Field(default=None, repr=False, exclude=True)


def _require_aware(moment: datetime) -> None:
    if moment.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")


def _closed(proposal: Proposal, status: ProposalStatus, now: datetime) -> Proposal:
    return proposal.model_copy(
        update={"status": status, "decided_at": now, "sealed_arguments": None}
    )


def expire_if_due(proposal: Proposal, now: datetime) -> Proposal:
    _require_aware(now)
    if proposal.status in OPEN_STATUSES and now > proposal.expires_at:
        return _closed(proposal, ProposalStatus.EXPIRED, now)
    return proposal


def _decidable(proposal: Proposal, now: datetime) -> None:
    _require_aware(now)
    if proposal.status is not ProposalStatus.PROPOSED:
        raise ProposalError("not_proposed")
    if now > proposal.expires_at:
        raise ProposalError("expired")


def approve(proposal: Proposal, *, request_id: UUID, now: datetime) -> Proposal:
    """proposed -> approved, bound to the approval request the gate parked for it."""
    _decidable(proposal, now)
    closed = _closed(proposal, ProposalStatus.APPROVED, now)
    return closed.model_copy(update={"approval_request_id": request_id})


def reject(proposal: Proposal, *, now: datetime) -> Proposal:
    _decidable(proposal, now)
    return _closed(proposal, ProposalStatus.REJECTED, now)


def derive_proposal_key(run_id: UUID, tool: str, fingerprint: str) -> str:
    """Code picks the key, never the model. A retry inside one run maps to the same proposal.

    Fits every write handler's key pattern (letters, digits, `_.:-`, at most 128 characters).
    """
    digest = hashlib.sha256(f"{run_id}|{tool}|{fingerprint}".encode()).hexdigest()
    return f"run:{digest[:40]}"


class ProposalStore(Protocol):
    async def add(self, proposal: Proposal) -> bool:
        """Store a new held proposal. False, storing nothing, if (tool, key) already exists."""
        ...

    async def get(self, proposal_id: UUID) -> Proposal | None: ...

    async def find_by_key(self, tool: str, idempotency_key: str) -> Proposal | None: ...

    async def list_proposals(
        self, *, status: ProposalStatus | None = None, limit: int = 50
    ) -> list[Proposal]:
        """Newest first, optionally only proposals with `status`."""
        ...

    async def release_held(self, root_run_id: UUID, now: datetime) -> int:
        """held -> proposed for every proposal of this top-level run's tree. Returns how many."""
        ...

    async def withdraw_held(self, run_id: UUID, now: datetime) -> int:
        """held -> withdrawn for this run's proposals; its whole tree if it is a top-level run."""
        ...

    async def transition(self, updated: Proposal, *, expected: ProposalStatus) -> bool:
        """Atomic compare-and-set: persist `updated` only if the stored status is `expected`."""
        ...

    async def expire_due(self, now: datetime) -> int:
        """Persist `expired` on open proposals past their deadline; returns how many changed."""
        ...


class ProposalSink:
    """The narrow thing a run may use to propose: it parks a call, and can do nothing else.

    It holds no gate, no sealer and no handler, so it can never produce an AuthorizedAction. It
    accepts only tools that always need the owner's approval (EXTERNAL_EFFECT), validates the
    arguments against the same registry the gate uses, derives the idempotency key in code and
    stores the arguments encrypted.
    """

    def __init__(
        self,
        *,
        store: ProposalStore,
        registry: ToolRegistry,
        cipher: ArgumentCipher | None,
        clock: Callable[[], datetime],
        ttl: timedelta = DEFAULT_PROPOSAL_TTL,
    ) -> None:
        self._store = store
        self._registry = registry
        self._cipher = cipher
        self._clock = clock
        self._ttl = ttl

    def _validated(self, run_id: UUID, tool: str, arguments: dict[str, Any]) -> ValidatedCall:
        spec = self._registry.get(tool)
        if spec is None:
            raise ProposalUnavailableError("tool_unavailable")  # e.g. no vault configured
        if spec.risk_tier is not RiskTier.EXTERNAL_EFFECT:
            raise ProposeDeniedError(tool)  # only calls the owner must approve are proposals
        try:
            parsed = spec.args_model.model_validate(arguments)
        except ValidationError:
            raise ProposeDeniedError(tool) from None
        fingerprint = compute_fingerprint(spec.name, parsed.model_dump(mode="json"))
        key = derive_proposal_key(run_id, spec.name, fingerprint)
        try:
            return validate_call(
                self._registry, ToolCall(tool=spec.name, arguments=arguments, idempotency_key=key)
            )
        except InvalidCallError:  # unreachable: the same arguments parsed above
            raise ProposeDeniedError(tool) from None

    async def park(
        self, *, run_id: UUID, root_run_id: UUID, tool: str, arguments: dict[str, Any]
    ) -> Proposal:
        call = self._validated(run_id, tool, arguments)
        if self._cipher is None:
            # Without the key the arguments could not be stored safely or run after approval.
            raise ProposalUnavailableError("arguments_unavailable")
        key = call.idempotency_key
        if key is None:  # unreachable: EXTERNAL_EFFECT tools always carry a key
            raise ProposeDeniedError(tool)
        now = self._clock()
        _require_aware(now)
        hidden = tuple(n for n, v in call.arguments.items() if redact(v, n) != v)
        proposal = Proposal(
            id=uuid4(),
            run_id=run_id,
            root_run_id=root_run_id,
            tool=call.spec.name,
            fingerprint=call.fingerprint,
            idempotency_key=key,
            arguments_redacted=redact(call.arguments),
            hidden_fields=hidden,
            status=ProposalStatus.HELD,
            created_at=now,
            expires_at=now + self._ttl,
            sealed_arguments=self._cipher.seal(call.arguments),
        )
        if await self._store.add(proposal):
            return proposal
        # Same run, tool and arguments: the key matches, so it is the proposal already made.
        existing = await self._store.find_by_key(call.spec.name, key)
        if existing is None or existing.fingerprint != call.fingerprint:
            raise ProposeDeniedError(tool)
        return existing

    async def release(self, root_run_id: UUID) -> int:
        """The top-level run succeeded: show its tree's held proposals to the owner."""
        return await self._store.release_held(root_run_id, self._clock())

    async def withdraw(self, run_id: UUID) -> int:
        """The run will not succeed: its held proposals (its tree's, if top-level) never show."""
        return await self._store.withdraw_held(run_id, self._clock())
