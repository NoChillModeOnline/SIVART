"""Which provider serves which kind of account.

Until sign-in exists (slice 6) only demo accounts have a provider. A real Outlook account has none,
so a sync of one is refused: it never falls back to sample data, and nothing is written for it.
"""

from collections.abc import Callable
from datetime import datetime

from packages.integrations.outlook.fake import FakeCalendarProvider
from packages.integrations.outlook.models import CalendarAccount
from packages.integrations.outlook.provider import CalendarProvider
from packages.integrations.outlook.sync import ProviderResolver


def default_resolver(clock: Callable[[], datetime]) -> ProviderResolver:
    demo = FakeCalendarProvider(clock)

    def resolve(account: CalendarAccount) -> CalendarProvider | None:
        return demo if account.provider == "fake" else None

    return resolve
