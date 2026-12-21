"""Runs tool handlers, but only for genuine gate-sealed actions, once each, and audits it all."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Protocol
from uuid import UUID

import structlog
from pydantic import BaseModel, ConfigDict

from packages.core.clock import utc_now
from packages.policy.models import AuditEvent, AuditLog, AuthorizedAction
from packages.policy.seal import ActionSealer

DEFAULT_MAX_ACTION_AGE = timedelta(minutes=5)
# A handler gets this long. It must stay well under the work-order reconcile lease
# (`DEFAULT_RUNNING_LEASE`), so reconcile never reads back while a handler may still be running.
DEFAULT_HANDLER_TIMEOUT = timedelta(minutes=2)
HANDLER_TIMEOUT_REASON = "handler_timeout"

log = structlog.get_logger(__name__)


class ToolHandler(Protocol):
    """The side-effecting part of a tool. Write handlers must be idempotent on the key."""

    async def __call__(
        self, arguments: BaseModel, idempotency_key: str | None
    ) -> dict[str, Any]: ...


class ExecutionStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REJECTED = "rejected"


class ExecutionResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: ExecutionStatus
    reason: str | None = None  # a stable code or an exception class name, never a message
    output: dict[str, Any] | None = None


class Executor:
    def __init__(
        self,
        *,
        handlers: Mapping[str, ToolHandler],
        sealer: ActionSealer,
        audit: AuditLog,
        clock: Callable[[], datetime] = utc_now,
        max_action_age: timedelta = DEFAULT_MAX_ACTION_AGE,
        handler_timeout: timedelta = DEFAULT_HANDLER_TIMEOUT,
        on_abort: Callable[[UUID], Awaitable[None]] | None = None,
    ) -> None:
        # Called with the approval's id when a claimed approval-backed action ends by an exception
        # or cancellation instead of a result; wire it to `ActionGate.mark_failed`.
        self._on_abort = on_abort
        self._handlers = dict(handlers)
        self._sealer = sealer
        self._audit_log = audit
        self._clock = clock
        self._max_action_age = max_action_age
        self._handler_timeout = handler_timeout
        # Nonces of actions already run. Process-local, like the sealer's key, so it covers
        # exactly the actions this executor can verify.
        self._spent: dict[str, datetime] = {}

    async def execute(self, action: AuthorizedAction) -> ExecutionResult:
        """Run one action at most once. If the audit log cannot record the start, nothing runs."""
        if not self._sealer.is_genuine(action):
            return await self._reject(action, "forged_action")
        now = self._clock()
        if now - action.issued_at > self._max_action_age:
            return await self._reject(action, "expired_action")
        handler = self._handlers.get(action.call.spec.name)
        if handler is None:
            return await self._reject(action, "no_handler")
        if not self._claim(action, now):
            return await self._reject(action, "replayed_action")

        handler_called: list[bool] = []
        try:
            return await self._run(action, handler, handler_called)
        except BaseException:  # incl. cancellation
            # Free the approval only if nothing ran. Once the handler was called its effect is
            # unknown (an email may be sent), so the approval stays spent, not open to a retry.
            if not handler_called and action.request_id is not None and self._on_abort is not None:
                await asyncio.shield(self._on_abort(action.request_id))
            raise

    async def _run(
        self, action: AuthorizedAction, handler: ToolHandler, handler_called: list[bool]
    ) -> ExecutionResult:
        arguments = action.call.spec.args_model.model_validate(action.call.arguments)
        await self._audit("execution_started", action)
        handler_called.append(True)
        limit = asyncio.timeout(self._handler_timeout.total_seconds())
        try:
            async with limit:
                output = await handler(arguments, action.call.idempotency_key)
        except Exception as exc:  # boundary: any handler error becomes a failed result
            # A timeout is not retried: the effect is unknown, so the order is settled by read-back.
            # (A handler running in a thread keeps running; only the wait ends.)
            reason = HANDLER_TIMEOUT_REASON if limit.expired() else type(exc).__name__
            # Only the type: an error message can carry arguments or credentials, and
            # pattern-based redaction cannot recognise arbitrary secrets.
            log.warning("executor.handler_failed", tool=action.call.spec.name, error_type=reason)
            await self._audit("execution_failed", action, reason)
            return ExecutionResult(status=ExecutionStatus.FAILED, reason=reason)
        await self._audit("execution_succeeded", action)
        return ExecutionResult(status=ExecutionStatus.SUCCEEDED, output=output)

    def _claim(self, action: AuthorizedAction, now: datetime) -> bool:
        """Mark the action as run. No await in here, so concurrent callers cannot both win."""
        still_relevant = {
            nonce: issued
            for nonce, issued in self._spent.items()
            if now - issued <= self._max_action_age  # older ones are rejected as expired anyway
        }
        if action.nonce in still_relevant:
            self._spent = still_relevant
            return False
        self._spent = {**still_relevant, action.nonce: action.issued_at}
        return True

    async def _reject(self, action: AuthorizedAction, reason: str) -> ExecutionResult:
        await self._audit("execution_rejected", action, reason)
        return ExecutionResult(status=ExecutionStatus.REJECTED, reason=reason)

    async def _audit(
        self, event_type: str, action: AuthorizedAction, reason: str | None = None
    ) -> None:
        await self._audit_log.append(
            AuditEvent(
                at=self._clock(),
                event_type=event_type,
                actor="executor",
                tool=action.call.spec.name,
                fingerprint=action.call.fingerprint,
                request_id=action.request_id,
                reason=reason,
            )
        )
