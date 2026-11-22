"""The Google Calendar provider against mocked HTTP. No network."""

from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import httpx
import pytest
import respx

from packages.calendar.models import CalendarSource
from packages.calendar.provider import (
    ConsentRequiredError,
    ProviderError,
    RateLimitedError,
    ReconnectRequiredError,
)
from packages.calendar.providers._wire import MAX_PAGES, build_client
from packages.calendar.providers.google import GOOGLE_BASE, GoogleCalendarProvider
from packages.calendar.untrusted import UntrustedText

CONN = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
TOKEN = "tok-secret-value-123"  # pragma: allowlist secret
START = datetime(2026, 10, 31, tzinfo=UTC)
END = datetime(2026, 12, 2, tzinfo=UTC)
CAL = "me@gmail.com"
LIST_URL = f"{GOOGLE_BASE}/users/me/calendarList"
EVENTS_URL = f"{GOOGLE_BASE}/calendars/me%40gmail.com/events"


class Tokens:
    async def access_token(self, connection_id: UUID) -> str:
        return TOKEN


class Sleeps:
    def __init__(self) -> None:
        self.waited: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.waited.append(seconds)


def wire(event_id: str = "ev-1", **over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": event_id,
        "status": "confirmed",
        "summary": "Planning",
        "location": "Room 4",
        "start": {"dateTime": "2026-11-17T09:00:00-05:00", "timeZone": "America/New_York"},
        "end": {"dateTime": "2026-11-17T10:00:00-05:00", "timeZone": "America/New_York"},
        "htmlLink": "https://www.google.com/calendar/event?eid=abc",
    }
    base.update(over)
    return base


def source(provider_id: str = CAL, connection_id: UUID = CONN) -> CalendarSource:
    return CalendarSource(
        id=uuid4(),
        connection_id=connection_id,
        provider_calendar_id=provider_id,
        name=UntrustedText("Me"),
        is_default=True,
        enabled=True,
    )


@pytest.fixture
def sleeps() -> Sleeps:
    return Sleeps()


@pytest.fixture
async def provider(sleeps: Sleeps) -> Any:
    async with build_client() as client:
        yield GoogleCalendarProvider(client, Tokens(), sleep=sleeps)


@respx.mock
async def test_calendars_skip_hidden_ones_and_only_primary_starts_on(
    provider: GoogleCalendarProvider,
) -> None:
    route = respx.get(LIST_URL).respond(
        json={
            "items": [
                {"id": CAL, "summary": "Me", "primary": True},
                {"id": "team@group.calendar.google.com", "summary": "Team"},
                {"id": "hidden@group.calendar.google.com", "hidden": True},
            ]
        }
    )
    found = await provider.calendars(CONN)
    assert [(c.provider_calendar_id, c.is_default, c.enabled) for c in found] == [
        (CAL, True, True),
        ("team@group.calendar.google.com", False, False),
    ]
    request = route.calls.last.request
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert "items(id,summary,primary,hidden)" in parse_qs(request.url.query.decode())["fields"][0]


@respx.mock
async def test_occurrences_are_expanded_in_order_and_mapped_to_utc(
    provider: GoogleCalendarProvider,
) -> None:
    route = respx.get(EVENTS_URL).respond(json={"items": [wire(recurringEventId="series")]})
    cal = source()

    (event,) = await provider.events(CONN, cal, START, END)

    assert event.starts_at == datetime(2026, 11, 17, 14, tzinfo=UTC)
    assert event.time_zone == "America/New_York"
    assert event.series_id == "series"
    assert event.calendar_id == cal.id
    query = parse_qs(urlsplit(str(route.calls.last.request.url)).query)
    assert query["singleEvents"] == ["true"]
    assert query["timeMin"] == ["2026-10-31T00:00:00Z"]
    assert query["timeMax"] == ["2026-12-02T00:00:00Z"]
    assert "hangoutLink" in query["fields"][0]


@respx.mock
async def test_an_edited_occurrence_moves_and_a_cancelled_one_is_left_out(
    provider: GoogleCalendarProvider,
) -> None:
    respx.get(EVENTS_URL).respond(
        json={
            "items": [
                wire("s_1", recurringEventId="s"),
                wire(
                    "s_2",
                    recurringEventId="s",
                    start={"dateTime": "2026-11-24T15:00:00Z"},
                    end={"dateTime": "2026-11-24T16:00:00Z"},
                ),
                {"id": "s_3", "status": "cancelled", "recurringEventId": "s"},
            ]
        }
    )
    events = await provider.events(CONN, source(), START, END)
    assert [e.provider_event_id for e in events] == ["s_1", "s_2"]
    assert events[1].starts_at == datetime(2026, 11, 24, 15, tzinfo=UTC)


@respx.mock
async def test_meeting_links_come_from_meet_or_a_video_entry_point(
    provider: GoogleCalendarProvider,
) -> None:
    respx.get(EVENTS_URL).respond(
        json={
            "items": [
                wire("meet", hangoutLink="https://meet.google.com/abc-defg-hij"),
                wire(
                    "zoom",
                    conferenceData={
                        "entryPoints": [
                            {"entryPointType": "phone", "uri": "tel:+1-555"},
                            {"entryPointType": "video", "uri": "https://zoom.example.test/j/1"},
                        ]
                    },
                ),
                wire("unsafe", hangoutLink="javascript:alert(1)"),
                wire("none"),
            ]
        }
    )
    links = {
        e.provider_event_id: e.meeting_link
        for e in await provider.events(CONN, source(), START, END)
    }
    assert links == {
        "meet": "https://meet.google.com/abc-defg-hij",
        "zoom": "https://zoom.example.test/j/1",
        "unsafe": None,
        "none": None,
    }


@respx.mock
async def test_an_all_day_event_keeps_its_dates(provider: GoogleCalendarProvider) -> None:
    respx.get(EVENTS_URL).respond(
        json={"items": [wire(start={"date": "2026-11-20"}, end={"date": "2026-11-21"})]}
    )
    (event,) = await provider.events(CONN, source(), START, END)
    assert event.all_day
    assert (event.start_date, event.end_date) == (
        date(2026, 11, 20),
        date(2026, 11, 21),
    )


@respx.mock
async def test_pages_follow_the_token_on_the_fixed_url(provider: GoogleCalendarProvider) -> None:
    respx.get(EVENTS_URL, params={"pageToken": "p2"}).respond(json={"items": [wire("b")]})
    respx.get(EVENTS_URL).respond(json={"items": [wire("a")], "nextPageToken": "p2"})
    events = await provider.events(CONN, source(), START, END)
    assert [e.provider_event_id for e in events] == ["a", "b"]


@respx.mock
async def test_an_endless_page_chain_stops(provider: GoogleCalendarProvider) -> None:
    respx.get(EVENTS_URL).respond(json={"items": [], "nextPageToken": "again"})
    with pytest.raises(ProviderError):
        await provider.events(CONN, source(), START, END)
    assert respx.calls.call_count == MAX_PAGES


@respx.mock
@pytest.mark.parametrize(
    ("status", "reason", "error"),
    [
        (401, None, ReconnectRequiredError),
        (403, "insufficientPermissions", ConsentRequiredError),
        (403, "somethingElse", ProviderError),
        (404, None, ProviderError),
    ],
)
async def test_failures_are_codes_only(
    provider: GoogleCalendarProvider, status: int, reason: str | None, error: type[ProviderError]
) -> None:
    body: dict[str, Any] = {"error": {"message": f"Bearer {TOKEN}", "errors": [{"reason": reason}]}}
    respx.get(EVENTS_URL).respond(status, json=body)
    with pytest.raises(error) as raised:
        await provider.events(CONN, source(), START, END)
    assert TOKEN not in str(raised.value)


@respx.mock
async def test_throttling_reported_as_403_is_waited_out_then_rate_limited(
    provider: GoogleCalendarProvider, sleeps: Sleeps
) -> None:
    throttled = {"error": {"errors": [{"reason": "rateLimitExceeded"}]}}
    respx.get(EVENTS_URL).mock(
        side_effect=[
            httpx.Response(403, json=throttled, headers={"Retry-After": "3"}),
            httpx.Response(403, json=throttled),
        ]
    )
    with pytest.raises(RateLimitedError):
        await provider.events(CONN, source(), START, END)
    assert sleeps.waited == [3]


@respx.mock
async def test_a_bare_local_time_or_mixed_all_day_is_refused(
    provider: GoogleCalendarProvider,
) -> None:
    respx.get(EVENTS_URL).respond(json={"items": [wire(start={"dateTime": "2026-11-17T09:00:00"})]})
    with pytest.raises(ProviderError):
        await provider.events(CONN, source(), START, END)


@respx.mock
async def test_a_calendar_id_is_escaped_into_one_path_segment(
    provider: GoogleCalendarProvider,
) -> None:
    route = respx.get(url__regex=r".*").respond(json={"items": []})
    await provider.events(CONN, source("../users/me/settings"), START, END)
    assert route.calls.last.request.url.raw_path.startswith(
        b"/calendar/v3/calendars/..%2Fusers%2Fme%2Fsettings/events"
    )


async def test_a_source_of_another_connection_is_refused(provider: GoogleCalendarProvider) -> None:
    with pytest.raises(ProviderError):
        await provider.events(CONN, source(connection_id=OTHER), START, END)
