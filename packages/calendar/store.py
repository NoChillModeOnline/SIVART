"""The calendar store contract. `SqlCalendarStore` (Postgres) and `InMemoryCalendarStore` (tests)
both meet it, and `tests/contract/test_calendar_store_contract.py` holds them to it."""

from collections.abc import Collection, Sequence
from datetime import datetime
from typing import Protocol
from uuid import UUID

from packages.calendar.models import (
    CalendarEvent,
    CalendarSource,
    Connection,
    ConnectionStatus,
    MonthFetch,
    Provider,
)


class ConnectionUnavailableError(Exception):
    """The connection is missing or disconnected. Carries no message."""


class DuplicateFetchKeyError(Exception):
    """A fetch with this idempotency key is already recorded."""


class DuplicateConnectionError(Exception):
    """This provider account is already stored (a concurrent sign-in won the race)."""


class CalendarStore(Protocol):
    # --- connections ------------------------------------------------------------------------

    async def add_connection(self, connection: Connection, *, subject: str) -> None:
        """Store a new connection. DuplicateConnectionError if (provider, subject) exists."""
        ...

    async def get_connection(self, connection_id: UUID) -> Connection | None: ...

    async def connection_for_subject(self, provider: Provider, subject: str) -> Connection | None:
        """The connection for this provider account, disconnected or not: signing in again
        revives it instead of creating a second row."""
        ...

    async def subject_of(self, connection_id: UUID) -> str | None:
        """The provider's account id for this connection (MSAL's home account id for Outlook)."""
        ...

    async def list_connections(self) -> list[Connection]:
        """Oldest first."""
        ...

    async def update_connection(
        self,
        connection_id: UUID,
        *,
        at: datetime,
        status: ConnectionStatus | None = None,
        email: str | None = None,
        label: str | None = None,
    ) -> None:
        """Change only the fields given."""
        ...

    async def disconnect(self, connection_id: UUID, *, at: datetime) -> None:
        """Mark the connection disconnected and its events removed, atomically. Deletes nothing."""
        ...

    # --- calendars --------------------------------------------------------------------------

    async def upsert_sources(
        self, connection_id: UUID, sources: Sequence[CalendarSource], *, at: datetime
    ) -> list[CalendarSource]:
        """Refresh the connection's calendars and return what is stored. A known calendar keeps
        its id and the owner's `enabled` choice; its name and default flag refresh."""
        ...

    async def list_sources(self, connection_id: UUID) -> list[CalendarSource]: ...

    async def set_source_enabled(self, source_id: UUID, *, enabled: bool, at: datetime) -> None: ...

    # --- months -----------------------------------------------------------------------------

    async def apply_month(
        self,
        connection_id: UUID,
        calendar_id: UUID,
        month: str,
        events: Sequence[CalendarEvent],
    ) -> None:
        """Make the stored month of one calendar exactly `events`: upsert them, flag the rest
        removed. Atomic. ConnectionUnavailableError if the connection is disconnected meanwhile.
        """
        ...

    async def month_events(
        self, connection_ids: Collection[UUID], month: str
    ) -> list[CalendarEvent]:
        """Every non-removed event stored for these connections' month, oldest first."""
        ...

    async def events_between(
        self, connection_ids: Collection[UUID], start: datetime, end: datetime
    ) -> list[CalendarEvent]:
        """Every non-removed stored event touching [start, end), each event once."""
        ...

    async def record_fetch(
        self, fetch: MonthFetch, status: ConnectionStatus, *, idempotency_key: str
    ) -> None:
        """Record a fetch and set the connection's status in one transaction.
        DuplicateFetchKeyError for a used key; ConnectionUnavailableError if disconnected."""
        ...

    async def fetch_by_key(self, idempotency_key: str) -> MonthFetch | None: ...

    async def last_fetch(
        self, connection_id: UUID, month: str | None = None, *, ok_only: bool = False
    ) -> MonthFetch | None:
        """The latest recorded fetch, optionally of one month or only successful ones."""
        ...
