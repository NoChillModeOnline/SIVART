"""Read calendar folders from a selected store in a running classic Outlook session."""

import asyncio
import hashlib
import sys
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, time, timedelta
from typing import Any, cast
from uuid import NAMESPACE_URL, UUID, uuid5

from packages.core.clock import utc_now
from packages.integrations.outlook.models import (
    AccountStatus,
    CalendarAccount,
    CalendarEvent,
    CalendarInfo,
)
from packages.integrations.outlook.provider import CalendarProviderError
from packages.integrations.outlook.store import CalendarStore
from packages.integrations.outlook.untrusted import UntrustedText

CALENDAR_ITEM = 1
APPOINTMENT_CLASS = 26
MAX_ITEMS = 10_000
MAX_FOLDERS = 256


def _identity(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _classic_outlook(read: Callable[[Any], Any]) -> Any:
    if sys.platform != "win32":
        raise CalendarProviderError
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
    """Use Apple's existing Outlook sync. No Apple sign-in or network client here."""

    is_demo = False

    def __init__(
        self,
        account_id: UUID,
        store_id: str,
        *,
        read: Callable[[Callable[[Any], Any]], Any] = _classic_outlook,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._account_id = account_id
        self._store_id = store_id
        self._read = read
        self._clock = clock

    def _folders(self, session: Any) -> list[Any]:
        store = session.GetStoreFromID(self._store_id)
        if store.StoreID != self._store_id:
            raise CalendarProviderError
        pending = [store.GetRootFolder()]
        folders: list[Any] = []
        visited = 0
        while pending:
            folder = pending.pop()
            visited += 1
            if visited + len(pending) > MAX_FOLDERS or folder.StoreID != self._store_id:
                raise CalendarProviderError
            if folder.DefaultItemType == CALENDAR_ITEM:
                folders.append(folder)
            children = folder.Folders
            if children.Count + visited + len(pending) > MAX_FOLDERS:
                raise CalendarProviderError
            pending.extend(children.Item(index) for index in range(1, children.Count + 1))
        return folders

    def _calendar_id(self, folder: Any) -> UUID:
        return uuid5(self._account_id, _identity(str(folder.EntryID)))

    async def _call(self, account_id: UUID, read: Callable[[Any], Any]) -> Any:
        if account_id != self._account_id:
            raise CalendarProviderError
        try:
            return await asyncio.to_thread(self._read, read)
        except Exception:
            raise CalendarProviderError from None

    async def calendars(self, account_id: UUID) -> list[CalendarInfo]:
        def list_folders(session: Any) -> list[CalendarInfo]:
            return [
                CalendarInfo(
                    id=self._calendar_id(folder),
                    account_id=account_id,
                    provider_calendar_id=_identity(str(folder.EntryID)),
                    name=UntrustedText(str(folder.Name)),
                    enabled=True,
                )
                for folder in self._folders(session)
            ]

        return cast("list[CalendarInfo]", await self._call(account_id, list_folders))

    async def events(
        self, account_id: UUID, calendar_id: UUID, start: datetime, end: datetime
    ) -> list[CalendarEvent]:
        if start.utcoffset() is None or end.utcoffset() is None or start >= end:
            raise ValueError("an ordered timezone-aware window is required")
        start, end = start.astimezone(UTC), end.astimezone(UTC)
        fetched_at = self._clock()

        def list_events(session: Any) -> list[CalendarEvent]:
            folder = next(
                (item for item in self._folders(session) if self._calendar_id(item) == calendar_id),
                None,
            )
            if folder is None:
                raise CalendarProviderError
            items = folder.Items
            items.Sort("[Start]")
            items.IncludeRecurrences = True
            # Outlook DASL compares UTC. Only fixed datetime values enter the filter.
            # A day wider each side: an all-day event is placed by its date, which can sit on
            # the other side of the window edge from its UTC start; the filter below decides.
            start_text = (start - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
            end_text = (end + timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
            property_uri = '"urn:schemas:calendar:dtstart"'
            view = items.Restrict(
                f"@SQL={property_uri} >= '{start_text}' AND {property_uri} < '{end_text}'"
            )
            result: list[CalendarEvent] = []
            item = view.GetFirst()
            visited = 0
            while item is not None:
                visited += 1
                if visited > MAX_ITEMS:
                    raise CalendarProviderError
                if item.Class == APPOINTMENT_CLASS:
                    starts = cast("datetime", item.StartUTC).replace(tzinfo=UTC)
                    ends = cast("datetime", item.EndUTC).replace(tzinfo=UTC)
                    all_day = bool(item.AllDayEvent)
                    # The store places an all-day event at its date's midnight UTC.
                    placed = (
                        datetime.combine(cast("datetime", item.Start).date(), time.min, tzinfo=UTC)
                        if all_day
                        else starts
                    )
                    if start <= placed < end:
                        identity = f"{item.GlobalAppointmentID}:{starts.isoformat()}"
                        result.append(
                            CalendarEvent(
                                account_id=account_id,
                                calendar_id=calendar_id,
                                provider_event_id=_identity(identity),
                                subject=UntrustedText(str(item.Subject or "")),
                                location=(
                                    UntrustedText(str(item.Location)) if item.Location else None
                                ),
                                all_day=all_day,
                                starts_at=None if all_day else starts,
                                ends_at=None if all_day else ends,
                                start_date=cast("datetime", item.Start).date() if all_day else None,
                                end_date=cast("datetime", item.End).date() if all_day else None,
                                fetched_at=fetched_at,
                            )
                        )
                item = view.GetNext()
            return result

        return cast("list[CalendarEvent]", await self._call(account_id, list_events))


def configured_icloud(
    store_id: str,
    store: CalendarStore,
    starters: list[Callable[[], Awaitable[Callable[[], Awaitable[None]]]]],
) -> ICloudCalendarProvider | None:
    """The configured MAPI store is the only one that can be attached."""
    if not store_id or sys.platform != "win32":
        return None
    account_id = uuid5(NAMESPACE_URL, "sivart:icloud:" + _identity(store_id))

    async def start() -> Callable[[], Awaitable[None]]:
        if await store.get_account(account_id) is None:
            await store.add_account(
                CalendarAccount(
                    id=account_id,
                    provider="icloud",
                    label="iCloud",
                    tenant_kind="personal",
                    status=AccountStatus.CONNECTED,
                ),
                msal_account_id=None,
                at=utc_now(),
            )

        async def stop() -> None:
            pass

        return stop

    starters.append(start)
    return ICloudCalendarProvider(account_id, store_id)
