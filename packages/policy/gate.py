"""The ActionGate: the single path from a proposed ToolCall to an AuthorizedAction.

Deterministic code decides; model output is only ever a proposal. Fails closed: if the audit log
cannot record a step, the step raises and nothing is authorized.
"""

import asyncio
import secrets
from collections.abc import Callable
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from packages.core.clock import utc_now
from packages.observability.logging import redact
from packages.policy import approvals
from packages.policy.approvals import (
    DEAD_STATUSES,
    ApprovalError,
    ApprovalRequest,
    ApprovalStatus,
)
from packages.policy.crypto import ArgumentCipher, UnreadableArgumentsError
from packages.policy.engine import Decision, PolicyEngine
from packages.policy.models import ApprovalStore, AuditEvent, AuditLog, AuthorizedAction
from packages.policy.seal import ActionSealer
from packages.tools.calls import InvalidCallError, ToolCall, ValidatedCall, validate_call

DEFAULT_APPROVAL_TTL = timedelta(minutes=15)


class GateKind(StrEnum):
    AUTHORIZED = "authorized"
    PENDING = "pending"
    DENIED = "denied"


class GateOutcome(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: GateKind
    reason: str
    action: AuthorizedAction | None = None
    request: ApprovalRequest | None = None


MAX_AUDIT_TEXT_LENGTH = 80


def _clean(value: str | None) -> str | None:
    """Make untrusted text safe to store: scrub secrets, neutralize control characters, bound size.

    Applied to values that come from callers or model output (tool names, actor names) only;
    authorization decisions always use the raw values.
    """
    if value is None:
        return None
    scrubbed = str(redact(value))
    printable = "".join(char if char.isprintable() else "?" for char in scrubbed)
    return printable[:MAX_AUDIT_TEXT_LENGTH]


def _denied(reason: str) -> GateOutcome:
    return GateOutcome(kind=GateKind.DENIED, reason=reason)


class ActionGate:
    def __init__(
        self,
        *,
        engine: PolicyEngine,
        approvals: ApprovalStore,
        audit: AuditLog,
        owner_id: str,
        clock: Callable[[], datetime] = utc_now,
        ttl: timedelta = DEFAULT_APPROVAL_TTL,
        cipher: ArgumentCipher | None = None,
        sealer: ActionSealer | None = None,
    ) -> None:
        self._engine = engine
        self._store = approvals
        self._audit_log = audit
        self._owner_id = owner_id
        self._clock = clock
        self._ttl = ttl
        self._cipher = cipher  # None: original arguments are never stored
        self._sealer = sealer or ActionSealer()

    async def submit(self, call: ToolCall, requested_by: str) -> GateOutcome:
        """Evaluate a proposed call: authorize it, park it for approval, or deny it."""
        result = self._engine.evaluate(call)
        await self._audit(
            "call_evaluated",
            actor=requested_by,
            tool=call.tool,
            fingerprint=result.call.fingerprint if result.call else None,
            decision=result.decision.value,
            reason=result.reason,
        )
        if result.call is None or result.decision is Decision.DENY:
            return _denied(result.reason)
        if result.decision is Decision.ALLOW:
            action = self._mint(result.call, "policy", None)
            return GateOutcome(kind=GateKind.AUTHORIZED, reason=result.reason, action=action)
        if result.decision is Decision.REQUIRE_APPROVAL:
            return await self._request_approval(result.call, requested_by)
        return _denied("internal_error")

    async def decide(self, request_id: UUID, *, approver: str, approve: bool) -> ApprovalRequest:
        """Record the owner's decision. Raises ApprovalError if it is refused."""
        request = await self._store.get(request_id)
        if request is None:
            await self._reject(approver, None, "unknown_request")
            raise ApprovalError("unknown_request")
        if approver != self._owner_id:
            await self._reject(approver, request, "not_owner")
            raise ApprovalError("not_owner")

        now = self._clock()
        transition = approvals.approve if approve else approvals.deny
        try:
            updated = transition(request, approver=approver, now=now)
        except ApprovalError as exc:
            if exc.code == "expired":
                await self._store.transition(
                    approvals.expire_if_due(request, now), expected=request.status
                )
            await self._reject(approver, request, exc.code)
            raise

        # Audit only what actually happened: of two racing decisions the CAS picks one.
        if not await self._store.transition(updated, expected=request.status):
            await self._reject(approver, request, "not_pending")
            raise ApprovalError("not_pending")
        try:
            await self._audit(
                "approval_granted" if approve else "approval_denied",
                actor=approver,
                tool=request.tool,
                fingerprint=request.fingerprint,
                request_id=request.id,
            )
        except BaseException:
            if approve:  # never leave an approval standing that the audit log has no record of
                await self._store.transition(
                    approvals.deny(updated, approver=approver, now=now),
                    expected=ApprovalStatus.APPROVED,
                )
            raise
        return updated

    async def authorize_approved(self, request_id: UUID, call: ToolCall) -> GateOutcome:
        """Spend an approval for exactly this call. Single use; bound to tool and arguments."""
        request = await self._store.get(request_id)
        if request is None:
            await self._reject("system", None, "unknown_request")
            return _denied("unknown_request")

        try:
            validated = validate_call(self._engine.registry, call)
            consumed = approvals.consume(request, validated, now=self._clock())
        except (InvalidCallError, ApprovalError) as exc:
            await self._reject("system", request, exc.code)
            return _denied(exc.code)

        # Compare-and-set first: of two concurrent callers, exactly one can win the approval.
        if not await self._store.transition(consumed, expected=ApprovalStatus.APPROVED):
            await self._reject("system", request, "not_approved")
            return _denied("not_approved")
        try:
            await self._audit(
                "approval_consumed",
                actor="system",
                tool=request.tool,
                fingerprint=request.fingerprint,
                request_id=request.id,
            )
            action = self._mint(validated, "approval", request.id)
        except BaseException:
            # Nothing ran, but the approval is spent: record that instead of leaving it CONSUMED.
            await asyncio.shield(self.mark_failed(request.id))
            raise
        return GateOutcome(kind=GateKind.AUTHORIZED, reason="approved", action=action)

    async def mark_failed(self, request_id: UUID) -> None:
        """Record that the approved action failed. Never reopened: the effect may be partial."""
        request = await self._store.get(request_id)
        if request is not None:
            failed = request.model_copy(update={"status": ApprovalStatus.FAILED})
            await self._store.transition(failed, expected=ApprovalStatus.CONSUMED)

    async def authorize_stored(self, request_id: UUID) -> GateOutcome:
        """Spend an approval using the arguments that were encrypted when it was requested.

        The decrypted arguments go through authorize_approved, so they are re-validated and must
        still match the approved fingerprint and idempotency key.
        """
        request = await self._store.get(request_id)
        if request is None:
            await self._reject("system", None, "unknown_request")
            return _denied("unknown_request")
        if request.status is not ApprovalStatus.APPROVED:
            # Checked first: a spent, denied or expired request has had its ciphertext dropped,
            # and the caller should hear why it cannot run, not that arguments are missing.
            reason = {
                ApprovalStatus.EXPIRED: "expired",
                ApprovalStatus.FAILED: "execution_failed",
            }.get(request.status, "not_approved")
            await self._reject("system", request, reason)
            return _denied(reason)
        if self._cipher is None or request.sealed_arguments is None:
            await self._reject("system", request, "arguments_unavailable")
            return _denied("arguments_unavailable")
        try:
            arguments = self._cipher.open(request.sealed_arguments)
        except UnreadableArgumentsError:
            await self._reject("system", request, "arguments_unreadable")
            return _denied("arguments_unreadable")
        call = ToolCall(
            tool=request.tool, arguments=arguments, idempotency_key=request.idempotency_key
        )
        return await self.authorize_approved(request_id, call)

    def _mint(
        self, call: ValidatedCall, via: Literal["policy", "approval"], request_id: UUID | None
    ) -> AuthorizedAction:
        nonce, issued_at = secrets.token_hex(16), self._clock()
        return AuthorizedAction(
            call=call,
            via=via,
            seal=self._sealer.sign(call, via, request_id, nonce, issued_at),
            nonce=nonce,
            issued_at=issued_at,
            request_id=request_id,
        )

    async def _request_approval(self, call: ValidatedCall, requested_by: str) -> GateOutcome:
        key = call.idempotency_key
        if key is None:
            return _denied("missing_idempotency_key")

        existing = await self._store.find_by_idempotency(call.spec.name, key)
        if existing is not None and existing.fingerprint != call.fingerprint:
            return _denied("idempotency_key_conflict")
        if existing is not None:
            lapsed = approvals.expire_if_due(existing, self._clock())
            if lapsed.status in DEAD_STATUSES:
                # Dead requests free the key (the database index ignores them): ask again. The
                # handler is idempotent on the key, so retrying a failed action is safe.
                if lapsed.status is not existing.status:
                    await self._store.transition(lapsed, expected=existing.status)
                existing = None
        if existing is None:
            request = approvals.create_request(
                call,
                requested_by=requested_by,
                now=self._clock(),
                ttl=self._ttl,
                sealed_arguments=self._cipher.seal(call.arguments) if self._cipher else None,
            )
            if await self._store.add(request):
                await self._audit_new_request(request, requested_by)
                return GateOutcome(
                    kind=GateKind.PENDING, reason="approval_required", request=request
                )
            existing = await self._store.find_by_idempotency(call.spec.name, key)
            if existing is None:
                return _denied("internal_error")
        return self._replay(existing, call)

    async def _audit_new_request(self, request: ApprovalRequest, requested_by: str) -> None:
        try:
            await self._audit(
                "approval_requested",
                actor=requested_by,
                tool=request.tool,
                fingerprint=request.fingerprint,
                request_id=request.id,
            )
        except BaseException:
            # Fail closed: a request the audit log has no record of must not stay approvable.
            expired = request.model_copy(update={"status": ApprovalStatus.EXPIRED})
            await self._store.transition(expired, expected=ApprovalStatus.PENDING)
            raise

    def _replay(self, existing: ApprovalRequest, call: ValidatedCall) -> GateOutcome:
        """Same tool + idempotency key seen before: never create a second request."""
        if existing.fingerprint != call.fingerprint:
            return _denied("idempotency_key_conflict")
        status = approvals.expire_if_due(existing, self._clock()).status
        if status in (ApprovalStatus.PENDING, ApprovalStatus.APPROVED):
            return GateOutcome(kind=GateKind.PENDING, reason="approval_required", request=existing)
        reasons = {
            ApprovalStatus.CONSUMED: "already_executed",
            ApprovalStatus.FAILED: "execution_failed",
            ApprovalStatus.DENIED: "approval_denied",
            ApprovalStatus.EXPIRED: "expired",
        }
        return _denied(reasons.get(status, "internal_error"))

    async def _reject(self, actor: str, request: ApprovalRequest | None, reason: str) -> None:
        await self._audit(
            "approval_rejected",
            actor=actor,
            tool=request.tool if request else None,
            fingerprint=request.fingerprint if request else None,
            request_id=request.id if request else None,
            reason=reason,
        )

    async def _audit(
        self,
        event_type: str,
        *,
        actor: str,
        tool: str | None = None,
        fingerprint: str | None = None,
        request_id: UUID | None = None,
        decision: str | None = None,
        reason: str | None = None,
    ) -> None:
        await self._audit_log.append(
            AuditEvent(
                at=self._clock(),
                event_type=event_type,
                actor=_clean(actor) or "unknown",
                tool=_clean(tool),
                fingerprint=fingerprint,
                request_id=request_id,
                decision=decision,
                reason=reason,
            )
        )
