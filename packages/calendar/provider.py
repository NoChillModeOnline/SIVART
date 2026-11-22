"""What a calendar provider offers, and the ways it can fail.

Errors carry a stable code and never provider text, a URL or a token: callers record the code.
"""

from datetime import datetime
from typing import ClassVar, Protocol
from uuid import UUID

from packages.calendar.models import CalendarEvent, CalendarSource, FetchOutcome


class ProviderError(Exception):
    """The provider failed or answered something unusable. It may work again later."""

    outcome: ClassVar[FetchOutcome] = FetchOutcome.UNAVAILABLE

    def __init__(self) -> None:
        super().__init__(self.outcome.value)


class RateLimitedError(ProviderError):
    outcome: ClassVar[FetchOutcome] = FetchOutcome.RATE_LIMITED

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__()
        self.retry_after_seconds = retry_after_seconds


class ReconnectRequiredError(ProviderError):
    """The sign-in expired, was revoked, or no token is held: the owner must sign in again."""

    outcome: ClassVar[FetchOutcome] = FetchOutcome.RECONNECT_REQUIRED


class ConsentRequiredError(ProviderError):
    outcome: ClassVar[FetchOutcome] = FetchOutcome.CONSENT_REQUIRED


class AccessTokenSource(Protocol):
    async def access_token(self, connection_id: UUID) -> str:
        """A current delegated access token. Raises ReconnectRequired, ConsentRequired or
        ProviderError; never returns an empty string."""
        ...


class CalendarProvider(Protocol):
    @property
    def is_demo(self) -> bool:
        """True for data that is not from a real account; the GUI labels it."""
        ...

    async def calendars(self, connection_id: UUID) -> list[CalendarSource]:
        """Every calendar the account can read. `enabled` is the provider's default suggestion."""
        ...

    async def events(
        self, connection_id: UUID, calendar: CalendarSource, start: datetime, end: datetime
    ) -> list[CalendarEvent]:
        """Every event touching [start, end), recurring series expanded into occurrences (edited
        occurrences at their new time, cancelled ones left out), across every page."""
        ...
