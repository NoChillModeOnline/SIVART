"""What the sync needs from a calendar provider, and the ways a provider can fail.

Errors carry a stable code and never provider text: the sync records the code, not a message.
"""

from datetime import datetime
from typing import ClassVar, Protocol
from uuid import UUID

from packages.integrations.outlook.models import CalendarEvent, CalendarInfo


class CalendarProviderError(Exception):
    code: ClassVar[str] = "error"

    def __init__(self) -> None:
        super().__init__(self.code)


class RateLimitedError(CalendarProviderError):
    code: ClassVar[str] = "rate_limited"

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__()
        self.retry_after_seconds = retry_after_seconds


class SignInExpiredError(CalendarProviderError):
    code: ClassVar[str] = "expired"


class ConsentRequiredError(CalendarProviderError):
    code: ClassVar[str] = "consent_required"


class CalendarProvider(Protocol):
    @property
    def is_demo(self) -> bool:
        """True for data that is not from a real account; the GUI labels it as a demo."""
        ...

    async def calendars(self, account_id: UUID) -> list[CalendarInfo]: ...

    async def events(
        self, account_id: UUID, calendar_id: UUID, start: datetime, end: datetime
    ) -> list[CalendarEvent]:
        """Every event in [start, end), with recurring series already expanded into occurrences."""
        ...
