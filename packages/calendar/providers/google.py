"""Read-only Google Calendar provider (Gmail and Google Workspace accounts).

It reads `calendarList` and `events.list` with `singleEvents=true`, so recurring series arrive as
occurrences (an edited occurrence at its new time; a cancelled one has `status: cancelled` and is
left out). Invitations are events on the invitee's own calendar, so they appear like any other.
No write call exists here. The origin is fixed and pagination uses `nextPageToken`, so no
server-supplied URL is ever followed. Only the fields kept are requested (`fields=`). Every failure
is a `ProviderError` with a code only; a malformed response fails the whole read.

Scopes: `calendar.calendarlist.readonly` and `calendar.events.readonly`.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import quote
from uuid import UUID, uuid5

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from packages.calendar.models import CalendarEvent, CalendarSource, safe_link
from packages.calendar.provider import (
    AccessTokenSource,
    ConsentRequiredError,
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

GOOGLE_BASE = "https://www.googleapis.com/calendar/v3"
PAGE_SIZE = 250
MAX_ATTENDEES = 100
_NAMESPACE = UUID("5d0c7b92-81e4-4c1b-b6a7-0f3e9a4d2c68")
_RATE_REASONS = frozenset({"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded"})
_CONSENT_REASONS = frozenset({"insufficientPermissions", "forbidden", "accessNotConfigured"})
CALENDAR_FIELDS = "nextPageToken,items(id,summary,primary,hidden)"
EVENT_FIELDS = (
    "nextPageToken,items(id,status,summary,location,organizer(displayName,email),"
    "attendees(displayName,email),start,end,recurringEventId,htmlLink,hangoutLink,"
    "conferenceData(entryPoints(entryPointType,uri)))"
)


class _Wire(BaseModel):
    model_config = ConfigDict(extra="ignore")


class _Stamp(_Wire):
    date: str | None = None  # all-day events
    dateTime: str | None = None  # RFC 3339 with an offset
    timeZone: str | None = None


class _Person(_Wire):
    displayName: str | None = None
    email: str | None = None


class _EntryPoint(_Wire):
    entryPointType: str | None = None
    uri: str | None = None


class _Conference(_Wire):
    entryPoints: list[_EntryPoint] = Field(default_factory=lambda: list[_EntryPoint]())


class _GoogleEvent(_Wire):
    id: str = Field(min_length=1)
    status: str | None = None
    summary: str | None = None
    location: str | None = None
    organizer: _Person | None = None
    attendees: list[_Person] = Field(default_factory=lambda: list[_Person]())
    start: _Stamp | None = None
    end: _Stamp | None = None
    recurringEventId: str | None = None
    htmlLink: str | None = None
    hangoutLink: str | None = None
    conferenceData: _Conference | None = None

    @property
    def meeting_link(self) -> str | None:
        """Meet's link, else the first video entry point of another conference (Zoom, Teams)."""
        if link := safe_link(self.hangoutLink):
            return link
        for entry in self.conferenceData.entryPoints if self.conferenceData else []:
            if entry.entryPointType == "video" and (link := safe_link(entry.uri)):
                return link
        return None


class _GoogleCalendar(_Wire):
    id: str = Field(min_length=1)
    summary: str | None = None
    primary: bool = False
    hidden: bool = False


class _Page(_Wire):
    items: list[Any] = Field(default_factory=lambda: list[Any]())
    nextPageToken: str | None = None


def _person_name(person: _Person | None) -> str | None:
    return None if person is None else person.displayName or person.email


def _instant(stamp: _Stamp) -> datetime:
    """A wire timestamp as a UTC instant. An offset is required: a bare local time is refused."""
    if stamp.dateTime is None:
        raise ValueError("no dateTime")
    moment = datetime.fromisoformat(stamp.dateTime)
    if moment.tzinfo is None:
        raise ValueError("no offset")
    return moment.astimezone(UTC)


def _day(stamp: _Stamp) -> date:
    if stamp.date is None:
        raise ValueError("no date")
    return date.fromisoformat(stamp.date)


def _error_reason(response: httpx.Response) -> str | None:
    """Google's machine-readable reason for a 403, if any. Never kept or surfaced."""
    try:
        body: Any = response.json()
        reason: Any = body["error"]["errors"][0]["reason"]
    except (ValueError, KeyError, IndexError, TypeError):
        return None
    return reason if isinstance(reason, str) else None


class GoogleCalendarProvider:
    def __init__(
        self,
        client: httpx.AsyncClient,
        tokens: AccessTokenSource,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client
        self._tokens = tokens
        self._sleep = sleep

    @property
    def is_demo(self) -> bool:
        return False

    async def calendars(self, connection_id: UUID) -> list[CalendarSource]:
        items = await self._pages(
            connection_id,
            f"{GOOGLE_BASE}/users/me/calendarList",
            {"fields": CALENDAR_FIELDS, "maxResults": str(PAGE_SIZE), "showHidden": "false"},
        )
        found: list[CalendarSource] = []
        for item in items:
            try:
                raw = _GoogleCalendar.model_validate(item)
                if raw.hidden:
                    continue
                found.append(
                    CalendarSource(
                        id=uuid5(_NAMESPACE, f"{connection_id}:{raw.id}"),
                        connection_id=connection_id,
                        provider_calendar_id=raw.id,
                        name=text(raw.summary),
                        is_default=raw.primary,
                        enabled=raw.primary,  # the owner opts in to the others
                    )
                )
            except (ValidationError, ValueError):
                raise ProviderError from None
        return found

    async def events(
        self, connection_id: UUID, calendar: CalendarSource, start: datetime, end: datetime
    ) -> list[CalendarEvent]:
        if calendar.connection_id != connection_id:
            raise ProviderError
        url = f"{GOOGLE_BASE}/calendars/{quote(calendar.provider_calendar_id, safe='')}/events"
        items = await self._pages(
            connection_id,
            url,
            {
                "timeMin": utc_param(start),
                "timeMax": utc_param(end),
                "singleEvents": "true",
                "showDeleted": "false",
                "orderBy": "startTime",
                "maxAttendees": str(MAX_ATTENDEES),
                "maxResults": str(PAGE_SIZE),
                "fields": EVENT_FIELDS,
            },
        )
        events: list[CalendarEvent] = []
        for item in items:
            try:
                raw = _GoogleEvent.model_validate(item)
                if raw.status == "cancelled":
                    continue  # a cancelled event or occurrence is not shown
                events.append(self._event(connection_id, calendar.id, raw))
            except (ValidationError, ValueError):
                raise ProviderError from None
        return events

    @staticmethod
    def _event(connection_id: UUID, calendar_id: UUID, raw: _GoogleEvent) -> CalendarEvent:
        if raw.start is None or raw.end is None:
            raise ValueError("no start or end")
        common: dict[str, Any] = {
            "connection_id": connection_id,
            "calendar_id": calendar_id,
            "provider_event_id": raw.id,
            "series_id": raw.recurringEventId,
            "title": text(raw.summary),
            "location": optional_text(raw.location),
            "organizer": optional_text(_person_name(raw.organizer)),
            "attendees": tuple(
                text(name) for name in (_person_name(p) for p in raw.attendees) if name
            ),
            "web_link": safe_link(raw.htmlLink),
            "meeting_link": raw.meeting_link,
        }
        if raw.start.date is not None:  # all-day: dates, end exclusive; both ends must agree
            if raw.end.date is None:
                raise ValueError("mixed start and end")
            return CalendarEvent(
                **common, all_day=True, start_date=_day(raw.start), end_date=_day(raw.end)
            )
        return CalendarEvent(
            **common,
            starts_at=_instant(raw.start),
            ends_at=_instant(raw.end),
            time_zone=raw.start.timeZone or "UTC",
        )

    async def _pages(
        self, connection_id: UUID, url: str, params: dict[str, str]
    ) -> list[dict[str, Any]]:
        """Every item of a paged collection, following page tokens on the one fixed URL."""
        items: list[dict[str, Any]] = []
        page_token: str | None = None
        for _ in range(MAX_PAGES):
            query = params if page_token is None else {**params, "pageToken": page_token}
            payload = await self._get(connection_id, url, query)
            try:
                page = _Page.model_validate(payload)
            except ValidationError:
                raise ProviderError from None
            for item in page.items:
                if not isinstance(item, dict):
                    raise ProviderError
                items.append(item)  # pyright: ignore[reportUnknownArgumentType]
            if not page.nextPageToken:
                return items
            page_token = page.nextPageToken
        raise ProviderError  # still more pages after MAX_PAGES

    async def _get(self, connection_id: UUID, url: str, params: dict[str, str]) -> dict[str, Any]:
        for attempt in range(MAX_RETRIES + 1):
            token = await self._tokens.access_token(connection_id)
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            try:
                response = await self._client.get(url, params=params, headers=headers)
            except httpx.HTTPError:
                raise ProviderError from None
            status = response.status_code
            if status == 403:
                reason = _error_reason(response)
                if reason in _CONSENT_REASONS:
                    raise ConsentRequiredError
                if reason not in _RATE_REASONS:
                    raise ProviderError
                status = 429  # Google reports some throttling as 403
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
