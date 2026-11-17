"""calendar.sync: read one account's calendars from its provider into the local tables.

It is an `external_read` tool: it reads from a provider and writes only to this application's own
calendar tables, never to the provider. It runs through `ActionGate` and `Executor` like every
tool, so each request is audited, and it is allowed without approval only because the owner API
names it in the policy engine's `external_read_allowlist`. It is mounted in the owner API's gate
registry only, never the proposer's: a model cannot start a sync.

What the audit shows. The tool's only argument is the account id, so the audit fingerprint (a hash
of the tool name and arguments) identifies the account, and the `calendar_syncs` row carries the
account id and the request's idempotency key. A sync that ran and recorded an outcome (even `error`)
is audited `execution_succeeded`; the `calendar_syncs` row is the authoritative outcome. A sync that
could not run or could not be recorded raises, and is audited `execution_failed` with the exception
type only. Nothing here logs or returns a message, a token, a URL or event text.
"""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from packages.core.clock import utc_now
from packages.integrations.outlook.models import (
    AccountStatus,
    CalendarAccount,
    SyncOutcome,
    SyncResult,
)
from packages.integrations.outlook.provider import (
    CalendarProvider,
    ConsentRequiredError,
    RateLimitedError,
    SignInExpiredError,
)
from packages.integrations.outlook.store import (
    AccountUnavailableError,
    CalendarStore,
    DuplicateSyncKeyError,
)
from packages.policy.executor import ExecutionStatus, Executor
from packages.policy.gate import ActionGate
from packages.tools.calls import ToolCall
from packages.tools.registry import RiskTier, ToolSpec

SYNC_BACK = timedelta(days=7)  # how far back each sync reads
SYNC_FORWARD = timedelta(days=30)  # and how far ahead; the window is aligned to UTC midnight


class CalendarSyncArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: UUID


CALENDAR_SYNC = ToolSpec(
    name="calendar.sync",
    description=(
        "Read one connected calendar account's enabled calendars into the local calendar tables. "
        "Reads only; nothing is sent to a calendar."
    ),
    risk_tier=RiskTier.EXTERNAL_READ,
    args_model=CalendarSyncArgs,
)


class SyncInconclusiveError(Exception):
    """The sync could not be read back or recorded, so nobody knows how it ended. No message."""


class AccountNotSyncableError(Exception):
    """The account is missing or disconnected. No message."""


class ProviderUnavailableError(Exception):
    """No provider is configured for this kind of account (for example, no sign-in yet)."""


class SyncKeyConflictError(Exception):
    """The idempotency key was already used for a different account."""


ProviderResolver = Callable[[CalendarAccount], CalendarProvider | None]

ReportOutcome = Literal[
    "ok", "rate_limited", "expired", "consent_required", "error", "inconclusive", "refused"
]

# These end a request before it ran: the gate refused it, or the sync could not start.
_REFUSALS = frozenset(
    {
        AccountNotSyncableError.__name__,
        ProviderUnavailableError.__name__,
        SyncKeyConflictError.__name__,
    }
)


class SyncReport(BaseModel):
    """What a caller learns about a request. Reason codes only: never arguments or messages."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    outcome: ReportOutcome
    reason: str | None = None  # why it was refused or inconclusive
    fetched: int = 0
    calendars: int | None = 0  # None on a replay: the stored row does not keep the count
    retry_after_seconds: int | None = None
    replayed: bool = False


def _report_from(result: SyncResult, *, replayed: bool, calendars: int | None) -> SyncReport:
    return SyncReport(
        outcome=result.outcome.value,
        fetched=result.fetched,
        calendars=calendars,
        retry_after_seconds=result.retry_after_seconds,
        replayed=replayed,
    )


def _failure(error: Exception) -> tuple[SyncOutcome, AccountStatus, int | None]:
    """How a provider failure is recorded. Anything unexpected is a plain `error`."""
    if isinstance(error, RateLimitedError):
        return SyncOutcome.RATE_LIMITED, AccountStatus.RATE_LIMITED, error.retry_after_seconds
    if isinstance(error, SignInExpiredError):
        return SyncOutcome.EXPIRED, AccountStatus.EXPIRED, None
    if isinstance(error, ConsentRequiredError):
        return SyncOutcome.CONSENT_REQUIRED, AccountStatus.CONSENT_REQUIRED, None
    return SyncOutcome.ERROR, AccountStatus.ERROR, None


class CalendarSyncHandler:
    """The tool handler. Run only through the executor; a replayed key reads the stored row."""

    def __init__(
        self,
        store: CalendarStore,
        resolve: ProviderResolver,
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._store = store
        self._resolve = resolve
        self._clock = clock
        self._locks: dict[UUID, asyncio.Lock] = {}  # one sync per account at a time, per process

    async def __call__(self, arguments: BaseModel, idempotency_key: str | None) -> dict[str, Any]:
        if idempotency_key is None:
            raise ValueError("calendar.sync needs an idempotency key")
        args = CalendarSyncArgs.model_validate(arguments.model_dump())
        lock = self._locks.setdefault(args.account_id, asyncio.Lock())
        async with lock:
            try:
                report = await self._sync(args.account_id, idempotency_key)
            except (AccountNotSyncableError, ProviderUnavailableError, SyncKeyConflictError):
                raise
            except Exception:
                # A store that cannot be read or written: the outcome is unknown, never "success".
                raise SyncInconclusiveError from None
        return report.model_dump()

    async def _replay(self, idempotency_key: str, account_id: UUID) -> SyncReport | None:
        stored = await self._store.sync_by_key(idempotency_key)
        if stored is None:
            return None
        if stored.account_id != account_id:
            raise SyncKeyConflictError
        return _report_from(stored, replayed=True, calendars=None)

    async def _sync(self, account_id: UUID, idempotency_key: str) -> SyncReport:
        replay = await self._replay(idempotency_key, account_id)
        if replay is not None:
            return replay
        account = await self._store.get_account(account_id)
        if account is None or account.status is AccountStatus.DISCONNECTED:
            raise AccountNotSyncableError
        provider = self._resolve(account)
        if provider is None:  # never a fallback to sample data
            raise ProviderUnavailableError

        started = self._clock()
        midnight = datetime.combine(started.date(), time(0), tzinfo=UTC)
        start, end = midnight - SYNC_BACK, midnight + SYNC_FORWARD
        outcome, status, retry_after, fetched, synced = await self._pull(
            provider, account, start, end, started
        )
        result = SyncResult(
            account_id=account_id,
            outcome=outcome,
            fetched=fetched,
            retry_after_seconds=retry_after,
            started_at=started,
            finished_at=max(started, self._clock()),
        )
        try:
            await self._store.finish_sync(
                result, status, idempotency_key=idempotency_key, at=result.finished_at
            )
        except AccountUnavailableError:
            raise AccountNotSyncableError from None
        except DuplicateSyncKeyError:
            # Another process recorded this request first: answer from its row, run nothing twice.
            lost = await self._replay(idempotency_key, account_id)
            if lost is None:
                raise SyncInconclusiveError from None
            return lost
        return _report_from(result, replayed=False, calendars=synced)

    async def _pull(
        self,
        provider: CalendarProvider,
        account: CalendarAccount,
        start: datetime,
        end: datetime,
        now: datetime,
    ) -> tuple[SyncOutcome, AccountStatus, int | None, int, int]:
        """Read each enabled calendar in turn. Returns (outcome, status, retry, fetched, calendars).

        A calendar's events are applied only after its fetch fully succeeded, so an error never
        hides anything; calendars finished before an error keep their changes.
        """
        fetched = synced = 0
        try:
            listed = await provider.calendars(account.id)
        except Exception as error:
            return (*_failure(error), fetched, synced)
        stored = await self._store.upsert_calendars(account.id, listed, at=now)
        for calendar in stored:
            if not calendar.enabled:  # the owner's choice beats the provider's listing
                continue
            try:
                events = await provider.events(account.id, calendar.id, start, end)
            except Exception as error:
                return (*_failure(error), fetched, synced)
            try:
                await self._store.apply_calendar_snapshot(
                    account.id, calendar.id, events, start=start, end=end
                )
            except AccountUnavailableError:  # disconnected meanwhile: the owner's choice stands
                raise AccountNotSyncableError from None
            fetched += len(events)
            synced += 1
        return SyncOutcome.OK, AccountStatus.CONNECTED, None, fetched, synced


async def request_sync(
    *,
    gate: ActionGate,
    executor: Executor,
    owner_id: str,
    account_id: UUID,
    idempotency_key: str,
) -> SyncReport:
    """Submit a sync through the gate and run it, and say how it went in reason codes only.

    The caller (slice 7's route) supplies the key; nothing here invents one.
    """
    call = ToolCall(
        tool=CALENDAR_SYNC.name,
        arguments={"account_id": str(account_id)},
        idempotency_key=idempotency_key,
    )
    outcome = await gate.submit(call, requested_by=owner_id)
    if outcome.action is None:
        return SyncReport(outcome="refused", reason=outcome.reason)
    result = await executor.execute(outcome.action)
    if result.status is ExecutionStatus.SUCCEEDED and result.output is not None:
        return SyncReport.model_validate(result.output)
    if result.status is ExecutionStatus.REJECTED or result.reason in _REFUSALS:
        return SyncReport(outcome="refused", reason=result.reason)
    return SyncReport(outcome="inconclusive", reason=result.reason)
