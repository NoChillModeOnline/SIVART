"""The Google Calendar provider against mocked HTTP. No network."""

from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import httpx
import pytest
import respx

from packages.integrations.outlook.google import (
    DEFAULT_RETRY_AFTER_SECONDS,
    GOOGLE_BASE,
    MAX_PAGES,
    MAX_RETRY_AFTER_SECONDS,
    GoogleCalendarProvider,
    build_google_client,
)
from packages.integrations.outlook.provider import (
    CalendarProvider,
    CalendarProviderError,
    ConsentRequiredError,
    RateLimitedError,
    SignInExpiredError,
)
from packages.integrations.outlook.untrusted import MAX_UNTRUSTED_LENGTH

ACCOUNT = UUID("11111111-1111-4111-8111-111111111111")
OTHER_ACCOUNT = UUID("22222222-2222-4222-8222-222222222222")
NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
START = datetime(2026, 11, 16, 0, 0, tzinfo=UTC)
END = START + timedelta(days=7)
TOKEN = "tok-secret-value-123"  # pragma: allowlist secret
CAL = "me@example.test"
CAL_URL = f"{GOOGLE_BASE}/users/me/calendarList"
EVENTS_URL = f"{GOOGLE_BASE}/calendars/me%40example.test/events"


class StaticTokens:
    def __init__(self) -> None:
        self.asked: list[UUID] = []

    async def access_token(self, account_id: UUID) -> str:
        self.asked.append(account_id)
        return TOKEN


class Sleeps:
    def __init__(self) -> None:
        self.waited: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.waited.append(seconds)


def _event(event_id: str = "ev-1", **over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": event_id,
        "status": "confirmed",
        "summary": "Planning",
        "location": "Room 4",
        "organizer": {"displayName": "Ana", "email": "ana@example.test"},
        "attendees": [
            {"displayName": "Ben", "email": "ben@example.test"},
            {"email": "no-name@example.test"},
        ],
        "start": {"dateTime": "2026-11-17T09:00:00-05:00", "timeZone": "America/New_York"},
        "end": {"dateTime": "2026-11-17T10:00:00-05:00", "timeZone": "America/New_York"},
        "htmlLink": "https://www.google.com/calendar/event?eid=abc",
    }
    base.update(over)
    return base


@pytest.fixture
def sleeps() -> Sleeps:
    return Sleeps()


@pytest.fixture
def tokens() -> StaticTokens:
    return StaticTokens()


@pytest.fixture
async def provider(sleeps: Sleeps, tokens: StaticTokens):  # type: ignore[no-untyped-def]
    async with build_google_client() as client:
        yield GoogleCalendarProvider(client, tokens, clock=lambda: NOW, sleep=sleeps)


async def _calendar_id(provider: GoogleCalendarProvider, router: respx.MockRouter) -> UUID:
    router.get(CAL_URL).respond(json={"items": [{"id": CAL, "summary": "Me", "primary": True}]})
    return (await provider.calendars(ACCOUNT))[0].id


def test_is_a_calendar_provider_and_not_a_demo(provider: GoogleCalendarProvider) -> None:
    typed: CalendarProvider = provider
    assert typed.is_demo is False


@respx.mock
async def test_calendars_map_and_only_primary_is_enabled(provider: GoogleCalendarProvider) -> None:
    route = respx.get(CAL_URL).respond(
        json={
            "items": [
                {"id": CAL, "summary": "Me", "primary": True},
                {"id": "team@group.calendar.google.com", "summary": "Team"},
            ]
        }
    )
    found = await provider.calendars(ACCOUNT)
    assert [(c.provider_calendar_id, c.enabled) for c in found] == [
        (CAL, True),
        ("team@group.calendar.google.com", False),
    ]
    assert found[0].name.reveal() == "Me"
    assert found[0].account_id == ACCOUNT
    request = route.calls.last.request
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    query = parse_qs(urlsplit(str(request.url)).query)
    assert "items(id,summary,primary)" in query["fields"][0]
    assert request.url.host == "www.googleapis.com"


@respx.mock
async def test_calendar_ids_are_per_account(provider: GoogleCalendarProvider) -> None:
    respx.get(CAL_URL).respond(json={"items": [{"id": CAL, "primary": True}]})
    first = await provider.calendars(ACCOUNT)
    second = await provider.calendars(OTHER_ACCOUNT)
    assert first[0].id != second[0].id


@respx.mock
async def test_pagination_follows_page_tokens_on_the_fixed_url(
    provider: GoogleCalendarProvider,
) -> None:
    def page(request: httpx.Request) -> httpx.Response:
        if "pageToken" not in request.url.params:
            return httpx.Response(200, json={"items": [{"id": "a"}], "nextPageToken": "t2"})
        assert request.url.params["pageToken"] == "t2"
        return httpx.Response(200, json={"items": [{"id": "b"}]})

    respx.get(CAL_URL).mock(side_effect=page)
    assert [c.provider_calendar_id for c in await provider.calendars(ACCOUNT)] == ["a", "b"]


@respx.mock
async def test_endless_page_tokens_fail(provider: GoogleCalendarProvider) -> None:
    route = respx.get(CAL_URL).respond(json={"items": [], "nextPageToken": "again"})
    with pytest.raises(CalendarProviderError):
        await provider.calendars(ACCOUNT)
    assert route.call_count == MAX_PAGES


@respx.mock
async def test_timed_event_is_normalized_to_utc(provider: GoogleCalendarProvider) -> None:
    with respx.mock(assert_all_called=False) as router:
        cal = await _calendar_id(provider, router)
        route = router.get(EVENTS_URL).respond(
            json={"items": [_event(recurringEventId="series-1")]}
        )
        (event,) = await provider.events(ACCOUNT, cal, START, END)
    assert event.starts_at == datetime(2026, 11, 17, 14, 0, tzinfo=UTC)
    assert event.ends_at == datetime(2026, 11, 17, 15, 0, tzinfo=UTC)
    assert event.time_zone == "America/New_York"
    assert event.series_id == "series-1"
    assert event.subject.reveal() == "Planning"
    assert event.location is not None
    assert event.location.reveal() == "Room 4"
    assert event.organizer is not None
    assert event.organizer.reveal() == "Ana"
    assert [a.reveal() for a in event.attendees] == ["Ben", "no-name@example.test"]
    assert event.source_link == "https://www.google.com/calendar/event?eid=abc"
    assert event.key == (ACCOUNT, cal, "ev-1")
    assert event.fetched_at == NOW
    query = parse_qs(urlsplit(str(route.calls.last.request.url)).query)
    assert query["singleEvents"] == ["true"]
    assert query["showDeleted"] == ["false"]
    assert query["timeMin"] == ["2026-11-16T00:00:00Z"]
    assert query["timeMax"] == ["2026-11-23T00:00:00Z"]
    assert "description" not in query["fields"][0]


@respx.mock
async def test_all_day_event_keeps_dates_with_exclusive_end(
    provider: GoogleCalendarProvider,
) -> None:
    with respx.mock(assert_all_called=False) as router:
        cal = await _calendar_id(provider, router)
        router.get(EVENTS_URL).respond(
            json={
                "items": [
                    _event(start={"date": "2026-11-18"}, end={"date": "2026-11-20"}),
                ]
            }
        )
        (event,) = await provider.events(ACCOUNT, cal, START, END)
    assert event.all_day
    assert (event.start_date, event.end_date) == (date(2026, 11, 18), date(2026, 11, 20))
    assert event.starts_at is None
    assert event.time_zone is None


@respx.mock
async def test_cancelled_events_are_skipped_and_untitled_is_empty(
    provider: GoogleCalendarProvider,
) -> None:
    with respx.mock(assert_all_called=False) as router:
        cal = await _calendar_id(provider, router)
        router.get(EVENTS_URL).respond(
            json={
                "items": [
                    _event("gone", status="cancelled"),
                    _event("kept", summary=None, location=None, organizer=None, attendees=[]),
                ]
            }
        )
        (event,) = await provider.events(ACCOUNT, cal, START, END)
    assert event.provider_event_id == "kept"
    assert event.subject.reveal() == ""
    assert event.location is None
    assert event.organizer is None
    assert event.attendees == ()


@respx.mock
async def test_oversized_text_is_cut_and_non_https_link_dropped(
    provider: GoogleCalendarProvider,
) -> None:
    with respx.mock(assert_all_called=False) as router:
        cal = await _calendar_id(provider, router)
        router.get(EVENTS_URL).respond(
            json={"items": [_event(summary="x" * (MAX_UNTRUSTED_LENGTH + 5), htmlLink="http://x")]}
        )
        (event,) = await provider.events(ACCOUNT, cal, START, END)
    assert len(event.subject.reveal()) == MAX_UNTRUSTED_LENGTH
    assert event.source_link is None


@pytest.mark.parametrize(
    "bad",
    [
        {"start": {"dateTime": "2026-11-17T09:00:00"}},  # no offset
        {"start": {"dateTime": "not a time"}},
        {"start": {}},
        {"start": {"date": "2026-11-18"}},  # mixed all-day and timed
        {"id": ""},
        {"end": {"dateTime": "2026-11-17T08:00:00-05:00"}},  # ends before it starts
    ],
)
@respx.mock
async def test_one_malformed_event_fails_the_whole_read(
    provider: GoogleCalendarProvider, bad: dict[str, Any]
) -> None:
    with respx.mock(assert_all_called=False) as router:
        cal = await _calendar_id(provider, router)
        router.get(EVENTS_URL).respond(json={"items": [_event("ok"), _event("bad", **bad)]})
        with pytest.raises(CalendarProviderError):
            await provider.events(ACCOUNT, cal, START, END)


@respx.mock
async def test_unknown_calendar_is_an_error_not_an_empty_list(
    provider: GoogleCalendarProvider,
) -> None:
    respx.get(CAL_URL).respond(json={"items": [{"id": "other"}]})
    events_route = respx.get(EVENTS_URL).respond(json={"items": []})
    with pytest.raises(CalendarProviderError):
        await provider.events(ACCOUNT, UUID(int=7), START, END)
    assert not events_route.called


@respx.mock
async def test_another_accounts_calendar_is_refused(provider: GoogleCalendarProvider) -> None:
    with respx.mock(assert_all_called=False) as router:
        cal = await _calendar_id(provider, router)
        events_route = router.get(EVENTS_URL).respond(json={"items": []})
        router.get(CAL_URL).respond(json={"items": []})
        with pytest.raises(CalendarProviderError):
            await provider.events(OTHER_ACCOUNT, cal, START, END)
        assert not events_route.called


@respx.mock
async def test_window_needs_timezone_aware_times(provider: GoogleCalendarProvider) -> None:
    with respx.mock(assert_all_called=False) as router:
        cal = await _calendar_id(provider, router)
        with pytest.raises(ValueError, match="timezone-aware"):
            await provider.events(ACCOUNT, cal, datetime(2026, 11, 16), END)


@respx.mock
async def test_throttle_is_waited_out_once(
    provider: GoogleCalendarProvider, sleeps: Sleeps
) -> None:
    route = respx.get(CAL_URL).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "3"}),
            httpx.Response(200, json={"items": []}),
        ]
    )
    assert await provider.calendars(ACCOUNT) == []
    assert route.call_count == 2
    assert sleeps.waited == [3]


@respx.mock
async def test_second_throttle_reports_rate_limited(
    provider: GoogleCalendarProvider, sleeps: Sleeps
) -> None:
    respx.get(CAL_URL).respond(429)
    with pytest.raises(RateLimitedError) as caught:
        await provider.calendars(ACCOUNT)
    assert caught.value.retry_after_seconds == DEFAULT_RETRY_AFTER_SECONDS
    assert sleeps.waited == [DEFAULT_RETRY_AFTER_SECONDS]


@respx.mock
async def test_a_long_wait_is_reported_not_slept(
    provider: GoogleCalendarProvider, sleeps: Sleeps
) -> None:
    respx.get(CAL_URL).respond(429, headers={"Retry-After": str(MAX_RETRY_AFTER_SECONDS + 1)})
    with pytest.raises(RateLimitedError) as caught:
        await provider.calendars(ACCOUNT)
    assert caught.value.retry_after_seconds == MAX_RETRY_AFTER_SECONDS + 1
    assert sleeps.waited == []


@respx.mock
async def test_403_rate_limit_reason_is_a_throttle(provider: GoogleCalendarProvider) -> None:
    body = {"error": {"errors": [{"reason": "userRateLimitExceeded"}]}}
    respx.get(CAL_URL).respond(403, json=body)
    with pytest.raises(RateLimitedError):
        await provider.calendars(ACCOUNT)


@respx.mock
async def test_403_insufficient_permissions_needs_consent(
    provider: GoogleCalendarProvider,
) -> None:
    body = {"error": {"errors": [{"reason": "insufficientPermissions"}]}}
    respx.get(CAL_URL).respond(403, json=body)
    with pytest.raises(ConsentRequiredError):
        await provider.calendars(ACCOUNT)


@pytest.mark.parametrize("content", [b"not json", b'{"error": 5}', b'{"error":{"errors":[]}}'])
@respx.mock
async def test_other_403_is_a_plain_error(provider: GoogleCalendarProvider, content: bytes) -> None:
    respx.get(CAL_URL).respond(403, content=content)
    with pytest.raises(CalendarProviderError) as caught:
        await provider.calendars(ACCOUNT)
    assert type(caught.value) is CalendarProviderError


@respx.mock
async def test_401_means_sign_in_expired(provider: GoogleCalendarProvider) -> None:
    respx.get(CAL_URL).respond(401)
    with pytest.raises(SignInExpiredError):
        await provider.calendars(ACCOUNT)


@respx.mock
async def test_503_is_retried_once_then_a_plain_error(
    provider: GoogleCalendarProvider, sleeps: Sleeps
) -> None:
    route = respx.get(CAL_URL).respond(503)
    with pytest.raises(CalendarProviderError) as caught:
        await provider.calendars(ACCOUNT)
    assert type(caught.value) is CalendarProviderError
    assert route.call_count == 2
    assert len(sleeps.waited) == 1


@pytest.mark.parametrize("status", [400, 404, 500, 302])
@respx.mock
async def test_other_statuses_are_errors_and_redirects_are_not_followed(
    provider: GoogleCalendarProvider, status: int
) -> None:
    route = respx.get(CAL_URL).respond(status, headers={"Location": "https://evil.test/"})
    with pytest.raises(CalendarProviderError):
        await provider.calendars(ACCOUNT)
    assert route.call_count == 1


@pytest.mark.parametrize("content", [b"not json", b"[]", b'{"items": [1]}', b'{"items": 5}'])
@respx.mock
async def test_malformed_bodies_fail(provider: GoogleCalendarProvider, content: bytes) -> None:
    respx.get(CAL_URL).respond(200, content=content)
    with pytest.raises(CalendarProviderError):
        await provider.calendars(ACCOUNT)


@respx.mock
async def test_transport_failure_is_a_plain_error_without_the_token(
    provider: GoogleCalendarProvider,
) -> None:
    respx.get(CAL_URL).mock(side_effect=httpx.ConnectError(f"boom {TOKEN}"))
    with pytest.raises(CalendarProviderError) as caught:
        await provider.calendars(ACCOUNT)
    assert TOKEN not in str(caught.value)
    assert TOKEN not in repr(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__


@respx.mock
async def test_every_request_goes_to_the_fixed_origin_with_the_token_asked_per_call(
    provider: GoogleCalendarProvider, tokens: StaticTokens
) -> None:
    with respx.mock(assert_all_called=False) as router:
        cal = await _calendar_id(provider, router)
        router.get(EVENTS_URL).respond(json={"items": []})
        await provider.events(ACCOUNT, cal, START, END)
        hosts = {call.request.url.host for call in router.calls}  # pyright: ignore[reportUnknownVariableType, reportUnknownMemberType]
    assert hosts == {"www.googleapis.com"}
    assert tokens.asked == [ACCOUNT, ACCOUNT]
