"""Runs tool handlers, but only for genuine gate-sealed actions, and audits every attempt."""

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Protocol

import structlog
from pydantic import BaseModel, ConfigDict

from packages.policy.models import AuditEvent, AuditLog, AuthorizedAction
from packages.policy.seal import ActionSealer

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


def _utc_now() -> datetime:
    return datetime.now(UTC)


class Executor:
    def __init__(
        self,
        *,
        handlers: Mapping[str, ToolHandler],
        sealer: ActionSealer,
        audit: AuditLog,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._handlers = dict(handlers)
        self._sealer = sealer
        self._audit_log = audit
        self._clock = clock

    async def execute(self, action: AuthorizedAction) -> ExecutionResult:
        """Run one action. If the audit log cannot record the start, nothing runs."""
        if not self._sealer.is_genuine(action):
            return await self._reject(action, "forged_action")
        handler = self._handlers.get(action.call.spec.name)
        if handler is None:
            return await self._reject(action, "no_handler")

        arguments = action.call.spec.args_model.model_validate(action.call.arguments)
        await self._audit("execution_started", action)
        try:
            output = await handler(arguments, action.call.idempotency_key)
        except Exception as exc:  # boundary: any handler error becomes a failed result
            reason = type(exc).__name__
            log.warning("executor.handler_failed", tool=action.call.spec.name, exc_info=True)
            await self._audit("execution_failed", action, reason)
            return ExecutionResult(status=ExecutionStatus.FAILED, reason=reason)
        await self._audit("execution_succeeded", action)
        return ExecutionResult(status=ExecutionStatus.SUCCEEDED, output=output)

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
