"""Read-only Microsoft Graph calendar provider (Outlook.com, Microsoft 365 work and school).

It reads `/calendars` and `calendarView`, which returns recurring series already expanded into
occurrences, edited occurrences at their new time and cancelled ones flagged. No write call exists
here. Times are requested in UTC (`Prefer: outlook.timezone="UTC"`). Only Graph's own next links
are followed. Every failure is a `ProviderError` carrying only its code; a malformed response fails
the whole read rather than yielding a partial month.

Permission: delegated `Calendars.ReadBasic` (everything but body, attachments and extensions), plus
`Calendars.Read.Shared` only when the owner configures shared mailboxes.
"""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlsplit
from uuid import UUID, uuid5

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from packages.calendar.models import (
    AccountKind,
    CalendarEvent,
    CalendarSource,
    safe_link,
)
from packages.calendar.provider import (
    AccessTokenSource,
    ProviderError,
    RateLimitedError,
    ReconnectRequiredError,
)
from packages.calendar.providers._wire import (
    MAX_PAGES,
    MAX_RETRIES,
    MAX_RETRY_AFTER_SECONDS,
    optional_text,
    retry_after,
    text,
    utc_param,
)
from packages.core.settings import outlook_mailbox

GRAPH_HOST = "graph.microsoft.com"
GRAPH_BASE = f"https://{GRAPH_HOST}/v1.0"
_NAMESPACE = UUID("a3b1c6de-4f3a-4d0a-9c53-2f5e8b7d1a90")
_SHARED = "shared:"
EVENT_FIELDS = (
    "id,subject,start,end,isAllDay,isCancelled,location,organizer,attendees,"
    "seriesMasterId,webLink,originalStartTimeZone,onlineMeeting"
)


class _Wire(BaseModel):
    model_config = ConfigDict(extra="ignore")


class _Stamp(_Wire):
    dateTime: str
    timeZone: str


class _Address(_Wire):
    name: str | None = None
    address: str | None = None


class _Person(_Wire):
    emailAddress: _Address | None = None


class _Location(_Wire):
    displayName: str | None = None


class _OnlineMeeting(_Wire):
    joinUrl: str | None = None


class _GraphEvent(_Wire):
    id: str = Field(min_length=1)
    subject: str | None = None
    start: _Stamp
    end: _Stamp
    isAllDay: bool = False
    isCancelled: bool = False
    location: _Location | None = None
    organizer: _Person | None = None
    attendees: list[_Person] = Field(default_factory=lambda: list[_Person]())
    seriesMasterId: str | None = None
    webLink: str | None = None
    originalStartTimeZone: str | None = None
    onlineMeeting: _OnlineMeeting | None = None


class _GraphCalendar(_Wire):
    id: str = Field(min_length=1)
    name: str | None = None
    isDefaultCalendar: bool = False


class _Page(_Wire):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    value: list[Any]
    next_link: str | None = Field(default=None, alias="@odata.nextLink")


def _is_graph_url(link: str) -> bool:
    """Only an absolute https URL on Graph's own host and default port may be followed."""
    try:
        parts = urlsplit(link)
        return (
            parts.scheme == "https"
            and parts.hostname == GRAPH_HOST
            and parts.port is None
            and parts.username is None
            and parts.password is None
        )
    except ValueError:
        return False


def _person_name(person: _Person | None) -> str | None:
    if person is None or person.emailAddress is None:
        return None
    return person.emailAddress.name or person.emailAddress.address


def _instant(stamp: _Stamp) -> datetime:
    """A wire timestamp as a UTC instant. UTC was requested, so anything else is refused."""
    if stamp.timeZone.upper() != "UTC":
        raise ValueError("not UTC")
    moment = datetime.fromisoformat(stamp.dateTime)
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


class GraphCalendarProvider:
    def __init__(
        self,
        client: httpx.AsyncClient,
        tokens: AccessTokenSource,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        shared_mailboxes: Sequence[str] = (),
        kind_of: Callable[[UUID], Awaitable[AccountKind | None]] | None = None,
    ) -> None:
        self._client = client
        self._tokens = tokens
        self._sleep = sleep
        # Mailboxes the owner named in settings, never read from a response. A bad one is a
        # configuration error, so it fails construction instead of being skipped.
        boxes = [outlook_mailbox(m) for m in shared_mailboxes]
        if any(m is None for m in boxes):
            raise ValueError("invalid shared mailbox")
        self._mailboxes = tuple(dict.fromkeys(m for m in boxes if m is not None))
        self._kind_of = kind_of

    @property
    def is_demo(self) -> bool:
        return False

    @staticmethod
    def _root(mailbox: str | None) -> str:
        """`/me`, or one configured mailbox (a plain SMTP address: one path segment)."""
        return f"{GRAPH_BASE}/me" if mailbox is None else f"{GRAPH_BASE}/users/{mailbox}"

    async def _shared_for(self, connection_id: UUID) -> tuple[str, ...]:
        """Shared mailboxes apply to work and school accounts only."""
        if not self._mailboxes or self._kind_of is None:
            return ()
        return self._mailboxes if await self._kind_of(connection_id) in {"work", "school"} else ()

    async def calendars(self, connection_id: UUID) -> list[CalendarSource]:
        """The signed-in user's calendars, then each configured shared mailbox's. One failing
        mailbox fails the listing: a partial list would read as "the others are gone"."""
        found: list[CalendarSource] = []
        for mailbox in (None, *await self._shared_for(connection_id)):
            items = await self._pages(
                connection_id,
                f"{self._root(mailbox)}/calendars",
                {"$select": "id,name,isDefaultCalendar", "$top": "100"},
            )
            for item in items:
                try:
                    raw = _GraphCalendar.model_validate(item)
                    provider_id = raw.id if mailbox is None else f"{_SHARED}{mailbox}:{raw.id}"
                    name = raw.name if mailbox is None else f"{raw.name or ''} ({mailbox})"
                    default = raw.isDefaultCalendar and mailbox is None
                    found.append(
                        CalendarSource(
                            id=uuid5(_NAMESPACE, f"{connection_id}:{provider_id}"),
                            connection_id=connection_id,
                            provider_calendar_id=provider_id,
                            name=text(name),
                            is_default=default,
                            enabled=default,  # the owner opts in to every other calendar
                        )
                    )
                except (ValidationError, ValueError):
                    raise ProviderError from None
        return found

    def _locate(self, calendar: CalendarSource) -> tuple[str, str | None]:
        """Graph's calendar id and mailbox for a source; a shared one must still be configured."""
        provider_id = calendar.provider_calendar_id
        if not provider_id.startswith(_SHARED):
            return provider_id, None
        mailbox, _, graph_id = provider_id.removeprefix(_SHARED).partition(":")
        if mailbox not in self._mailboxes or not graph_id:
            raise ProviderError
        return graph_id, mailbox

    async def events(
        self, connection_id: UUID, calendar: CalendarSource, start: datetime, end: datetime
    ) -> list[CalendarEvent]:
        if calendar.connection_id != connection_id:
            raise ProviderError
        graph_id, mailbox = self._locate(calendar)
        url = f"{self._root(mailbox)}/calendars/{quote(graph_id, safe='')}/calendarView"
        items = await self._pages(
            connection_id,
            url,
            {
                "startDateTime": utc_param(start),
                "endDateTime": utc_param(end),
                "$select": EVENT_FIELDS,
                "$top": "100",
            },
        )
        events: list[CalendarEvent] = []
        for item in items:
            try:
                raw = _GraphEvent.model_validate(item)
                if raw.isCancelled:
                    continue  # a cancelled meeting or occurrence is not shown
                events.append(self._event(connection_id, calendar.id, raw))
            except (ValidationError, ValueError):
                raise ProviderError from None
        return events

    @staticmethod
    def _event(connection_id: UUID, calendar_id: UUID, raw: _GraphEvent) -> CalendarEvent:
        common: dict[str, Any] = {
            "connection_id": connection_id,
            "calendar_id": calendar_id,
            "provider_event_id": raw.id,
            "series_id": raw.seriesMasterId,
            "title": text(raw.subject),
            "location": optional_text(raw.location.displayName if raw.location else None),
            "organizer": optional_text(_person_name(raw.organizer)),
            "attendees": tuple(
                text(name) for name in (_person_name(p) for p in raw.attendees) if name
            ),
            "web_link": safe_link(raw.webLink),
            "meeting_link": safe_link(raw.onlineMeeting.joinUrl if raw.onlineMeeting else None),
        }
        if raw.isAllDay:  # Graph sends all-day bounds as midnights; the dates are what matter
            return CalendarEvent(
                **common,
                all_day=True,
                start_date=_instant(raw.start).date(),
                end_date=_instant(raw.end).date(),
            )
        return CalendarEvent(
            **common,
            starts_at=_instant(raw.start),
            ends_at=_instant(raw.end),
            time_zone=raw.originalStartTimeZone or "UTC",
        )

    async def _pages(
        self, connection_id: UUID, url: str, params: dict[str, str]
    ) -> list[dict[str, Any]]:
        """Every item of a paged collection. The next link is followed whole, and only on Graph."""
        items: list[dict[str, Any]] = []
        next_url: str | None = url
        next_params: dict[str, str] | None = params
        for _ in range(MAX_PAGES):
            if next_url is None:
                return items
            payload = await self._get(connection_id, next_url, next_params)
            try:
                page = _Page.model_validate(payload)
            except ValidationError:
                raise ProviderError from None
            for item in page.value:
                if not isinstance(item, dict):
                    raise ProviderError
                items.append(item)  # pyright: ignore[reportUnknownArgumentType]
            if page.next_link is not None and not _is_graph_url(page.next_link):
                raise ProviderError
            next_url, next_params = page.next_link, None
        raise ProviderError  # still more pages after MAX_PAGES

    async def _get(
        self, connection_id: UUID, url: str, params: dict[str, str] | None
    ) -> dict[str, Any]:
        for attempt in range(MAX_RETRIES + 1):
            token = await self._tokens.access_token(connection_id)
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "Prefer": 'outlook.timezone="UTC"',
            }
            try:
                response = await self._client.get(url, params=params, headers=headers)
            except httpx.HTTPError:
                raise ProviderError from None
            status = response.status_code
            if status in (429, 503):
                wait = retry_after(response.headers.get("Retry-After"))
                if attempt >= MAX_RETRIES or wait > MAX_RETRY_AFTER_SECONDS:
                    raise RateLimitedError(wait) if status == 429 else ProviderError()
                await self._sleep(wait)
                continue
            if status == 401:
                raise ReconnectRequiredError
            if status != 200:
                raise ProviderError
            try:
                payload: Any = response.json()
            except ValueError:
                raise ProviderError from None
            if not isinstance(payload, dict):
                raise ProviderError
            return payload  # pyright: ignore[reportUnknownVariableType]
        raise ProviderError
