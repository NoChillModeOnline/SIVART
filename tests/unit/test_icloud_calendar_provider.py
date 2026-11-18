from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID

import pytest

from packages.integrations.outlook.icloud import ICloudCalendarProvider
from packages.integrations.outlook.provider import CalendarProviderError

ACCOUNT = UUID(int=1)
START = datetime(2026, 11, 1, tzinfo=UTC)
END = datetime(2026, 12, 1, tzinfo=UTC)


class Items:
    IncludeRecurrences = False

    def __init__(self) -> None:
        start = datetime(2026, 11, 3, 15)
        self.items = iter(
            [
                SimpleNamespace(
                    Class=26,
                    StartUTC=start,
                    EndUTC=start.replace(hour=16),
                    GlobalAppointmentID="meeting",
                    AllDayEvent=False,
                    Subject="<img src=x>",
                    Location="Office",
                ),
                SimpleNamespace(Class=40),  # contact: never attempt to read properties
            ]
        )

    def Sort(self, name: str) -> None:
        assert name == "[Start]"

    def Restrict(self, query: str) -> "Items":
        assert self.IncludeRecurrences
        assert "2026-11-01 00:00:00" in query
        assert "2026-12-01 00:00:00" in query
        return self

    def GetFirst(self) -> object | None:
        return self.GetNext()

    def GetNext(self) -> object | None:
        return next(self.items, None)


@pytest.mark.asyncio
async def test_reads_only_appointments_from_the_selected_calendar() -> None:
    children = SimpleNamespace(Count=0)
    folder = SimpleNamespace(
        StoreID="expected",
        EntryID="folder",
        Name="Calendar",
        DefaultItemType=1,
        Folders=children,
        Items=Items(),
    )
    contacts = SimpleNamespace(StoreID="expected", DefaultItemType=2, Folders=children)

    def child(index: int) -> SimpleNamespace:
        return [folder, contacts][index - 1]

    root = SimpleNamespace(
        StoreID="expected",
        DefaultItemType=0,
        Folders=SimpleNamespace(Count=2, Item=child),
    )
    store = SimpleNamespace(StoreID="expected", GetRootFolder=lambda: root)

    def get_store(store_id: str) -> SimpleNamespace:
        assert store_id == "expected"
        return store

    session = SimpleNamespace(GetStoreFromID=get_store)
    provider = ICloudCalendarProvider(ACCOUNT, "expected", read=lambda read: read(session))
    calendars = await provider.calendars(ACCOUNT)
    assert len(calendars) == 1
    events = await provider.events(ACCOUNT, calendars[0].id, START, END)
    assert len(events) == 1
    assert events[0].starts_at == datetime(2026, 11, 3, 15, tzinfo=UTC)
    assert "<img" not in repr(events[0].subject)


@pytest.mark.asyncio
async def test_refuses_other_accounts_and_unexpected_store() -> None:
    def wrong_store(_store_id: str) -> SimpleNamespace:
        return SimpleNamespace(StoreID="wrong")

    session = SimpleNamespace(GetStoreFromID=wrong_store)
    provider = ICloudCalendarProvider(ACCOUNT, "expected", read=lambda read: read(session))
    with pytest.raises(CalendarProviderError):
        await provider.calendars(UUID(int=2))
    with pytest.raises(CalendarProviderError):
        await provider.calendars(ACCOUNT)
