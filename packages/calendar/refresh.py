"""Automatic refresh: this month and next for every live connection, once per slot, via the gate.

Off unless `CALENDAR_AUTO_REFRESH_MINUTES` is set. Connections that need sign-in, or are waiting
out a provider's Retry-After, are skipped; a failure on one connection never stops the others.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

import structlog
from pydantic import BaseModel, ConfigDict

from packages.calendar.fetch import request_fetch
from packages.calendar.models import (
    NEEDS_SIGN_IN,
    Connection,
    ConnectionStatus,
    month_key,
    next_month,
)
from packages.calendar.service import slot_key
from packages.calendar.store import CalendarStore
from packages.core.clock import utc_now
from packages.policy.executor import Executor
from packages.policy.gate import ActionGate

log = structlog.get_logger(__name__)

MIN_INTERVAL_SECONDS = 300  # a floor, so a typo cannot hammer a provider
SHUTDOWN_GRACE_SECONDS = 10.0


class RefreshTick(BaseModel):
    """What one tick did, as counts only."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    skipped: bool = False  # the previous tick was still running
    considered: int = 0
    waiting: int = 0
    fetched: int = 0
    refused: int = 0
    failed: int = 0


class AutoRefresher:
    def __init__(
        self,
        *,
        store: CalendarStore,
        gate: ActionGate,
        executor: Executor,
        owner_id: str,
        interval_seconds: int,
        clock: Callable[[], datetime] = utc_now,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._store = store
        self._gate = gate
        self._executor = executor
        self._owner_id = owner_id
        self._interval = max(interval_seconds, MIN_INTERVAL_SECONDS)
        self._clock = clock
        self._sleep = sleep
        self._running = asyncio.Lock()

    @property
    def interval_seconds(self) -> int:
        return self._interval

    async def _waiting(self, connection: Connection, now: datetime) -> bool:
        if connection.status is not ConnectionStatus.RATE_LIMITED:
            return False
        last = await self._store.last_fetch(connection.id)
        if last is None or last.retry_after_seconds is None:
            return False
        return now < last.finished_at + timedelta(seconds=last.retry_after_seconds)

    async def run_once(self) -> RefreshTick:
        if self._running.locked():
            return RefreshTick(skipped=True)
        async with self._running:
            return await self._tick()

    async def _tick(self) -> RefreshTick:
        considered = waiting = fetched = refused = failed = 0
        now = self._clock()
        this_month = now.date().replace(day=1)
        months = (month_key(this_month), month_key(next_month(this_month)))
        try:
            connections = await self._store.list_connections()
        except Exception as exc:  # boundary: an unreadable store ends the tick, not the loop
            log.warning("calendar.refresh_list_failed", error_type=type(exc).__name__)
            return RefreshTick(failed=1)
        for connection in connections:
            skip = connection.status is ConnectionStatus.DISCONNECTED or connection.is_demo
            if skip or connection.status in NEEDS_SIGN_IN:
                continue
            considered += 1
            try:
                if await self._waiting(connection, now):
                    waiting += 1
                    continue
                for month in months:
                    report = await request_fetch(
                        gate=self._gate,
                        executor=self._executor,
                        owner_id=self._owner_id,
                        connection_id=connection.id,
                        month=month,
                        idempotency_key=slot_key("auto", connection.id, month, now, self._interval),
                    )
                    if report.outcome == "refused":
                        refused += 1
                    elif report.outcome == "ok":
                        fetched += 1
                    else:
                        failed += 1
                        break  # the connection's status now says why; try again next slot
            except Exception as exc:  # boundary: one connection never stops the others
                failed += 1
                log.warning("calendar.refresh_failed", error_type=type(exc).__name__)
        return RefreshTick(
            considered=considered, waiting=waiting, fetched=fetched, refused=refused, failed=failed
        )

    def start(self) -> Callable[[], Awaitable[Callable[[], Awaitable[None]]]]:
        """A lifespan starter: begins the loop and returns the function that stops it."""

        async def starter() -> Callable[[], Awaitable[None]]:
            stop = asyncio.Event()
            task = asyncio.create_task(self.run(stop))

            async def stopper() -> None:
                stop.set()
                await asyncio.wait({task}, timeout=SHUTDOWN_GRACE_SECONDS)
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)

            return stopper

        return starter

    async def run(self, stop: asyncio.Event) -> None:
        """Tick at the start and then at each slot boundary, until stopped."""
        while not stop.is_set():
            await self.run_once()
            wait = self._interval - (int(self._clock().timestamp()) % self._interval)
            sleeper = asyncio.ensure_future(self._sleep(wait))
            stopper = asyncio.ensure_future(stop.wait())
            _done, pending = await asyncio.wait(
                {sleeper, stopper}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(sleeper, stopper, return_exceptions=True)
