"""In-memory CalendarStore for tests and the demo. Same contract as the SQL store.

Each method yields to the event loop first so tests can interleave callers; the work after that has
no further await, which makes it atomic. `fail_on` makes named methods raise ("*" for all), to
stand in for a database that cannot be read.
"""

import asyncio
from collections.abc import Collection, Sequence
from datetime import datetime
from uuid import UUID

from packages.calendar.models import (
    CalendarEvent,
    CalendarSource,
    Connection,
    ConnectionStatus,
    FetchOutcome,
    MonthFetch,
    Provider,
)
from packages.calendar.store import (
    ConnectionUnavailableError,
    DuplicateConnectionError,
    DuplicateFetchKeyError,
)

_EventKey = tuple[UUID, UUID, str, str]  # connection, calendar, month, provider event id


class StoreUnavailableError(Exception):
    """Raised by a store told to fail."""


def _sort_key(event: CalendarEvent) -> str:
    if event.starts_at is not None:
        return event.starts_at.isoformat()
    return f"{event.start_date}T00:00:00+00:00"


class InMemoryCalendarStore:
    def __init__(self) -> None:
        self._connections: dict[UUID, Connection] = {}
        self._subjects: dict[UUID, tuple[Provider, str]] = {}
        self._sources: dict[UUID, CalendarSource] = {}
        self._events: dict[_EventKey, tuple[CalendarEvent, bool]] = {}  # (event, removed)
        self._fetches: list[tuple[MonthFetch, str]] = []
        self.fail_on: set[str] = set()
        self._gone: set[UUID] = set()  # sources missing from the latest listing

    async def _enter(self, method: str) -> None:
        await asyncio.sleep(0)
        if method in self.fail_on or "*" in self.fail_on:
            raise StoreUnavailableError

    def _live(self, connection_id: UUID) -> Connection:
        connection = self._connections.get(connection_id)
        if connection is None or connection.status is ConnectionStatus.DISCONNECTED:
            raise ConnectionUnavailableError
        return connection

    # --- connections ------------------------------------------------------------------------

    async def add_connection(self, connection: Connection, *, subject: str) -> None:
        await self._enter("add_connection")
        if connection.id in self._connections or (connection.provider, subject) in set(
            self._subjects.values()
        ):
            raise DuplicateConnectionError
        self._connections[connection.id] = connection
        self._subjects[connection.id] = (connection.provider, subject)

    async def get_connection(self, connection_id: UUID) -> Connection | None:
        await self._enter("get_connection")
        return self._connections.get(connection_id)

    async def connection_for_subject(self, provider: Provider, subject: str) -> Connection | None:
        await self._enter("connection_for_subject")
        for connection_id, identity in self._subjects.items():
            if identity == (provider, subject):
                return self._connections[connection_id]
        return None

    async def subject_of(self, connection_id: UUID) -> str | None:
        await self._enter("subject_of")
        identity = self._subjects.get(connection_id)
        return None if identity is None else identity[1]

    async def list_connections(self) -> list[Connection]:
        await self._enter("list_connections")
        return sorted(self._connections.values(), key=lambda c: (c.created_at, str(c.id)))

    async def update_connection(
        self,
        connection_id: UUID,
        *,
        at: datetime,
        status: ConnectionStatus | None = None,
        email: str | None = None,
        label: str | None = None,
    ) -> None:
        await self._enter("update_connection")
        connection = self._connections.get(connection_id)
        if connection is None:
            return
        changes: dict[str, object] = {"updated_at": at}
        if status is not None:
            changes["status"] = status
        if email is not None:
            changes["email"] = email
        if label is not None:
            changes["label"] = label
        self._connections[connection_id] = Connection.model_validate(
            {**connection.model_dump(), **changes}
        )

    async def disconnect(self, connection_id: UUID, *, at: datetime) -> None:
        await self._enter("disconnect")
        connection = self._connections.get(connection_id)
        if connection is None:
            return
        self._connections[connection_id] = connection.model_copy(
            update={"status": ConnectionStatus.DISCONNECTED, "updated_at": at}
        )
        for key, (event, _removed) in list(self._events.items()):
            if key[0] == connection_id:
                self._events[key] = (event, True)

    # --- calendars --------------------------------------------------------------------------

    async def upsert_sources(
        self, connection_id: UUID, sources: Sequence[CalendarSource], *, at: datetime
    ) -> list[CalendarSource]:
        await self._enter("upsert_sources")
        self._live(connection_id)
        stored: list[CalendarSource] = []
        for source in sources:
            if source.connection_id != connection_id:
                raise ValueError("a source must belong to its connection")
            known = next(
                (
                    s
                    for s in self._sources.values()
                    if s.connection_id == connection_id
                    and s.provider_calendar_id == source.provider_calendar_id
                ),
                None,
            )
            kept = (
                source
                if known is None
                else known.model_copy(update={"name": source.name, "is_default": source.is_default})
            )
            self._sources[kept.id] = kept
            stored.append(kept)
        listed = {s.id for s in stored}
        self._gone -= listed
        self._gone |= {
            s.id for s in self._sources.values() if s.connection_id == connection_id
        } - listed
        return stored

    async def list_sources(self, connection_id: UUID) -> list[CalendarSource]:
        await self._enter("list_sources")
        return [
            s
            for s in self._sources.values()
            if s.connection_id == connection_id and s.id not in self._gone
        ]

    async def set_source_enabled(self, source_id: UUID, *, enabled: bool, at: datetime) -> None:
        await self._enter("set_source_enabled")
        source = self._sources.get(source_id)
        if source is not None:
            self._sources[source_id] = source.model_copy(update={"enabled": enabled})

    # --- months -----------------------------------------------------------------------------

    async def apply_month(
        self,
        connection_id: UUID,
        calendar_id: UUID,
        month: str,
        events: Sequence[CalendarEvent],
    ) -> None:
        await self._enter("apply_month")
        self._live(connection_id)
        source = self._sources.get(calendar_id)
        if source is None or source.connection_id != connection_id:
            raise ValueError("a month's calendar must belong to its connection")
        fresh: dict[_EventKey, CalendarEvent] = {}
        for event in events:
            if event.connection_id != connection_id or event.calendar_id != calendar_id:
                raise ValueError("an event must belong to the calendar being applied")
            fresh[(connection_id, calendar_id, month, event.provider_event_id)] = event
        for key, (event, _removed) in list(self._events.items()):
            if key[:3] == (connection_id, calendar_id, month) and key not in fresh:
                self._events[key] = (event, True)
        for key, event in fresh.items():
            self._events[key] = (event, False)

    async def month_events(
        self, connection_ids: Collection[UUID], month: str
    ) -> list[CalendarEvent]:
        await self._enter("month_events")
        wanted = set(connection_ids)
        found = [
            event
            for key, (event, removed) in self._events.items()
            if key[0] in wanted and key[2] == month and not removed
        ]
        return sorted(found, key=_sort_key)

    async def events_between(
        self, connection_ids: Collection[UUID], start: datetime, end: datetime
    ) -> list[CalendarEvent]:
        await self._enter("events_between")
        wanted = set(connection_ids)
        unique: dict[tuple[UUID, UUID, str], CalendarEvent] = {}
        for key, (event, removed) in self._events.items():
            if key[0] in wanted and not removed and event.overlaps(start, end):
                unique[event.key] = event
        return sorted(unique.values(), key=_sort_key)

    async def record_fetch(
        self, fetch: MonthFetch, status: ConnectionStatus, *, idempotency_key: str
    ) -> None:
        await self._enter("record_fetch")
        if any(key == idempotency_key for _, key in self._fetches):
            raise DuplicateFetchKeyError
        connection = self._live(fetch.connection_id)
        self._fetches.append((fetch, idempotency_key))
        self._connections[connection.id] = connection.model_copy(
            update={"status": status, "updated_at": fetch.finished_at}
        )

    async def fetch_by_key(self, idempotency_key: str) -> MonthFetch | None:
        await self._enter("fetch_by_key")
        return next((f for f, key in self._fetches if key == idempotency_key), None)

    async def last_fetch(
        self, connection_id: UUID, month: str | None = None, *, ok_only: bool = False
    ) -> MonthFetch | None:
        await self._enter("last_fetch")
        found = [
            f
            for f, _ in self._fetches
            if f.connection_id == connection_id
            and (month is None or f.month == month)
            and (not ok_only or f.outcome is FetchOutcome.OK)
        ]
        return max(found, key=lambda f: f.finished_at, default=None)
