"""calendar.fetch_month: read one connection's enabled calendars for one month into the local store.

It is an `external_read` tool: it reads from a provider and writes only to this application's own
calendar tables, never to the provider. Like every tool it runs through `ActionGate` and `Executor`,
so each request is audited; it runs without approval only because the owner API names it in the
policy engine's `external_read_allowlist`, and it is mounted in the gate registry only, never the
proposer's, so a model cannot start one.

The audit fingerprint is a hash of (connection id, month); the `calendar_month_fetches` row carries
the outcome and the request's idempotency key. A fetch that ran and recorded an outcome (even
`unavailable`) is `execution_succeeded`; one that could not run or be recorded raises and is
audited `execution_failed` with the exception type only. Nothing here logs or returns a message, a
token, a URL or event text.

Isolation: a fetch touches one connection. A connection whose sign-in expired, or whose provider is
down, records its own outcome; every other connection's months are untouched.
"""

import asyncio
from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator

from packages.calendar.models import (
    CalendarSource,
    Connection,
    ConnectionStatus,
    FetchOutcome,
    MonthFetch,
    month_key,
    month_window,
    parse_month,
    status_after,
)
from packages.calendar.provider import CalendarProvider, ProviderError, RateLimitedError
from packages.calendar.store import (
    CalendarStore,
    ConnectionUnavailableError,
    DuplicateFetchKeyError,
)
from packages.core.clock import utc_now
from packages.policy.executor import ExecutionStatus, Executor
from packages.policy.gate import ActionGate
from packages.tools.calls import ToolCall
from packages.tools.registry import RiskTier, ToolSpec


class FetchMonthArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connection_id: UUID
    month: str

    @field_validator("month")
    @classmethod
    def _month(cls, value: str) -> str:
        return month_key(parse_month(value))


CALENDAR_FETCH_MONTH = ToolSpec(
    name="calendar.fetch_month",
    description=(
        "Read one connected calendar account's enabled calendars for one month into the local "
        "calendar tables. Reads only; nothing is sent to a calendar."
    ),
    risk_tier=RiskTier.EXTERNAL_READ,
    args_model=FetchMonthArgs,
)


class FetchInconclusiveError(Exception):
    """The fetch could not be recorded or read back, so nobody knows how it ended."""


class ConnectionNotFetchableError(Exception):
    """The connection is missing or disconnected."""


class ProviderUnavailableError(Exception):
    """No provider is configured for this kind of connection (for example, no client id)."""


class FetchKeyConflictError(Exception):
    """The idempotency key was already used for a different connection or month."""


ProviderResolver = Callable[[Connection], CalendarProvider | None]
ReportOutcome = Literal[
    "ok",
    "rate_limited",
    "reconnect_required",
    "consent_required",
    "unavailable",
    "inconclusive",
    "refused",
]
_REFUSALS = frozenset(
    {
        ConnectionNotFetchableError.__name__,
        ProviderUnavailableError.__name__,
        FetchKeyConflictError.__name__,
    }
)


class FetchReport(BaseModel):
    """What a caller learns about one fetch request: codes and counts, never text."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    outcome: ReportOutcome
    reason: str | None = None  # why it was refused or inconclusive
    fetched: int = 0
    calendars: int | None = 0  # None on a replay: the row does not keep the count
    retry_after_seconds: int | None = None
    replayed: bool = False


def _report(fetch: MonthFetch, *, replayed: bool, calendars: int | None) -> FetchReport:
    return FetchReport(
        outcome=fetch.outcome.value,
        fetched=fetch.fetched,
        calendars=calendars,
        retry_after_seconds=fetch.retry_after_seconds,
        replayed=replayed,
    )


class FetchMonthHandler:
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
        self._locks: dict[UUID, asyncio.Lock] = {}  # one fetch per connection at a time

    async def __call__(self, arguments: BaseModel, idempotency_key: str | None) -> dict[str, Any]:
        if idempotency_key is None:
            raise ValueError("calendar.fetch_month needs an idempotency key")
        args = FetchMonthArgs.model_validate(arguments.model_dump())
        lock = self._locks.setdefault(args.connection_id, asyncio.Lock())
        async with lock:
            try:
                report = await self._fetch(args, idempotency_key)
            except (ConnectionNotFetchableError, ProviderUnavailableError, FetchKeyConflictError):
                raise
            except Exception:
                raise FetchInconclusiveError from None  # never reported as success
        return report.model_dump()

    async def _replay(self, key: str, args: FetchMonthArgs) -> FetchReport | None:
        stored = await self._store.fetch_by_key(key)
        if stored is None:
            return None
        if stored.connection_id != args.connection_id or stored.month != args.month:
            raise FetchKeyConflictError
        return _report(stored, replayed=True, calendars=None)

    async def _fetch(self, args: FetchMonthArgs, key: str) -> FetchReport:
        replay = await self._replay(key, args)
        if replay is not None:
            return replay
        connection = await self._store.get_connection(args.connection_id)
        if connection is None or connection.status is ConnectionStatus.DISCONNECTED:
            raise ConnectionNotFetchableError
        provider = self._resolve(connection)
        if provider is None:  # never a fallback to sample data
            raise ProviderUnavailableError

        started = self._clock()
        outcome, retry, fetched, calendars = await self._pull(provider, connection, args.month)
        fetch = MonthFetch(
            connection_id=connection.id,
            month=args.month,
            outcome=outcome,
            fetched=fetched,
            retry_after_seconds=retry,
            started_at=started,
            finished_at=max(started, self._clock()),
        )
        try:
            await self._store.record_fetch(fetch, status_after(outcome), idempotency_key=key)
        except ConnectionUnavailableError:
            raise ConnectionNotFetchableError from None
        except DuplicateFetchKeyError:
            lost = await self._replay(key, args)  # another process recorded this request first
            if lost is None:
                raise FetchInconclusiveError from None
            return lost
        return _report(fetch, replayed=False, calendars=calendars)

    async def _pull(
        self, provider: CalendarProvider, connection: Connection, month: str
    ) -> tuple[FetchOutcome, int | None, int, int]:
        """Read each enabled calendar in turn: (outcome, retry after, events, calendars).

        A calendar's month is replaced only after its own read fully succeeded, so a failure never
        hides anything; calendars finished before a failure keep their new month.
        """
        start, end = month_window(parse_month(month))
        fetched = done = 0
        try:
            listed = await provider.calendars(connection.id)
        except ProviderError as error:
            return (*_failure(error), fetched, done)
        sources: list[CalendarSource] = await self._store.upsert_sources(
            connection.id, listed, at=self._clock()
        )
        for source in sources:
            if not source.enabled:  # the owner's choice beats the provider's listing
                continue
            try:
                events = await provider.events(connection.id, source, start, end)
            except ProviderError as error:
                return (*_failure(error), fetched, done)
            try:
                await self._store.apply_month(connection.id, source.id, month, events)
            except ConnectionUnavailableError:  # disconnected meanwhile: the owner's choice stands
                raise ConnectionNotFetchableError from None
            fetched += len(events)
            done += 1
        return FetchOutcome.OK, None, fetched, done


def _failure(error: ProviderError) -> tuple[FetchOutcome, int | None]:
    retry = error.retry_after_seconds if isinstance(error, RateLimitedError) else None
    return error.outcome, retry


async def request_fetch(
    *,
    gate: ActionGate,
    executor: Executor,
    owner_id: str,
    connection_id: UUID,
    month: str,
    idempotency_key: str,
) -> FetchReport:
    """Submit one month fetch through the gate, run it, and report it in codes only."""
    call = ToolCall(
        tool=CALENDAR_FETCH_MONTH.name,
        arguments={"connection_id": str(connection_id), "month": month},
        idempotency_key=idempotency_key,
    )
    outcome = await gate.submit(call, requested_by=owner_id)
    if outcome.action is None:
        return FetchReport(outcome="refused", reason=outcome.reason)
    result = await executor.execute(outcome.action)
    if result.status is ExecutionStatus.SUCCEEDED and result.output is not None:
        return FetchReport.model_validate(result.output)
    if result.status is ExecutionStatus.REJECTED or result.reason in _REFUSALS:
        return FetchReport(outcome="refused", reason=result.reason)
    return FetchReport(outcome="inconclusive", reason=result.reason)
