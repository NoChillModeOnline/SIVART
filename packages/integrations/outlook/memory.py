"""In-memory CalendarStore for unit tests. Same contract as the SQL store.

Each method yields to the event loop first so tests can interleave callers; the work that follows
has no further await, which makes it atomic. `fail_on` makes named methods raise, to stand in for a
store that cannot be read (use "*" for every method).
"""

import asyncio
from collections.abc import Callable, Collection, Sequence
from datetime import UTC, datetime, time
from uuid import UUID

from packages.integrations.outlook.models import (
    AccountStatus,
    CalendarAccount,
    CalendarEvent,
    CalendarInfo,
    SyncOutcome,
    SyncResult,
)
from packages.integrations.outlook.store import AccountUnavailableError, DuplicateSyncKeyError

_EventKey = tuple[UUID, UUID, str]
_Matcher = Callable[[CalendarEvent], bool]


class StoreUnavailableError(Exception):
    """Raised by a store told to fail; models a database that cannot be read."""


def _start_instant(event: CalendarEvent) -> datetime:
    """When the event starts; all-day events count from 00:00 UTC of their first day."""
    if event.starts_at is not None:
        return event.starts_at
    if event.start_date is None:  # the model guarantees dates for an all-day event
        raise ValueError("an event has neither a start time nor a start date")
    return datetime.combine(event.start_date, time(0), tzinfo=UTC)


class InMemoryCalendarStore:
    def __init__(self) -> None:
        self._accounts: dict[UUID, CalendarAccount] = {}
        self._msal: dict[UUID, str | None] = {}
        self._calendars: dict[UUID, CalendarInfo] = {}
        self._events: dict[_EventKey, CalendarEvent] = {}
        self._syncs: list[tuple[SyncResult, str | None]] = []
        self.fail_on: set[str] = set()

    async def _enter(self, method: str) -> None:
        await asyncio.sleep(0)
        if method in self.fail_on or "*" in self.fail_on:
            raise StoreUnavailableError

    def _require_calendar(self, account_id: UUID, calendar_id: UUID) -> None:
        calendar = self._calendars.get(calendar_id)
        if calendar is None or calendar.account_id != account_id:
            raise ValueError("a snapshot's calendar must belong to its account")

    # --- accounts ---------------------------------------------------------------------------

    async def add_account(
        self, account: CalendarAccount, *, msal_account_id: str | None, at: datetime
    ) -> None:
        await self._enter("add_account")
        if account.id in self._accounts:
            raise ValueError("account already stored")
        if msal_account_id is not None and any(
            stored.provider == account.provider and self._msal[stored.id] == msal_account_id
            for stored in self._accounts.values()
        ):
            raise ValueError("this sign-in is already stored")
        self._accounts[account.id] = account
        self._msal[account.id] = msal_account_id

    async def get_account(self, account_id: UUID) -> CalendarAccount | None:
        await self._enter("get_account")
        return self._accounts.get(account_id)

    async def list_accounts(self) -> list[CalendarAccount]:
        await self._enter("list_accounts")
        return list(self._accounts.values())

    async def account_for_sign_in(
        self, provider: str, msal_account_id: str
    ) -> CalendarAccount | None:
        await self._enter("account_for_sign_in")
        return next(
            (
                account
                for account in self._accounts.values()
                if account.provider == provider and self._msal.get(account.id) == msal_account_id
            ),
            None,
        )

    async def msal_account_id(self, account_id: UUID) -> str | None:
        await self._enter("msal_account_id")
        return self._msal.get(account_id)

    async def set_account_status(
        self, account_id: UUID, status: AccountStatus, *, at: datetime
    ) -> None:
        await self._enter("set_account_status")
        account = self._accounts.get(account_id)
        if account is not None:
            self._accounts[account_id] = account.model_copy(update={"status": status})

    async def disconnect_account(self, account_id: UUID, *, at: datetime) -> None:
        await self._enter("disconnect_account")
        account = self._accounts.get(account_id)
        if account is None:
            return
        self._accounts[account_id] = account.model_copy(
            update={"status": AccountStatus.DISCONNECTED}
        )
        self._hide(lambda event: event.account_id == account_id)

    # --- calendars --------------------------------------------------------------------------

    async def upsert_calendars(
        self, account_id: UUID, calendars: Sequence[CalendarInfo], *, at: datetime
    ) -> list[CalendarInfo]:
        await self._enter("upsert_calendars")
        if calendars and account_id not in self._accounts:
            raise ValueError("unknown account")
        stored: list[CalendarInfo] = []
        for offered in calendars:
            existing = next(
                (
                    c
                    for c in self._calendars.values()
                    if c.account_id == account_id
                    and c.provider_calendar_id == offered.provider_calendar_id
                ),
                None,
            )
            if existing is None:
                kept = offered.model_copy(update={"account_id": account_id})
            else:  # the stored id and the owner's enabled choice win; only the name refreshes
                kept = existing.model_copy(update={"name": offered.name})
            self._calendars[kept.id] = kept
            stored.append(kept)
        return stored

    async def list_calendars(self, account_id: UUID) -> list[CalendarInfo]:
        await self._enter("list_calendars")
        return [c for c in self._calendars.values() if c.account_id == account_id]

    async def set_calendar_enabled(self, calendar_id: UUID, *, enabled: bool, at: datetime) -> None:
        await self._enter("set_calendar_enabled")
        calendar = self._calendars.get(calendar_id)
        if calendar is not None:
            self._calendars[calendar_id] = calendar.model_copy(update={"enabled": enabled})

    # --- events -----------------------------------------------------------------------------

    def _hide(self, matches: _Matcher) -> int:
        hidden = 0
        for key, event in self._events.items():
            if not event.removed and matches(event):
                self._events[key] = event.model_copy(update={"removed": True})
                hidden += 1
        return hidden

    async def upsert_events(self, events: Sequence[CalendarEvent]) -> int:
        await self._enter("upsert_events")
        latest = {event.key: event for event in events}
        for event in latest.values():
            self._require_calendar(event.account_id, event.calendar_id)
        self._events.update(latest)
        return len(latest)

    async def mark_removed(
        self, account_id: UUID, calendar_id: UUID, provider_event_ids: Collection[str]
    ) -> int:
        await self._enter("mark_removed")
        ids = set(provider_event_ids)
        return self._hide(
            lambda e: (
                e.account_id == account_id
                and e.calendar_id == calendar_id
                and e.provider_event_id in ids
            )
        )

    async def list_events(
        self,
        *,
        account_ids: Collection[UUID],
        start: datetime,
        end: datetime,
        include_removed: bool = False,
    ) -> list[CalendarEvent]:
        await self._enter("list_events")
        wanted = set(account_ids)
        found = [
            event
            for event in self._events.values()
            if event.account_id in wanted
            and start <= _start_instant(event) < end
            and (include_removed or not event.removed)
        ]
        return sorted(
            found, key=lambda e: (_start_instant(e), str(e.account_id), e.provider_event_id)
        )

    async def apply_calendar_snapshot(
        self,
        account_id: UUID,
        calendar_id: UUID,
        events: Sequence[CalendarEvent],
        *,
        start: datetime,
        end: datetime,
    ) -> int:
        await self._enter("apply_calendar_snapshot")
        account = self._accounts.get(account_id)
        if account is None or account.status is AccountStatus.DISCONNECTED:
            raise AccountUnavailableError
        self._require_calendar(account_id, calendar_id)
        if any(e.account_id != account_id or e.calendar_id != calendar_id for e in events):
            raise ValueError("every event in a snapshot must belong to its calendar")
        latest = {event.key: event for event in events}
        self._events.update(latest)
        seen = {event.provider_event_id for event in latest.values()}
        return self._hide(
            lambda e: (
                e.account_id == account_id
                and e.calendar_id == calendar_id
                and e.provider_event_id not in seen
                and start <= _start_instant(e) < end
            )
        )

    # --- syncs ------------------------------------------------------------------------------

    async def record_sync(self, result: SyncResult) -> None:
        await self._enter("record_sync")
        if result.account_id not in self._accounts:
            raise ValueError("unknown account")
        self._syncs.append((result, None))

    async def finish_sync(
        self,
        result: SyncResult,
        status: AccountStatus,
        *,
        idempotency_key: str,
        at: datetime,
    ) -> bool:
        await self._enter("finish_sync")
        account = self._accounts.get(result.account_id)
        if account is None:
            raise AccountUnavailableError
        if any(key == idempotency_key for _, key in self._syncs):
            raise DuplicateSyncKeyError
        self._syncs.append((result, idempotency_key))
        if account.status is AccountStatus.DISCONNECTED:
            return False
        self._accounts[account.id] = account.model_copy(update={"status": status})
        return True

    async def sync_by_key(self, idempotency_key: str) -> SyncResult | None:
        await self._enter("sync_by_key")
        return next((r for r, key in self._syncs if key == idempotency_key), None)

    def _latest(self, account_id: UUID, outcome: SyncOutcome | None) -> SyncResult | None:
        rows = [
            (result.started_at, index, result)
            for index, (result, _) in enumerate(self._syncs)
            if result.account_id == account_id and (outcome is None or result.outcome is outcome)
        ]
        return max(rows, key=lambda row: (row[0], row[1]))[2] if rows else None

    async def last_sync(self, account_id: UUID) -> SyncResult | None:
        await self._enter("last_sync")
        return self._latest(account_id, None)

    async def last_ok_sync(self, account_id: UUID) -> SyncResult | None:
        await self._enter("last_ok_sync")
        return self._latest(account_id, SyncOutcome.OK)
