"""iCloud calendars through a running classic Outlook session (Windows only, optional).

iCloud for Windows syncs the owner's iCloud calendars into a classic Outlook store; this reads the
calendar folders of the one store the owner configured (`ICLOUD_OUTLOOK_STORE_ID`). There is no
Apple sign-in, no token and no network client here, and nothing is written.
"""

import asyncio
import hashlib
import sys
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta
from typing import Any, cast
from uuid import NAMESPACE_URL, UUID, uuid5

from packages.calendar.models import CalendarEvent, CalendarSource
from packages.calendar.provider import ProviderError
from packages.calendar.untrusted import MAX_UNTRUSTED_LENGTH, UntrustedText

CALENDAR_ITEM = 1
APPOINTMENT_CLASS = 26
MAX_ITEMS = 10_000
MAX_FOLDERS = 256


def _identity(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def icloud_connection_id(store_id: str) -> UUID:
    return uuid5(NAMESPACE_URL, "sivart:icloud:" + _identity(store_id))


def _text(value: object) -> UntrustedText:
    return UntrustedText(str(value or "")[:MAX_UNTRUSTED_LENGTH])


def _classic_outlook(read: Callable[[Any], Any]) -> Any:
    if sys.platform != "win32":
        raise ProviderError
    import pythoncom  # pyright: ignore[reportMissingTypeStubs]
    from win32com import client  # pyright: ignore[reportMissingTypeStubs]

    pythoncom.CoInitialize()
    try:
        get_active = cast("Callable[[str], Any]", client.GetActiveObject)  # pyright: ignore[reportUnknownMemberType]
        app = get_active("Outlook.Application")
        return read(app.GetNamespace("MAPI"))
    finally:
        pythoncom.CoUninitialize()


class ICloudCalendarProvider:
    is_demo = False

    def __init__(
        self,
        store_id: str,
        *,
        read: Callable[[Callable[[Any], Any]], Any] = _classic_outlook,
    ) -> None:
        self.connection_id = icloud_connection_id(store_id)
        self._store_id = store_id
        self._read = read

    def _folders(self, session: Any) -> list[Any]:
        store = session.GetStoreFromID(self._store_id)
        if store.StoreID != self._store_id:
            raise ProviderError
        pending = [store.GetRootFolder()]
        folders: list[Any] = []
        visited = 0
        while pending:
            folder = pending.pop()
            visited += 1
            if visited + len(pending) > MAX_FOLDERS or folder.StoreID != self._store_id:
                raise ProviderError
            if folder.DefaultItemType == CALENDAR_ITEM:
                folders.append(folder)
            children = folder.Folders
            if children.Count + visited + len(pending) > MAX_FOLDERS:
                raise ProviderError
            pending.extend(children.Item(index) for index in range(1, children.Count + 1))
        return folders

    def _calendar_id(self, folder: Any) -> UUID:
        return uuid5(self.connection_id, _identity(str(folder.EntryID)))

    async def _call(self, connection_id: UUID, read: Callable[[Any], Any]) -> Any:
        if connection_id != self.connection_id:
            raise ProviderError
        try:
            return await asyncio.to_thread(self._read, read)
        except Exception:
            raise ProviderError from None

    async def calendars(self, connection_id: UUID) -> list[CalendarSource]:
        def list_folders(session: Any) -> list[CalendarSource]:
            return [
                CalendarSource(
                    id=self._calendar_id(folder),
                    connection_id=connection_id,
                    provider_calendar_id=_identity(str(folder.EntryID)),
                    name=_text(folder.Name),
                    is_default=index == 0,
                    enabled=True,
                )
                for index, folder in enumerate(self._folders(session))
            ]

        return cast("list[CalendarSource]", await self._call(connection_id, list_folders))

    async def events(
        self, connection_id: UUID, calendar: CalendarSource, start: datetime, end: datetime
    ) -> list[CalendarEvent]:
        if start.utcoffset() is None or end.utcoffset() is None or start >= end:
            raise ValueError("an ordered timezone-aware window is required")
        start, end = start.astimezone(UTC), end.astimezone(UTC)

        def list_events(session: Any) -> list[CalendarEvent]:
            folder = next(
                (f for f in self._folders(session) if self._calendar_id(f) == calendar.id), None
            )
            if folder is None:
                raise ProviderError
            items = folder.Items
            items.Sort("[Start]")
            items.IncludeRecurrences = True  # occurrences, with exceptions applied
            # Outlook DASL compares UTC; only fixed datetime values enter the filter. A day wider
            # each side, because an all-day event is placed by its date; the check below decides.
            start_text = (start - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
            end_text = (end + timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
            dtstart = '"urn:schemas:calendar:dtstart"'
            view = items.Restrict(f"@SQL={dtstart} >= '{start_text}' AND {dtstart} < '{end_text}'")
            result: list[CalendarEvent] = []
            item = view.GetFirst()
            visited = 0
            while item is not None:
                visited += 1
                if visited > MAX_ITEMS:
                    raise ProviderError
                if item.Class == APPOINTMENT_CLASS:
                    starts = cast("datetime", item.StartUTC).replace(tzinfo=UTC)
                    ends = cast("datetime", item.EndUTC).replace(tzinfo=UTC)
                    all_day = bool(item.AllDayEvent)
                    # The store places an all-day event at its date's midnight UTC.
                    first_day = cast("datetime", item.Start).date() if all_day else None
                    placed = (
                        datetime.combine(first_day, time.min, tzinfo=UTC)
                        if first_day is not None
                        else starts
                    )
                    if start <= placed < end:
                        identity = f"{item.GlobalAppointmentID}:{starts.isoformat()}"
                        result.append(
                            CalendarEvent(
                                connection_id=connection_id,
                                calendar_id=calendar.id,
                                provider_event_id=_identity(identity),
                                title=_text(item.Subject),
                                location=_text(item.Location) if item.Location else None,
                                all_day=all_day,
                                starts_at=None if all_day else starts,
                                ends_at=None if all_day else ends,
                                start_date=first_day if all_day else None,
                                end_date=cast("datetime", item.End).date() if all_day else None,
                            )
                        )
                item = view.GetNext()
            return result

        return cast("list[CalendarEvent]", await self._call(connection_id, list_events))
