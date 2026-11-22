"""Months on demand: what the calendar view asks for, fetched per connection through the gate.

Opening a month fetches it for every live connection in parallel, unless that month was fetched
successfully in the last few minutes. Each connection is independent: one that needs sign-in, is
throttled or whose provider is down reports its own state, keeps its last good month, and never
delays or hides another's events. A fetch that outlives the deadline keeps running in the
background (a later view joins it) and the view shows that connection as `pending` with its stored
month. Each connection's events are read inside its own error boundary. Idempotency keys are
derived here, in code: a month viewed twice inside one freshness slot is one fetch.
"""

import asyncio
from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from packages.calendar.fetch import FetchReport, request_fetch
from packages.calendar.models import (
    NEEDS_SIGN_IN,
    CalendarEvent,
    Connection,
    ConnectionStatus,
    MonthFetch,
)
from packages.calendar.store import CalendarStore
from packages.core.clock import utc_now
from packages.policy.executor import Executor
from packages.policy.gate import ActionGate

FRESH_SECONDS = 300  # a month fetched this recently is served from the store
DEADLINE_SECONDS = 20.0  # longest one connection may hold up a view
MAX_KEY_PREFIX = 64

LoadState = Literal["fetched", "cached", "pending", "needs_sign_in", "failed"]


def slot_key(prefix: str, connection_id: UUID, month: str, now: datetime, seconds: int) -> str:
    """Stable per connection, month and time slot; well under the 128-character key limit."""
    return f"{prefix}:{connection_id}:{month}:{int(now.timestamp()) // seconds}"


@dataclass(frozen=True)
class ConnectionMonth:
    """How one connection's month was loaded. Codes and times only."""

    connection_id: UUID
    state: LoadState
    report: FetchReport | None  # None when nothing was fetched
    last_ok: MonthFetch | None  # when this month last loaded fully
    events: tuple[CalendarEvent, ...] = ()  # this connection's stored month


@dataclass(frozen=True)
class MonthView:
    month: str
    connections: list[ConnectionMonth]

    @property
    def events(self) -> list[CalendarEvent]:
        return [e for c in self.connections for e in c.events]


class MonthService:
    def __init__(
        self,
        *,
        store: CalendarStore,
        gate: ActionGate,
        executor: Executor,
        owner_id: str,
        clock: Callable[[], datetime] = utc_now,
        deadline_seconds: float = DEADLINE_SECONDS,
    ) -> None:
        self._store = store
        self._gate = gate
        self._executor = executor
        self._owner_id = owner_id
        self._clock = clock
        self._deadline = deadline_seconds
        self._running: dict[tuple[UUID, str, str | None], asyncio.Task[ConnectionMonth]] = {}

    async def settle(self) -> None:
        """Wait for fetches that outlived their view (tests and shutdown)."""
        while self._running:
            await asyncio.gather(*self._running.values(), return_exceptions=True)

    async def load(
        self,
        connections: Collection[Connection],
        month: str,
        *,
        refresh_key: str | None = None,
    ) -> MonthView:
        """Bring each connection's month up to date (best effort), then read it back.

        `refresh_key` (from an explicit Refresh press) fetches even a fresh month."""
        live = [c for c in connections if c.status is not ConnectionStatus.DISCONNECTED]
        loaded = await asyncio.gather(*(self._bounded(c, month, refresh_key) for c in live))
        return MonthView(month=month, connections=list(loaded))

    async def _bounded(
        self, connection: Connection, month: str, refresh_key: str | None
    ) -> ConnectionMonth:
        """This connection's load, cut off at the deadline, then its stored month."""
        key = (connection.id, month, refresh_key)
        task = self._running.get(key)
        if task is None:
            task = asyncio.create_task(self._one(connection, month, refresh_key))
            self._running[key] = task
            task.add_done_callback(lambda _t: self._running.pop(key, None))
        try:
            loaded = await asyncio.wait_for(asyncio.shield(task), self._deadline)
        except TimeoutError:
            last_ok = await self._last_ok(connection, month)
            loaded = ConnectionMonth(connection.id, "pending", None, last_ok)
        try:
            events = await self._store.month_events([connection.id], month)
        except Exception:  # boundary: an unreadable month fails only this connection
            return ConnectionMonth(connection.id, "failed", loaded.report, loaded.last_ok)
        return replace(loaded, events=tuple(events))

    async def _last_ok(self, connection: Connection, month: str) -> MonthFetch | None:
        try:
            return await self._store.last_fetch(connection.id, month, ok_only=True)
        except Exception:
            return None

    async def _one(
        self, connection: Connection, month: str, refresh_key: str | None
    ) -> ConnectionMonth:
        now = self._clock()
        try:
            last_ok = await self._store.last_fetch(connection.id, month, ok_only=True)
            if connection.status in NEEDS_SIGN_IN and refresh_key is None:
                return ConnectionMonth(connection.id, "needs_sign_in", None, last_ok)
            fresh = last_ok is not None and now - last_ok.finished_at < timedelta(
                seconds=FRESH_SECONDS
            )
            if fresh and refresh_key is None:
                return ConnectionMonth(connection.id, "cached", None, last_ok)
            key = (
                f"{refresh_key[:MAX_KEY_PREFIX]}:{connection.id}:{month}"
                if refresh_key is not None
                else slot_key("view", connection.id, month, now, FRESH_SECONDS)
            )
            report = await request_fetch(
                gate=self._gate,
                executor=self._executor,
                owner_id=self._owner_id,
                connection_id=connection.id,
                month=month,
                idempotency_key=key,
            )
            if report.outcome == "ok":
                last_ok = await self._store.last_fetch(connection.id, month, ok_only=True)
            state: LoadState = (
                "fetched"
                if report.outcome == "ok"
                else "needs_sign_in"
                if report.outcome in {"reconnect_required", "consent_required"}
                else "failed"
            )
            return ConnectionMonth(connection.id, state, report, last_ok)
        except Exception:  # boundary: one connection's failure never fails the others
            return ConnectionMonth(connection.id, "failed", None, None)
