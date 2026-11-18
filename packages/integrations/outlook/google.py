"""Read-only Google Calendar provider.

It reads `calendarList` and `events.list` with `singleEvents=true` (recurring series arrive already
expanded into occurrences) and nothing else: no write call exists here. The origin is fixed and
pagination uses Google's `nextPageToken`, so no server-supplied URL is ever followed. Every failure
is a `CalendarProviderError` carrying only its code, never upstream text, URLs or the token, and
nothing is logged.

Only the fields the calendar records keep are requested (`fields=`), and a malformed or hostile
response fails the whole read instead of yielding partial data, because a sync treats whatever a
provider returns as the full truth for a window.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import quote
from uuid import UUID, uuid5

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from packages.integrations.outlook.graph import AccessTokenSource
from packages.integrations.outlook.models import CalendarEvent, CalendarInfo
from packages.integrations.outlook.provider import (
    CalendarProviderError,
    ConsentRequiredError,
    RateLimitedError,
    SignInExpiredError,
)
from packages.integrations.outlook.untrusted import MAX_UNTRUSTED_LENGTH, UntrustedText

GOOGLE_BASE = "https://www.googleapis.com/calendar/v3"
MAX_PAGES = 50  # bounds a loop of page tokens; far above what a week of events needs
MAX_RETRIES = 1  # a throttled or briefly unavailable call is waited out once, then reported
MAX_RETRY_AFTER_SECONDS = 60  # a longer wait is reported to the owner, not slept through
DEFAULT_RETRY_AFTER_SECONDS = 10
PAGE_SIZE = 250
MAX_ATTENDEES = 100  # Google truncates the attendee list server-side
REQUEST_TIMEOUT_SECONDS = 20.0
_NAMESPACE = UUID("5d0c7b92-81e4-4c1b-b6a7-0f3e9a4d2c68")
_RATE_REASONS = frozenset({"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded"})
_CONSENT_REASONS = frozenset({"insufficientPermissions", "forbidden", "accessNotConfigured"})
_CALENDAR_FIELDS = "nextPageToken,items(id,summary,primary)"
_EVENT_FIELDS = (
    "nextPageToken,items(id,status,summary,location,organizer(displayName,email),"
    "attendees(displayName,email),start,end,recurringEventId,htmlLink)"
)


def build_google_client() -> httpx.AsyncClient:
    """A client that never follows redirects, so a bearer token cannot be forwarded elsewhere."""
    return httpx.AsyncClient(
        follow_redirects=False,
        timeout=httpx.Timeout(REQUEST_TIMEOUT_SECONDS),
        trust_env=False,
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


class _GoogleEvent(_Wire):
    id: str = Field(min_length=1)
    status: str | None = None
    summary: str | None = None
    location: str | None = None
    organizer: _Person | None = None
    attendees: list[_Person] = Field(default_factory=lambda: list[_Person]())
    start: _Stamp
    end: _Stamp
    recurringEventId: str | None = None
    htmlLink: str | None = None


class _GoogleCalendar(_Wire):
    id: str = Field(min_length=1)
    summary: str | None = None
    primary: bool = False


class _Page(_Wire):
    items: list[Any] = Field(default_factory=lambda: list[Any]())
    nextPageToken: str | None = None


def _retry_after(raw: str | None) -> int:
    if raw is not None and raw.isascii() and raw.isdigit() and len(raw) <= 9:
        return max(1, int(raw))
    return DEFAULT_RETRY_AFTER_SECONDS


def _text(value: str | None) -> UntrustedText:
    return UntrustedText((value or "")[:MAX_UNTRUSTED_LENGTH])


def _optional_text(value: str | None) -> UntrustedText | None:
    return None if not value else _text(value)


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


def _utc_param(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("a window needs timezone-aware times")
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _error_reason(response: httpx.Response) -> str | None:
    """Google's machine-readable reason for a 403, if the body has one. Never kept or surfaced."""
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
        clock: Callable[[], datetime],
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client
        self._tokens = tokens
        self._clock = clock
        self._sleep = sleep
        self._provider_ids: dict[UUID, tuple[UUID, str]] = {}  # calendar id -> (account, Google id)

    @property
    def is_demo(self) -> bool:
        return False

    async def calendars(self, account_id: UUID) -> list[CalendarInfo]:
        items = await self._pages(
            account_id,
            f"{GOOGLE_BASE}/users/me/calendarList",
            {"fields": _CALENDAR_FIELDS, "maxResults": str(PAGE_SIZE)},
        )
        found: list[CalendarInfo] = []
        for item in items:
            try:
                raw = _GoogleCalendar.model_validate(item)
                found.append(
                    CalendarInfo(
                        id=uuid5(_NAMESPACE, f"{account_id}:{raw.id}"),
                        account_id=account_id,
                        provider_calendar_id=raw.id,
                        name=_text(raw.summary),
                        enabled=raw.primary,  # the owner opts in to the others
                    )
                )
            except (ValidationError, ValueError):
                raise CalendarProviderError from None
        for calendar in found:
            self._provider_ids[calendar.id] = (account_id, calendar.provider_calendar_id)
        return found

    async def events(
        self, account_id: UUID, calendar_id: UUID, start: datetime, end: datetime
    ) -> list[CalendarEvent]:
        provider_id = await self._provider_calendar_id(account_id, calendar_id)
        url = f"{GOOGLE_BASE}/calendars/{quote(provider_id, safe='')}/events"
        items = await self._pages(
            account_id,
            url,
            {
                "timeMin": _utc_param(start),
                "timeMax": _utc_param(end),
                "singleEvents": "true",
                "showDeleted": "false",
                "orderBy": "startTime",
                "maxAttendees": str(MAX_ATTENDEES),
                "maxResults": str(PAGE_SIZE),
                "fields": _EVENT_FIELDS,
            },
        )
        fetched_at = self._clock()
        events: list[CalendarEvent] = []
        for item in items:
            try:
                raw = _GoogleEvent.model_validate(item)
                if raw.status == "cancelled":
                    continue  # a cancelled meeting is gone; the sync will hide a stored copy
                events.append(self._event(account_id, calendar_id, raw, fetched_at))
            except (ValidationError, ValueError):
                raise CalendarProviderError from None
        return events

    async def _provider_calendar_id(self, account_id: UUID, calendar_id: UUID) -> str:
        """Google's id for one of this account's calendars, refreshing the list once if unknown.

        An unknown calendar is an error, never an empty result: an empty answer would make a sync
        mark every stored event of that calendar removed.
        """
        known = self._provider_ids.get(calendar_id)
        if known is None or known[0] != account_id:
            await self.calendars(account_id)
            known = self._provider_ids.get(calendar_id)
        if known is None or known[0] != account_id:
            raise CalendarProviderError
        return known[1]

    @staticmethod
    def _event(
        account_id: UUID, calendar_id: UUID, raw: _GoogleEvent, fetched_at: datetime
    ) -> CalendarEvent:
        link = raw.htmlLink if raw.htmlLink and raw.htmlLink.startswith("https://") else None
        common: dict[str, Any] = {
            "account_id": account_id,
            "calendar_id": calendar_id,
            "provider_event_id": raw.id,
            "series_id": raw.recurringEventId,
            "subject": _text(raw.summary),
            "location": _optional_text(raw.location),
            "organizer": _optional_text(_person_name(raw.organizer)),
            "attendees": tuple(
                _text(name) for name in (_person_name(p) for p in raw.attendees) if name
            ),
            "source_link": link,
            "fetched_at": fetched_at,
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
        self, account_id: UUID, url: str, params: dict[str, str]
    ) -> list[dict[str, Any]]:
        """Every item of a paged collection, following page tokens on the one fixed URL."""
        items: list[dict[str, Any]] = []
        page_token: str | None = None
        for _ in range(MAX_PAGES):
            query = params if page_token is None else {**params, "pageToken": page_token}
            payload = await self._get(account_id, url, query)
            try:
                page = _Page.model_validate(payload)
            except ValidationError:
                raise CalendarProviderError from None
            for item in page.items:
                if not isinstance(item, dict):
                    raise CalendarProviderError
                items.append(item)  # pyright: ignore[reportUnknownArgumentType]
            if not page.nextPageToken:
                return items
            page_token = page.nextPageToken
        raise CalendarProviderError  # still more pages after MAX_PAGES

    async def _get(self, account_id: UUID, url: str, params: dict[str, str]) -> dict[str, Any]:
        for attempt in range(MAX_RETRIES + 1):
            token = await self._tokens.access_token(account_id)
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            try:
                response = await self._client.get(url, params=params, headers=headers)
            except httpx.HTTPError:
                raise CalendarProviderError from None
            status = response.status_code
            if status == 403:
                reason = _error_reason(response)
                if reason in _CONSENT_REASONS:
                    raise ConsentRequiredError
                if reason not in _RATE_REASONS:
                    raise CalendarProviderError
                status = 429  # Google reports some throttling as 403
            if status in (429, 503):
                wait = _retry_after(response.headers.get("Retry-After"))
                if attempt >= MAX_RETRIES or wait > MAX_RETRY_AFTER_SECONDS:
                    if status == 429:
                        raise RateLimitedError(wait)
                    raise CalendarProviderError
                await self._sleep(wait)
                continue
            if status == 401:
                raise SignInExpiredError
            if status != 200:
                raise CalendarProviderError
            try:
                payload: Any = response.json()
            except ValueError:
                raise CalendarProviderError from None
            if not isinstance(payload, dict):
                raise CalendarProviderError
            return payload  # pyright: ignore[reportUnknownVariableType]
        raise CalendarProviderError
