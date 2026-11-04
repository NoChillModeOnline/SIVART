"""Approval state machine. Pure functions: every transition returns a new frozen request."""

from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from packages.observability.logging import redact
from packages.tools.calls import ValidatedCall


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"
    CONSUMED = "consumed"
    FAILED = "failed"  # consumed, then the action did not complete: spent, but not "executed"


# Spent without the action having run to completion. They free the idempotency key for a fresh
# request (the unique index in migration 0008 ignores them) and are never executed.
DEAD_STATUSES = (ApprovalStatus.EXPIRED, ApprovalStatus.FAILED)


class ApprovalError(Exception):
    """A transition was refused. `code` is a stable machine-readable reason."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ApprovalRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    tool: str
    fingerprint: str
    idempotency_key: str
    arguments_redacted: dict[str, Any]  # for the approver to read; never the raw values
    requested_by: str
    status: ApprovalStatus
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None = None
    decided_by: str | None = None
    # Top-level arguments whose value the approver cannot see in full (redacted or scrubbed).
    hidden_fields: tuple[str, ...] = ()
    # The original arguments, encrypted (packages.policy.crypto). None if no cipher is configured.
    # Excluded from repr and from every serialization: stores must persist it explicitly, and it
    # can never leak through an API response or a log line.
    sealed_arguments: str | None = Field(default=None, repr=False, exclude=True)


# Applied at every terminal transition: once a request can no longer be executed, the encrypted
# arguments are dropped (the database enforces the same with a trigger, see migration 0004).
_FORGET_ARGUMENTS: dict[str, Any] = {"sealed_arguments": None}


def _require_aware(moment: datetime) -> None:
    if moment.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")


def create_request(
    call: ValidatedCall,
    *,
    requested_by: str,
    now: datetime,
    ttl: timedelta,
    sealed_arguments: str | None = None,
) -> ApprovalRequest:
    _require_aware(now)
    if call.idempotency_key is None:
        raise ValueError("approval requests need an idempotency key")
    hidden = tuple(name for name, value in call.arguments.items() if redact(value, name) != value)
    return ApprovalRequest(
        id=uuid4(),
        tool=call.spec.name,
        fingerprint=call.fingerprint,
        idempotency_key=call.idempotency_key,
        arguments_redacted=redact(call.arguments),
        hidden_fields=hidden,
        sealed_arguments=sealed_arguments,
        requested_by=requested_by,
        status=ApprovalStatus.PENDING,
        created_at=now,
        expires_at=now + ttl,
    )


def expire_if_due(request: ApprovalRequest, now: datetime) -> ApprovalRequest:
    _require_aware(now)
    open_statuses = (ApprovalStatus.PENDING, ApprovalStatus.APPROVED)
    if request.status in open_statuses and now > request.expires_at:
        return request.model_copy(update={"status": ApprovalStatus.EXPIRED, **_FORGET_ARGUMENTS})
    return request


def _decide(
    request: ApprovalRequest, *, approver: str, now: datetime, outcome: ApprovalStatus
) -> ApprovalRequest:
    _require_aware(now)
    # Approving needs a pending request; the owner may also revoke an approval that has not run.
    decidable = (ApprovalStatus.PENDING,)
    if outcome is ApprovalStatus.DENIED:
        decidable = (ApprovalStatus.PENDING, ApprovalStatus.APPROVED)
    if request.status not in decidable:
        raise ApprovalError("not_pending")
    if now > request.expires_at:
        raise ApprovalError("expired")
    decision: dict[str, Any] = {"status": outcome, "decided_by": approver, "decided_at": now}
    if outcome is not ApprovalStatus.APPROVED:  # an approved request still has to be executed
        decision = {**decision, **_FORGET_ARGUMENTS}
    return request.model_copy(update=decision)


def approve(request: ApprovalRequest, *, approver: str, now: datetime) -> ApprovalRequest:
    return _decide(request, approver=approver, now=now, outcome=ApprovalStatus.APPROVED)


def deny(request: ApprovalRequest, *, approver: str, now: datetime) -> ApprovalRequest:
    return _decide(request, approver=approver, now=now, outcome=ApprovalStatus.DENIED)


def consume(request: ApprovalRequest, call: ValidatedCall, *, now: datetime) -> ApprovalRequest:
    """Spend an approval: it must be approved, unexpired and bound to exactly this call."""
    _require_aware(now)
    if request.status is ApprovalStatus.EXPIRED:
        raise ApprovalError("expired")
    if request.status is not ApprovalStatus.APPROVED:
        raise ApprovalError("not_approved")
    if now > request.expires_at:
        raise ApprovalError("expired")
    if request.fingerprint != call.fingerprint:
        raise ApprovalError("fingerprint_mismatch")
    # The fingerprint excludes the key; the executor must use exactly the key that was approved.
    if request.idempotency_key != call.idempotency_key:
        raise ApprovalError("idempotency_key_mismatch")
    return request.model_copy(update={"status": ApprovalStatus.CONSUMED, **_FORGET_ARGUMENTS})
