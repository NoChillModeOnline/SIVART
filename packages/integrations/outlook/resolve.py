"""Which provider serves which kind of account.

Demo accounts have the demo provider. A real Outlook account has the Graph provider only once
sign-in is configured; until then (and for any other kind of account) it has none, so a sync of it
is refused: it never falls back to sample data, and nothing is written for it.
"""

from collections.abc import Callable
from datetime import datetime

from packages.integrations.outlook.fake import FakeCalendarProvider
from packages.integrations.outlook.models import CalendarAccount
from packages.integrations.outlook.provider import CalendarProvider
from packages.integrations.outlook.sync import ProviderResolver


def default_resolver(
    clock: Callable[[], datetime],
    outlook: CalendarProvider | None = None,
    *,
    icloud: CalendarProvider | None = None,
    google: CalendarProvider | None = None,
) -> ProviderResolver:
    """`outlook` is the real provider, given only when Outlook sign-in is configured."""
    demo = FakeCalendarProvider(clock)

    def resolve(account: CalendarAccount) -> CalendarProvider | None:
        if account.provider == "fake":
            return demo
        if account.provider == "outlook":
            return outlook  # None when not configured: refused, never sample data
        if account.provider == "icloud":
            return icloud
        if account.provider == "google":
            return google
        return None

    return resolve
