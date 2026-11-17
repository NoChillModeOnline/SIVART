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


class AccountUnavailableError(Exception):
    """The account does not exist or has been disconnected, so a sync may not write for it.

    Carries no message: the caller reports the type only.
    """


class DuplicateSyncKeyError(Exception):
    """A sync with this idempotency key is already recorded."""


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

    async def account_for_sign_in(
        self, provider: str, msal_account_id: str
    ) -> CalendarAccount | None:
        """The account stored for this provider's sign-in identifier, or None.

        A disconnected account is still found: signing in again revives it instead of failing on
        the unique (provider, sign-in) key.
        """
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

    async def apply_calendar_snapshot(
        self,
        account_id: UUID,
        calendar_id: UUID,
        events: Sequence[CalendarEvent],
        *,
        start: datetime,
        end: datetime,
    ) -> int:
        """Store a calendar's fetched events and hide the ones that vanished, in one transaction.

        Upserts `events`, then marks removed every stored, visible event of this calendar that
        starts in [start, end) and is not among them; returns how many it hid. Events that start
        outside the window are never touched. Call it only after the fetch fully succeeded: an empty
        list means the calendar really is empty. Raises AccountUnavailableError (writing nothing)
        if the account is missing or disconnected, and ValueError (writing nothing) if an event
        belongs to another account or calendar.
        """
        ...

    async def finish_sync(
        self,
        result: SyncResult,
        status: AccountStatus,
        *,
        idempotency_key: str,
        at: datetime,
    ) -> bool:
        """Record the sync row under its key and set the account status, in one transaction.

        The status is left alone, and False returned, if the account was disconnected meanwhile (the
        sync is still recorded). Raises DuplicateSyncKeyError, changing nothing, if the key was
        already recorded, and AccountUnavailableError if the account does not exist.
        """
        ...

    async def sync_by_key(self, idempotency_key: str) -> SyncResult | None:
        """The sync recorded under this key, or None."""
        ...
