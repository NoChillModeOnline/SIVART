from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

import pytest

from packages.calendar.provider import ProviderError as CalendarProviderError
from packages.calendar.providers.icloud import ICloudCalendarProvider, icloud_connection_id

ACCOUNT = icloud_connection_id("expected")
START = datetime(2026, 11, 1, tzinfo=UTC)
END = datetime(2026, 12, 1, tzinfo=UTC)


class Items:
    IncludeRecurrences = False

    def __init__(self, items: list[object] | None = None) -> None:
        start = datetime(2026, 11, 3, 15)
        self.items = iter(
            items
            if items is not None
            else [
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
        # The fetch is a day wider each side: all-day events are placed by date, not UTC instant.
        assert "2026-10-31 00:00:00" in query
        assert "2026-12-02 00:00:00" in query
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
    provider = ICloudCalendarProvider("expected", read=lambda read: read(session))
    calendars = await provider.calendars(ACCOUNT)
    assert len(calendars) == 1
    events = await provider.events(ACCOUNT, calendars[0], START, END)
    assert len(events) == 1
    assert events[0].starts_at == datetime(2026, 11, 3, 15, tzinfo=UTC)
    assert "<img" not in repr(events[0].title)
    assert calendars[0].is_default
    assert calendars[0].connection_id == ACCOUNT


def _provider(items: list[object]) -> ICloudCalendarProvider:
    folder = SimpleNamespace(
        StoreID="expected",
        EntryID="folder",
        Name="Calendar",
        DefaultItemType=1,
        Folders=SimpleNamespace(Count=0),
        Items=Items(items),
    )

    def only_folder(_index: int) -> SimpleNamespace:
        return folder

    root = SimpleNamespace(
        StoreID="expected",
        DefaultItemType=0,
        Folders=SimpleNamespace(Count=1, Item=only_folder),
    )
    store = SimpleNamespace(StoreID="expected", GetRootFolder=lambda: root)

    def get_store(_store_id: str) -> SimpleNamespace:
        return store

    session = SimpleNamespace(GetStoreFromID=get_store)
    return ICloudCalendarProvider("expected", read=lambda read: read(session))


def _all_day(start_utc: datetime, local_start: datetime, uid: str) -> SimpleNamespace:
    return SimpleNamespace(
        Class=26,
        StartUTC=start_utc,
        EndUTC=start_utc + timedelta(days=1),
        Start=local_start,
        End=local_start + timedelta(days=1),
        GlobalAppointmentID=uid,
        AllDayEvent=True,
        Subject="holiday",
        Location=None,
    )


@pytest.mark.asyncio
async def test_all_day_events_are_placed_by_date_so_a_snapshot_never_hides_them() -> None:
    # Nov 1 all-day in UTC+10 starts Oct 31 14:00 UTC: before the window by instant, inside by date.
    inside = _all_day(datetime(2026, 10, 31, 14), datetime(2026, 11, 1), "inside")
    # Dec 1 all-day in UTC-8 starts Dec 1 08:00 UTC: inside by instant, outside by date.
    outside = _all_day(datetime(2026, 12, 1, 8), datetime(2026, 12, 1), "outside")
    provider = _provider([inside, outside])
    calendars = await provider.calendars(ACCOUNT)
    events = await provider.events(ACCOUNT, calendars[0], START, END)
    assert [str(e.start_date) for e in events] == ["2026-11-01"]


@pytest.mark.asyncio
async def test_refuses_other_accounts_and_unexpected_store() -> None:
    def wrong_store(_store_id: str) -> SimpleNamespace:
        return SimpleNamespace(StoreID="wrong")

    session = SimpleNamespace(GetStoreFromID=wrong_store)
    provider = ICloudCalendarProvider("expected", read=lambda read: read(session))
    with pytest.raises(CalendarProviderError):
        await provider.calendars(UUID(int=2))
    with pytest.raises(CalendarProviderError):
        await provider.calendars(ACCOUNT)
