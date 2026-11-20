"""Read-only Microsoft Graph calendar provider.

It reads calendars and `calendarView` (which returns recurring series already expanded into
occurrences and exceptions) and nothing else: no write call exists here. Every failure is a
`CalendarProviderError` carrying only its code, never upstream text, URLs or the token.

Hostile or broken responses fail the whole read instead of yielding partial data, because a sync
treats whatever a provider returns as the full truth for a window.
"""

import asyncio
import hashlib
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import quote, urlsplit
from uuid import UUID, uuid5

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from packages.core.settings import outlook_mailbox
from packages.integrations.outlook.models import CalendarAccount, CalendarEvent, CalendarInfo
from packages.integrations.outlook.provider import (
    CalendarProviderError,
    RateLimitedError,
    SignInExpiredError,
)
from packages.integrations.outlook.untrusted import MAX_UNTRUSTED_LENGTH, UntrustedText

GRAPH_HOST = "graph.microsoft.com"
GRAPH_BASE = f"https://{GRAPH_HOST}/v1.0"
MAX_PAGES = 50  # bounds a loop of next links; far above what a week of events needs
MAX_RETRIES = 1  # a throttled call is waited out once, then reported
MAX_RETRY_AFTER_SECONDS = 60  # a longer wait is reported to the owner, not slept through
DEFAULT_RETRY_AFTER_SECONDS = 10
REQUEST_TIMEOUT_SECONDS = 20.0
_NAMESPACE = UUID("a3b1c6de-4f3a-4d0a-9c53-2f5e8b7d1a90")
_EVENT_FIELDS = (
    "id,subject,start,end,isAllDay,isCancelled,type,location,organizer,attendees,"
    "seriesMasterId,webLink,originalStartTimeZone"
)


class AccessTokenSource(Protocol):
    async def access_token(self, account_id: UUID) -> str:
        """A current delegated access token for the account.

        Raises SignInExpiredError or ConsentRequiredError; the sign-in code (slice 6) decides which.
        """
        ...


def build_graph_client() -> httpx.AsyncClient:
    """A client that never follows redirects, so a bearer token cannot be forwarded elsewhere."""
    return httpx.AsyncClient(
        follow_redirects=False,
        timeout=httpx.Timeout(REQUEST_TIMEOUT_SECONDS),
        trust_env=False,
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


def _retry_after(raw: str | None) -> int:
    if raw is not None and raw.isascii() and raw.isdigit() and len(raw) <= 9:
        return max(1, int(raw))
    return DEFAULT_RETRY_AFTER_SECONDS


def _text(value: str | None) -> UntrustedText:
    return UntrustedText((value or "")[:MAX_UNTRUSTED_LENGTH])


def _optional_text(value: str | None) -> UntrustedText | None:
    return None if not value else _text(value)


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


def _utc_param(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("a window needs timezone-aware times")
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class GraphCalendarProvider:
    def __init__(
        self,
        client: httpx.AsyncClient,
        tokens: AccessTokenSource,
        *,
        clock: Callable[[], datetime],
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        shared_mailboxes: Sequence[str] = (),
        get_account: Callable[[UUID], Awaitable[CalendarAccount | None]] | None = None,
    ) -> None:
        self._client = client
        self._tokens = tokens
        self._clock = clock
        self._sleep = sleep
        # Mailboxes the owner named in settings, never read from a response. A bad one is a
        # programming or config error, so it fails construction instead of being skipped.
        boxes = [outlook_mailbox(m) for m in shared_mailboxes]
        if any(m is None for m in boxes):
            raise ValueError("invalid shared mailbox")
        self._get_account = get_account
        self._mailboxes = tuple(dict.fromkeys(m for m in boxes if m is not None))
        # calendar id -> (account, Graph id, mailbox or None for the signed-in user's own)
        self._provider_ids: dict[UUID, tuple[UUID, str, str | None]] = {}

    @property
    def is_demo(self) -> bool:
        return False

    @staticmethod
    def _root(mailbox: str | None) -> str:
        """`/me`, or one named mailbox. The address is checked to a plain SMTP form: one segment."""
        if mailbox is None:
            return f"{GRAPH_BASE}/me"
        return f"{GRAPH_BASE}/users/{quote(mailbox, safe='@')}"

    async def calendars(self, account_id: UUID) -> list[CalendarInfo]:
        """The signed-in user's calendars, then those of each configured shared mailbox.

        One failing mailbox (no access, wrong tenant) fails the whole listing: a partial list would
        read as "the others are gone".
        """
        found: list[CalendarInfo] = []
        mapped: dict[UUID, tuple[UUID, str, str | None]] = {}
        mailboxes = self._mailboxes
        if mailboxes and self._get_account is not None:
            account = await self._get_account(account_id)
            if account is None or account.tenant_kind not in {"work", "school"}:
                mailboxes = ()
        for mailbox in (None, *mailboxes):
            items = await self._pages(
                account_id,
                f"{self._root(mailbox)}/calendars",
                {"$select": "id,name,isDefaultCalendar"},
            )
            for item in items:
                try:
                    raw = _GraphCalendar.model_validate(item)
                    # A shared calendar's id is scoped by its mailbox, so two mailboxes (or the
                    # user's own calendar) can never collide, and its name says whose it is.
                    scope = raw.id
                    if mailbox is not None:
                        digest = hashlib.sha256(f"{mailbox}:{raw.id}".encode()).hexdigest()
                        scope = f"shared:{digest}"
                    name = raw.name if mailbox is None else f"{raw.name or ''} ({mailbox})"
                    found.append(
                        CalendarInfo(
                            id=uuid5(_NAMESPACE, f"{account_id}:{scope}"),
                            account_id=account_id,
                            provider_calendar_id=scope,
                            name=_text(name),
                            # The owner opts in to every other calendar, shared ones included.
                            enabled=raw.isDefaultCalendar and mailbox is None,
                        )
                    )
                    mapped[found[-1].id] = (account_id, raw.id, mailbox)
                except (ValidationError, ValueError):
                    raise CalendarProviderError from None
        self._provider_ids.update(mapped)  # only after every mailbox was read
        return found

    async def events(
        self, account_id: UUID, calendar_id: UUID, start: datetime, end: datetime
    ) -> list[CalendarEvent]:
        provider_id, mailbox = await self._provider_calendar(account_id, calendar_id)
        url = f"{self._root(mailbox)}/calendars/{quote(provider_id, safe='')}/calendarView"
        items = await self._pages(
            account_id,
            url,
            {
                "startDateTime": _utc_param(start),
                "endDateTime": _utc_param(end),
                "$select": _EVENT_FIELDS,
            },
        )
        fetched_at = self._clock()
        events: list[CalendarEvent] = []
        for item in items:
            try:
                raw = _GraphEvent.model_validate(item)
                if raw.isCancelled:
                    continue  # a cancelled meeting is gone; the sync will hide a stored copy
                events.append(self._event(account_id, calendar_id, raw, fetched_at))
            except (ValidationError, ValueError):
                raise CalendarProviderError from None
        return events

    async def _provider_calendar(
        self, account_id: UUID, calendar_id: UUID
    ) -> tuple[str, str | None]:
        """Graph's id and mailbox for one of this account's calendars, refreshing the list once.

        An unknown calendar is an error, never an empty result: an empty answer would make a sync
        mark every stored event of that calendar removed.
        """
        known = self._provider_ids.get(calendar_id)
        if known is None or known[0] != account_id:
            await self.calendars(account_id)
            known = self._provider_ids.get(calendar_id)
        if known is None or known[0] != account_id:
            raise CalendarProviderError
        return known[1], known[2]

    @staticmethod
    def _event(
        account_id: UUID, calendar_id: UUID, raw: _GraphEvent, fetched_at: datetime
    ) -> CalendarEvent:
        link = raw.webLink if raw.webLink and raw.webLink.startswith("https://") else None
        common: dict[str, Any] = {
            "account_id": account_id,
            "calendar_id": calendar_id,
            "provider_event_id": raw.id,
            "series_id": raw.seriesMasterId,
            "subject": _text(raw.subject),
            "location": _optional_text(raw.location.displayName if raw.location else None),
            "organizer": _optional_text(_person_name(raw.organizer)),
            "attendees": tuple(
                _text(name) for name in (_person_name(p) for p in raw.attendees) if name
            ),
            "source_link": link,
            "fetched_at": fetched_at,
        }
        if raw.isAllDay:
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
        self, account_id: UUID, url: str, params: dict[str, str]
    ) -> list[dict[str, Any]]:
        """Every item of a paged collection. The next link is followed whole, and only on Graph."""
        items: list[dict[str, Any]] = []
        next_url: str | None = url
        next_params: dict[str, str] | None = params
        for _ in range(MAX_PAGES):
            if next_url is None:
                return items
            payload = await self._get(account_id, next_url, next_params)
            try:
                page = _Page.model_validate(payload)
            except ValidationError:
                raise CalendarProviderError from None
            for item in page.value:
                if not isinstance(item, dict):
                    raise CalendarProviderError
                items.append(item)  # pyright: ignore[reportUnknownArgumentType]
            if page.next_link is not None and not _is_graph_url(page.next_link):
                raise CalendarProviderError
            next_url, next_params = page.next_link, None
        raise CalendarProviderError  # still more pages after MAX_PAGES

    async def _get(
        self, account_id: UUID, url: str, params: dict[str, str] | None
    ) -> dict[str, Any]:
        for attempt in range(MAX_RETRIES + 1):
            token = await self._tokens.access_token(account_id)
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "Prefer": 'outlook.timezone="UTC"',
            }
            try:
                response = await self._client.get(url, params=params, headers=headers)
            except httpx.HTTPError:
                raise CalendarProviderError from None
            if response.status_code == 429:
                wait = _retry_after(response.headers.get("Retry-After"))
                if attempt >= MAX_RETRIES or wait > MAX_RETRY_AFTER_SECONDS:
                    raise RateLimitedError(wait)
                await self._sleep(wait)
                continue
            if response.status_code == 401:
                raise SignInExpiredError
            if response.status_code != 200:
                raise CalendarProviderError
            try:
                payload: Any = response.json()
            except ValueError:
                raise CalendarProviderError from None
            if not isinstance(payload, dict):
                raise CalendarProviderError
            return payload  # pyright: ignore[reportUnknownVariableType]
        raise CalendarProviderError
