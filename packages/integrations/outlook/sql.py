"""Postgres-backed CalendarStore. Each call runs in one short transaction.

The application role has no DELETE here (migration 0012), so "removal" is always a flag.
"""

from collections.abc import Collection, Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, DateTime, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from packages.integrations.outlook.db import (
    calendar_events_table,
    calendar_syncs_table,
    calendars_table,
    integration_accounts_table,
)
from packages.integrations.outlook.models import (
    AccountStatus,
    CalendarAccount,
    CalendarEvent,
    CalendarInfo,
    SyncOutcome,
    SyncResult,
)
from packages.integrations.outlook.store import AccountUnavailableError, DuplicateSyncKeyError
from packages.integrations.outlook.untrusted import UntrustedText

_ACCOUNT = integration_accounts_table.c
_CALENDAR = calendars_table.c
_EVENT = calendar_events_table.c
_SYNC = calendar_syncs_table.c

# Columns a sync may refresh on an event already stored (the key columns are fixed at insert).
_REFRESHED = (
    "series_id",
    "subject",
    "location",
    "organizer",
    "attendees",
    "all_day",
    "starts_at",
    "ends_at",
    "start_date",
    "end_date",
    "time_zone",
    "source_link",
    "fetched_at",
    "removed",
)


def _start_instant() -> ColumnElement[datetime]:
    """The instant an event starts: all-day events count from 00:00 UTC of their first day."""
    return func.coalesce(
        _EVENT.starts_at, func.timezone("UTC", _EVENT.start_date), type_=DateTime(timezone=True)
    )


def _account(row: Mapping[Any, Any]) -> CalendarAccount:
    return CalendarAccount(
        id=row["id"],
        provider=row["provider"],
        label=row["label"],
        tenant_kind=row["tenant_kind"],
        status=AccountStatus(row["status"]),
    )


def _calendar(row: Mapping[Any, Any]) -> CalendarInfo:
    return CalendarInfo(
        id=row["id"],
        account_id=row["account_id"],
        provider_calendar_id=row["provider_calendar_id"],
        name=UntrustedText(row["name"]),
        enabled=row["enabled"],
    )


def _untrusted(text: str | None) -> UntrustedText | None:
    return None if text is None else UntrustedText(text)


def _event_row(event: CalendarEvent) -> dict[str, Any]:
    return {
        "id": uuid4(),
        "account_id": event.account_id,
        "calendar_id": event.calendar_id,
        "provider_event_id": event.provider_event_id,
        "series_id": event.series_id,
        "subject": event.subject.reveal(),
        "location": None if event.location is None else event.location.reveal(),
        "organizer": None if event.organizer is None else event.organizer.reveal(),
        "attendees": [attendee.reveal() for attendee in event.attendees],
        "all_day": event.all_day,
        "starts_at": event.starts_at,
        "ends_at": event.ends_at,
        "start_date": event.start_date,
        "end_date": event.end_date,
        "time_zone": event.time_zone,
        "source_link": event.source_link,
        "fetched_at": event.fetched_at,
        "removed": event.removed,
    }


def _event(row: Mapping[Any, Any]) -> CalendarEvent:
    return CalendarEvent(
        account_id=row["account_id"],
        calendar_id=row["calendar_id"],
        provider_event_id=row["provider_event_id"],
        series_id=row["series_id"],
        subject=UntrustedText(row["subject"]),
        location=_untrusted(row["location"]),
        organizer=_untrusted(row["organizer"]),
        attendees=tuple(UntrustedText(name) for name in row["attendees"]),
        all_day=row["all_day"],
        starts_at=row["starts_at"],
        ends_at=row["ends_at"],
        start_date=row["start_date"],
        end_date=row["end_date"],
        time_zone=row["time_zone"],
        source_link=row["source_link"],
        fetched_at=row["fetched_at"],
        removed=row["removed"],
    )


def _sync_row(result: SyncResult) -> dict[str, Any]:
    return {
        "account_id": result.account_id,
        "outcome": result.outcome.value,
        "fetched": result.fetched,
        "retry_after_seconds": result.retry_after_seconds,
        "started_at": result.started_at,
        "finished_at": result.finished_at,
    }


def _sync(row: Mapping[Any, Any]) -> SyncResult:
    return SyncResult(
        account_id=row["account_id"],
        outcome=SyncOutcome(row["outcome"]),
        fetched=row["fetched"],
        retry_after_seconds=row["retry_after_seconds"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
    )


class SqlCalendarStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def add_account(
        self, account: CalendarAccount, *, msal_account_id: str | None, at: datetime
    ) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(
                insert(integration_accounts_table).values(
                    id=account.id,
                    provider=account.provider,
                    label=account.label,
                    tenant_kind=account.tenant_kind,
                    status=account.status.value,
                    msal_account_id=msal_account_id,
                    created_at=at,
                    updated_at=at,
                )
            )

    async def get_account(self, account_id: UUID) -> CalendarAccount | None:
        async with self._engine.connect() as connection:
            row = (
                (
                    await connection.execute(
                        select(integration_accounts_table).where(_ACCOUNT.id == account_id)
                    )
                )
                .mappings()
                .first()
            )
        return None if row is None else _account(row)

    async def list_accounts(self) -> list[CalendarAccount]:
        async with self._engine.connect() as connection:
            rows = (
                (
                    await connection.execute(
                        select(integration_accounts_table).order_by(
                            _ACCOUNT.created_at, _ACCOUNT.id
                        )
                    )
                )
                .mappings()
                .all()
            )
        return [_account(row) for row in rows]

    async def account_for_sign_in(
        self, provider: str, msal_account_id: str
    ) -> CalendarAccount | None:
        async with self._engine.connect() as connection:
            row = (
                (
                    await connection.execute(
                        select(integration_accounts_table).where(
                            _ACCOUNT.provider == provider,
                            _ACCOUNT.msal_account_id == msal_account_id,
                        )
                    )
                )
                .mappings()
                .first()
            )
        return None if row is None else _account(row)

    async def msal_account_id(self, account_id: UUID) -> str | None:
        async with self._engine.connect() as connection:
            value = (
                await connection.execute(
                    select(_ACCOUNT.msal_account_id).where(_ACCOUNT.id == account_id)
                )
            ).scalar_one_or_none()
        return value

    async def set_account_status(
        self, account_id: UUID, status: AccountStatus, *, at: datetime
    ) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(
                update(integration_accounts_table)
                .where(_ACCOUNT.id == account_id)
                .values(status=status.value, updated_at=at)
            )

    async def disconnect_account(self, account_id: UUID, *, at: datetime) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(
                update(integration_accounts_table)
                .where(_ACCOUNT.id == account_id)
                .values(status=AccountStatus.DISCONNECTED.value, updated_at=at)
            )
            await connection.execute(
                update(calendar_events_table)
                .where(_EVENT.account_id == account_id, _EVENT.removed.is_(False))
                .values(removed=True)
            )

    async def upsert_calendars(
        self, account_id: UUID, calendars: Sequence[CalendarInfo], *, at: datetime
    ) -> list[CalendarInfo]:
        if not calendars:
            return []
        rows = [
            {
                "id": calendar.id,
                "account_id": account_id,
                "provider_calendar_id": calendar.provider_calendar_id,
                "name": calendar.name.reveal(),
                "enabled": calendar.enabled,
                "created_at": at,
                "updated_at": at,
            }
            for calendar in calendars
        ]
        statement = pg_insert(calendars_table).values(rows)
        statement = statement.on_conflict_do_update(
            constraint="uq_calendars_provider_id",
            set_={"name": statement.excluded.name, "updated_at": statement.excluded.updated_at},
        ).returning(*calendars_table.c)
        async with self._engine.begin() as connection:
            stored = {
                row["provider_calendar_id"]: _calendar(row)
                for row in (await connection.execute(statement)).mappings()
            }
        return [stored[calendar.provider_calendar_id] for calendar in calendars]

    async def list_calendars(self, account_id: UUID) -> list[CalendarInfo]:
        async with self._engine.connect() as connection:
            rows = (
                (
                    await connection.execute(
                        select(calendars_table)
                        .where(_CALENDAR.account_id == account_id)
                        .order_by(_CALENDAR.created_at, _CALENDAR.provider_calendar_id)
                    )
                )
                .mappings()
                .all()
            )
        return [_calendar(row) for row in rows]

    async def set_calendar_enabled(self, calendar_id: UUID, *, enabled: bool, at: datetime) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(
                update(calendars_table)
                .where(_CALENDAR.id == calendar_id)
                .values(enabled=enabled, updated_at=at)
            )

    @staticmethod
    async def _upsert_events(connection: AsyncConnection, events: Sequence[CalendarEvent]) -> int:
        latest = {event.key: event for event in events}  # one row per key, last one wins
        if not latest:
            return 0
        statement = pg_insert(calendar_events_table).values(
            [_event_row(event) for event in latest.values()]
        )
        statement = statement.on_conflict_do_update(
            constraint="uq_calendar_events_key",
            set_={name: statement.excluded[name] for name in _REFRESHED},
        )
        return (await connection.execute(statement)).rowcount

    async def upsert_events(self, events: Sequence[CalendarEvent]) -> int:
        async with self._engine.begin() as connection:
            return await self._upsert_events(connection, events)

    async def mark_removed(
        self, account_id: UUID, calendar_id: UUID, provider_event_ids: Collection[str]
    ) -> int:
        if not provider_event_ids:
            return 0
        async with self._engine.begin() as connection:
            result = await connection.execute(
                update(calendar_events_table)
                .where(
                    _EVENT.account_id == account_id,
                    _EVENT.calendar_id == calendar_id,
                    _EVENT.provider_event_id.in_(list(provider_event_ids)),
                    _EVENT.removed.is_(False),
                )
                .values(removed=True)
            )
        return result.rowcount

    async def list_events(
        self,
        *,
        account_ids: Collection[UUID],
        start: datetime,
        end: datetime,
        include_removed: bool = False,
    ) -> list[CalendarEvent]:
        if not account_ids:
            return []
        instant = _start_instant()
        query = (
            select(calendar_events_table)
            .where(_EVENT.account_id.in_(list(account_ids)), instant >= start, instant < end)
            .order_by(instant, _EVENT.account_id, _EVENT.provider_event_id)
        )
        if not include_removed:
            query = query.where(_EVENT.removed.is_(False))
        async with self._engine.connect() as connection:
            rows = (await connection.execute(query)).mappings().all()
        return [_event(row) for row in rows]

    @staticmethod
    async def _lock_account_status(
        connection: AsyncConnection, account_id: UUID
    ) -> AccountStatus | None:
        """The account's status, with its row locked until the transaction ends, so a concurrent
        disconnect waits for this write (and this write sees a disconnect that came first)."""
        value = (
            await connection.execute(
                select(_ACCOUNT.status).where(_ACCOUNT.id == account_id).with_for_update()
            )
        ).scalar_one_or_none()
        return None if value is None else AccountStatus(value)

    async def apply_calendar_snapshot(
        self,
        account_id: UUID,
        calendar_id: UUID,
        events: Sequence[CalendarEvent],
        *,
        start: datetime,
        end: datetime,
    ) -> int:
        async with self._engine.begin() as connection:
            status = await self._lock_account_status(connection, account_id)
            if status is None or status is AccountStatus.DISCONNECTED:
                raise AccountUnavailableError
            owned = await connection.execute(
                select(_CALENDAR.id).where(
                    _CALENDAR.id == calendar_id, _CALENDAR.account_id == account_id
                )
            )
            if owned.first() is None:
                raise ValueError("a snapshot's calendar must belong to its account")
            if any(e.account_id != account_id or e.calendar_id != calendar_id for e in events):
                raise ValueError("every event in a snapshot must belong to its calendar")
            await self._upsert_events(connection, events)
            seen = {event.provider_event_id for event in events}
            instant = _start_instant()
            hidden = await connection.execute(
                update(calendar_events_table)
                .where(
                    _EVENT.account_id == account_id,
                    _EVENT.calendar_id == calendar_id,
                    _EVENT.removed.is_(False),
                    _EVENT.provider_event_id.notin_(list(seen)),
                    instant >= start,
                    instant < end,
                )
                .values(removed=True)
            )
        return hidden.rowcount

    async def finish_sync(
        self,
        result: SyncResult,
        status: AccountStatus,
        *,
        idempotency_key: str,
        at: datetime,
    ) -> bool:
        async with self._engine.begin() as connection:
            current = await self._lock_account_status(connection, result.account_id)
            if current is None:
                raise AccountUnavailableError
            inserted = await connection.execute(
                pg_insert(calendar_syncs_table)
                .values(**_sync_row(result), idempotency_key=idempotency_key)
                .on_conflict_do_nothing(constraint="uq_calendar_syncs_key")
            )
            if inserted.rowcount == 0:
                raise DuplicateSyncKeyError  # nothing was written, so the rollback is a no-op
            if current is AccountStatus.DISCONNECTED:
                return False  # recorded, but the owner's disconnect stands
            await connection.execute(
                update(integration_accounts_table)
                .where(_ACCOUNT.id == result.account_id)
                .values(status=status.value, updated_at=at)
            )
        return True

    async def sync_by_key(self, idempotency_key: str) -> SyncResult | None:
        async with self._engine.connect() as connection:
            row = (
                (
                    await connection.execute(
                        select(calendar_syncs_table).where(_SYNC.idempotency_key == idempotency_key)
                    )
                )
                .mappings()
                .first()
            )
        return None if row is None else _sync(row)

    async def record_sync(self, result: SyncResult) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(insert(calendar_syncs_table).values(**_sync_row(result)))

    async def last_sync(self, account_id: UUID) -> SyncResult | None:
        return await self._latest_sync(_SYNC.account_id == account_id)

    async def last_ok_sync(self, account_id: UUID) -> SyncResult | None:
        return await self._latest_sync(
            _SYNC.account_id == account_id, _SYNC.outcome == SyncOutcome.OK.value
        )

    async def _latest_sync(self, *conditions: ColumnElement[bool]) -> SyncResult | None:
        async with self._engine.connect() as connection:
            row = (
                (
                    await connection.execute(
                        select(calendar_syncs_table)
                        .where(*conditions)
                        .order_by(_SYNC.started_at.desc(), _SYNC.id.desc())
                        .limit(1)
                    )
                )
                .mappings()
                .first()
            )
        return None if row is None else _sync(row)
