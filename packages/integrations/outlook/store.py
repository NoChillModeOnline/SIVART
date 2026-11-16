"""Persistence contract for the calendar integration.

The GUI and skills read only through this store; nothing but a sync talks to a provider. Nothing is
deleted: events that vanish at the provider, and the events of a disconnected account, are marked
removed and hidden.
"""

from collections.abc import Collection, Sequence
from datetime import datetime
from typing import Protocol
from uuid import UUID

from packages.integrations.outlook.models import (
    AccountStatus,
    CalendarAccount,
    CalendarEvent,
    CalendarInfo,
    SyncResult,
)


class CalendarStore(Protocol):
    async def add_account(
        self, account: CalendarAccount, *, msal_account_id: str | None, at: datetime
    ) -> None:
        """Store a new account. Raises IntegrityError if the same sign-in is already stored."""
        ...

    async def get_account(self, account_id: UUID) -> CalendarAccount | None: ...

    async def list_accounts(self) -> list[CalendarAccount]:
        """Oldest first."""
        ...

    async def msal_account_id(self, account_id: UUID) -> str | None:
        """The sign-in identifier the token cache knows this account by; never a credential."""
        ...

    async def set_account_status(
        self, account_id: UUID, status: AccountStatus, *, at: datetime
    ) -> None: ...

    async def disconnect_account(self, account_id: UUID, *, at: datetime) -> None:
        """Mark the account disconnected and its events removed, atomically. Deletes nothing."""
        ...

    async def upsert_calendars(
        self, account_id: UUID, calendars: Sequence[CalendarInfo], *, at: datetime
    ) -> list[CalendarInfo]:
        """Refresh the account's calendars from the provider and return what is stored.

        A calendar already stored keeps its id and the owner's `enabled` choice; only its name
        refreshes. New calendars take the offered id and `enabled`.
        """
        ...

    async def list_calendars(self, account_id: UUID) -> list[CalendarInfo]: ...

    async def set_calendar_enabled(
        self, calendar_id: UUID, *, enabled: bool, at: datetime
    ) -> None: ...

    async def upsert_events(self, events: Sequence[CalendarEvent]) -> int:
        """Insert or refresh events by (account, calendar, provider event id); return the count.

        An event seen again is stored with the flags the caller gives, so a removed event that
        reappears is visible again. Raises IntegrityError if an event names a calendar that
        belongs to another account.
        """
        ...

    async def mark_removed(
        self, account_id: UUID, calendar_id: UUID, provider_event_ids: Collection[str]
    ) -> int:
        """Hide events that no longer exist at the provider; return how many changed."""
        ...

    async def list_events(
        self,
        *,
        account_ids: Collection[UUID],
        start: datetime,
        end: datetime,
        include_removed: bool = False,
    ) -> list[CalendarEvent]:
        """Events that start in [start, end), earliest first. All-day events count from 00:00 UTC
        of their first day. No account ids means no events."""
        ...

    async def record_sync(self, result: SyncResult) -> None: ...

    async def last_sync(self, account_id: UUID) -> SyncResult | None:
        """The newest sync row of any outcome, or None if the account never synced."""
        ...

    async def last_ok_sync(self, account_id: UUID) -> SyncResult | None:
        """The newest sync row with outcome `ok`."""
        ...
