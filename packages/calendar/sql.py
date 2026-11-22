"""Postgres CalendarStore. Each call is one short transaction.

The application role has no DELETE (migration 0015), so "removal" is always a flag.
"""

from collections.abc import Collection, Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, DateTime, and_, func, insert, select, true, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from packages.calendar.db import (
    calendar_connections_table,
    calendar_month_events_table,
    calendar_month_fetches_table,
    calendar_sources_table,
)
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
from packages.calendar.untrusted import UntrustedText

_CONN = calendar_connections_table.c
_SRC = calendar_sources_table.c
_EVT = calendar_month_events_table.c
_FETCH = calendar_month_fetches_table.c

# Columns the next fetch of a month refreshes on a stored event (the key columns stay).
_REFRESHED = (
    "series_id",
    "title",
    "location",
    "organizer",
    "attendees",
    "all_day",
    "starts_at",
    "ends_at",
    "start_date",
    "end_date",
    "time_zone",
    "web_link",
    "meeting_link",
    "removed",
)


def _start_instant() -> ColumnElement[datetime]:
    """When an event starts; all-day events count from 00:00 UTC of their first day."""
    return func.coalesce(
        _EVT.starts_at, func.timezone("UTC", _EVT.start_date), type_=DateTime(timezone=True)
    )


def _end_instant() -> ColumnElement[datetime]:
    return func.coalesce(
        _EVT.ends_at, func.timezone("UTC", _EVT.end_date), type_=DateTime(timezone=True)
    )


def _connection(row: Mapping[Any, Any]) -> Connection:
    return Connection(
        id=row["id"],
        provider=row["provider"],
        label=row["label"],
        kind=row["kind"],
        email=row["email"],
        status=ConnectionStatus(row["status"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _source(row: Mapping[Any, Any]) -> CalendarSource:
    return CalendarSource(
        id=row["id"],
        connection_id=row["connection_id"],
        provider_calendar_id=row["provider_calendar_id"],
        name=UntrustedText(row["name"]),
        is_default=row["is_default"],
        enabled=row["enabled"],
    )


def _untrusted(value: str | None) -> UntrustedText | None:
    return None if value is None else UntrustedText(value)


def _event_row(event: CalendarEvent, month: str) -> dict[str, Any]:
    return {
        "id": uuid4(),
        "connection_id": event.connection_id,
        "calendar_id": event.calendar_id,
        "month": month,
        "provider_event_id": event.provider_event_id,
        "series_id": event.series_id,
        "title": event.title.reveal(),
        "location": None if event.location is None else event.location.reveal(),
        "organizer": None if event.organizer is None else event.organizer.reveal(),
        "attendees": [a.reveal() for a in event.attendees],
        "all_day": event.all_day,
        "starts_at": event.starts_at,
        "ends_at": event.ends_at,
        "start_date": event.start_date,
        "end_date": event.end_date,
        "time_zone": event.time_zone,
        "web_link": event.web_link,
        "meeting_link": event.meeting_link,
        "removed": False,
    }


def _event(row: Mapping[Any, Any]) -> CalendarEvent:
    return CalendarEvent(
        connection_id=row["connection_id"],
        calendar_id=row["calendar_id"],
        provider_event_id=row["provider_event_id"],
        series_id=row["series_id"],
        title=UntrustedText(row["title"]),
        location=_untrusted(row["location"]),
        organizer=_untrusted(row["organizer"]),
        attendees=tuple(UntrustedText(a) for a in row["attendees"]),
        all_day=row["all_day"],
        starts_at=row["starts_at"],
        ends_at=row["ends_at"],
        start_date=row["start_date"],
        end_date=row["end_date"],
        time_zone=row["time_zone"],
        web_link=row["web_link"],
        meeting_link=row["meeting_link"],
    )


def _fetch(row: Mapping[Any, Any]) -> MonthFetch:
    return MonthFetch(
        connection_id=row["connection_id"],
        month=row["month"],
        outcome=FetchOutcome(row["outcome"]),
        fetched=row["fetched"],
        retry_after_seconds=row["retry_after_seconds"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
    )


async def _require_live(connection: AsyncConnection, connection_id: UUID) -> None:
    """Lock the connection row for this transaction; refuse a missing or disconnected one.

    The lock makes a concurrent disconnect wait, so a fetch can never write after it."""
    status = (
        await connection.execute(
            select(_CONN.status).where(_CONN.id == connection_id).with_for_update()
        )
    ).scalar_one_or_none()
    if status is None or status == ConnectionStatus.DISCONNECTED.value:
        raise ConnectionUnavailableError


class SqlCalendarStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    # --- connections ------------------------------------------------------------------------

    async def add_connection(self, connection: Connection, *, subject: str) -> None:
        try:
            async with self._engine.begin() as db:
                await db.execute(
                    insert(calendar_connections_table).values(
                        id=connection.id,
                        provider=connection.provider,
                        subject=subject,
                        label=connection.label,
                        kind=connection.kind,
                        email=connection.email,
                        status=connection.status.value,
                        created_at=connection.created_at,
                        updated_at=connection.updated_at,
                    )
                )
        except IntegrityError:
            raise DuplicateConnectionError from None

    async def get_connection(self, connection_id: UUID) -> Connection | None:
        async with self._engine.connect() as db:
            row = (
                (
                    await db.execute(
                        select(calendar_connections_table).where(_CONN.id == connection_id)
                    )
                )
                .mappings()
                .first()
            )
        return None if row is None else _connection(row)

    async def connection_for_subject(self, provider: Provider, subject: str) -> Connection | None:
        async with self._engine.connect() as db:
            row = (
                (
                    await db.execute(
                        select(calendar_connections_table).where(
                            _CONN.provider == provider, _CONN.subject == subject
                        )
                    )
                )
                .mappings()
                .first()
            )
        return None if row is None else _connection(row)

    async def subject_of(self, connection_id: UUID) -> str | None:
        async with self._engine.connect() as db:
            return (
                await db.execute(select(_CONN.subject).where(_CONN.id == connection_id))
            ).scalar_one_or_none()

    async def list_connections(self) -> list[Connection]:
        async with self._engine.connect() as db:
            rows = (
                (
                    await db.execute(
                        select(calendar_connections_table).order_by(_CONN.created_at, _CONN.id)
                    )
                )
                .mappings()
                .all()
            )
        return [_connection(row) for row in rows]

    async def update_connection(
        self,
        connection_id: UUID,
        *,
        at: datetime,
        status: ConnectionStatus | None = None,
        email: str | None = None,
        label: str | None = None,
    ) -> None:
        values: dict[str, Any] = {"updated_at": at}
        if status is not None:
            values["status"] = status.value
        if email is not None:
            values["email"] = email
        if label is not None:
            values["label"] = label
        async with self._engine.begin() as db:
            await db.execute(
                update(calendar_connections_table).where(_CONN.id == connection_id).values(values)
            )

    async def disconnect(self, connection_id: UUID, *, at: datetime) -> None:
        async with self._engine.begin() as db:
            await db.execute(
                update(calendar_connections_table)
                .where(_CONN.id == connection_id)
                .values(status=ConnectionStatus.DISCONNECTED.value, updated_at=at)
            )
            await db.execute(
                update(calendar_month_events_table)
                .where(_EVT.connection_id == connection_id, _EVT.removed.is_(False))
                .values(removed=True)
            )

    # --- calendars --------------------------------------------------------------------------

    async def upsert_sources(
        self, connection_id: UUID, sources: Sequence[CalendarSource], *, at: datetime
    ) -> list[CalendarSource]:
        if any(s.connection_id != connection_id for s in sources):
            raise ValueError("a source must belong to its connection")
        async with self._engine.begin() as db:
            await _require_live(db, connection_id)
            if sources:
                statement = pg_insert(calendar_sources_table).values(
                    [
                        {
                            "id": s.id,
                            "connection_id": connection_id,
                            "provider_calendar_id": s.provider_calendar_id,
                            "name": s.name.reveal(),
                            "is_default": s.is_default,
                            "enabled": s.enabled,
                            "created_at": at,
                            "updated_at": at,
                        }
                        for s in sources
                    ]
                )
                await db.execute(
                    statement.on_conflict_do_update(
                        constraint="uq_calendar_sources_provider_id",
                        set_={
                            "name": statement.excluded.name,
                            "is_default": statement.excluded.is_default,
                            "available": true(),
                            "updated_at": statement.excluded.updated_at,
                        },
                    )
                )
            wanted = [s.provider_calendar_id for s in sources]
            # the listing is complete: a calendar it no longer has was removed upstream
            await db.execute(
                update(calendar_sources_table)
                .where(
                    _SRC.connection_id == connection_id,
                    _SRC.available.is_(True),
                    _SRC.provider_calendar_id.not_in(wanted) if wanted else true(),
                )
                .values(available=False, updated_at=at)
            )
            rows = (
                (
                    await db.execute(
                        select(calendar_sources_table).where(
                            _SRC.connection_id == connection_id,
                            _SRC.provider_calendar_id.in_(wanted),
                        )
                    )
                )
                .mappings()
                .all()
            )
        by_provider = {row["provider_calendar_id"]: _source(row) for row in rows}
        return [by_provider[p] for p in wanted]

    async def list_sources(self, connection_id: UUID) -> list[CalendarSource]:
        async with self._engine.connect() as db:
            rows = (
                (
                    await db.execute(
                        select(calendar_sources_table)
                        .where(_SRC.connection_id == connection_id, _SRC.available.is_(True))
                        .order_by(_SRC.is_default.desc(), _SRC.name, _SRC.id)
                    )
                )
                .mappings()
                .all()
            )
        return [_source(row) for row in rows]

    async def set_source_enabled(self, source_id: UUID, *, enabled: bool, at: datetime) -> None:
        async with self._engine.begin() as db:
            await db.execute(
                update(calendar_sources_table)
                .where(_SRC.id == source_id)
                .values(enabled=enabled, updated_at=at)
            )

    # --- months -----------------------------------------------------------------------------

    async def apply_month(
        self,
        connection_id: UUID,
        calendar_id: UUID,
        month: str,
        events: Sequence[CalendarEvent],
    ) -> None:
        if any(e.connection_id != connection_id or e.calendar_id != calendar_id for e in events):
            raise ValueError("an event must belong to the calendar being applied")
        keep = [e.provider_event_id for e in events]
        async with self._engine.begin() as db:
            await _require_live(db, connection_id)
            if events:
                statement = pg_insert(calendar_month_events_table).values(
                    [_event_row(e, month) for e in events]
                )
                await db.execute(
                    statement.on_conflict_do_update(
                        constraint="uq_calendar_month_events_key",
                        set_={name: statement.excluded[name] for name in _REFRESHED},
                    )
                )
            await db.execute(
                update(calendar_month_events_table)
                .where(
                    _EVT.connection_id == connection_id,
                    _EVT.calendar_id == calendar_id,
                    _EVT.month == month,
                    _EVT.removed.is_(False),
                    _EVT.provider_event_id.not_in(keep) if keep else true(),
                )
                .values(removed=True)
            )

    async def month_events(
        self, connection_ids: Collection[UUID], month: str
    ) -> list[CalendarEvent]:
        if not connection_ids:
            return []
        async with self._engine.connect() as db:
            rows = (
                (
                    await db.execute(
                        select(calendar_month_events_table)
                        .where(
                            _EVT.connection_id.in_(list(connection_ids)),
                            _EVT.month == month,
                            _EVT.removed.is_(False),
                        )
                        .order_by(_start_instant(), _EVT.provider_event_id)
                    )
                )
                .mappings()
                .all()
            )
        return [_event(row) for row in rows]

    async def events_between(
        self, connection_ids: Collection[UUID], start: datetime, end: datetime
    ) -> list[CalendarEvent]:
        if not connection_ids:
            return []
        async with self._engine.connect() as db:
            rows = (
                (
                    await db.execute(
                        select(calendar_month_events_table)
                        .where(
                            _EVT.connection_id.in_(list(connection_ids)),
                            _EVT.removed.is_(False),
                            and_(_start_instant() < end, _end_instant() >= start),
                        )
                        .order_by(_start_instant(), _EVT.provider_event_id, _EVT.month.desc())
                    )
                )
                .mappings()
                .all()
            )
        unique: dict[tuple[UUID, UUID, str], CalendarEvent] = {}
        for row in rows:
            event = _event(row)
            if event.overlaps(start, end):  # the precise rule, shared with the memory store
                unique.setdefault(event.key, event)
        return list(unique.values())

    async def record_fetch(
        self, fetch: MonthFetch, status: ConnectionStatus, *, idempotency_key: str
    ) -> None:
        try:
            async with self._engine.begin() as db:
                await _require_live(db, fetch.connection_id)
                await db.execute(
                    insert(calendar_month_fetches_table).values(
                        connection_id=fetch.connection_id,
                        month=fetch.month,
                        outcome=fetch.outcome.value,
                        fetched=fetch.fetched,
                        retry_after_seconds=fetch.retry_after_seconds,
                        started_at=fetch.started_at,
                        finished_at=fetch.finished_at,
                        idempotency_key=idempotency_key,
                    )
                )
                await db.execute(
                    update(calendar_connections_table)
                    .where(_CONN.id == fetch.connection_id)
                    .values(status=status.value, updated_at=fetch.finished_at)
                )
        except IntegrityError:
            raise DuplicateFetchKeyError from None

    async def fetch_by_key(self, idempotency_key: str) -> MonthFetch | None:
        async with self._engine.connect() as db:
            row = (
                (
                    await db.execute(
                        select(calendar_month_fetches_table).where(
                            _FETCH.idempotency_key == idempotency_key
                        )
                    )
                )
                .mappings()
                .first()
            )
        return None if row is None else _fetch(row)

    async def last_fetch(
        self, connection_id: UUID, month: str | None = None, *, ok_only: bool = False
    ) -> MonthFetch | None:
        query = select(calendar_month_fetches_table).where(_FETCH.connection_id == connection_id)
        if month is not None:
            query = query.where(_FETCH.month == month)
        if ok_only:
            query = query.where(_FETCH.outcome == FetchOutcome.OK.value)
        async with self._engine.connect() as db:
            row = (
                (await db.execute(query.order_by(_FETCH.finished_at.desc(), _FETCH.id.desc())))
                .mappings()
                .first()
            )
        return None if row is None else _fetch(row)
