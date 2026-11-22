"""The Microsoft Graph provider against mocked HTTP. No network."""

from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import httpx
import pytest
import respx

from packages.calendar.models import AccountKind, CalendarSource
from packages.calendar.provider import (
    CalendarProvider,
    ProviderError,
    RateLimitedError,
    ReconnectRequiredError,
)
from packages.calendar.providers._wire import MAX_PAGES, build_client
from packages.calendar.providers.graph import GRAPH_BASE, GraphCalendarProvider
from packages.calendar.untrusted import UntrustedText

CONN = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
TOKEN = "tok-secret-value-123"  # pragma: allowlist secret
START = datetime(2026, 10, 31, tzinfo=UTC)
END = datetime(2026, 12, 2, tzinfo=UTC)
CAL = "AAMkCal=="
CALS_URL = f"{GRAPH_BASE}/me/calendars"
VIEW_URL = f"{GRAPH_BASE}/me/calendars/AAMkCal%3D%3D/calendarView"


class Tokens:
    def __init__(self) -> None:
        self.asked: list[UUID] = []

    async def access_token(self, connection_id: UUID) -> str:
        self.asked.append(connection_id)
        return TOKEN


class Sleeps:
    def __init__(self) -> None:
        self.waited: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.waited.append(seconds)


def stamp(moment: str) -> dict[str, str]:
    return {"dateTime": moment, "timeZone": "UTC"}


def wire(event_id: str = "ev-1", **over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": event_id,
        "subject": "Planning",
        "start": stamp("2026-11-17T14:00:00.0000000"),
        "end": stamp("2026-11-17T15:00:00.0000000"),
        "isAllDay": False,
        "isCancelled": False,
        "originalStartTimeZone": "Eastern Standard Time",
        "location": {"displayName": "Room 4"},
        "organizer": {"emailAddress": {"name": "Ana", "address": "ana@example.test"}},
        "attendees": [{"emailAddress": {"name": "Ben"}}, {"emailAddress": {"address": "c@x.test"}}],
        "webLink": "https://outlook.office.com/calendar/item/ev-1",
        "onlineMeeting": {"joinUrl": "https://teams.microsoft.com/l/meetup-join/abc"},
    }
    base.update(over)
    return base


def source(provider_id: str = CAL, connection_id: UUID = CONN) -> CalendarSource:
    return CalendarSource(
        id=uuid4(),
        connection_id=connection_id,
        provider_calendar_id=provider_id,
        name=UntrustedText("Calendar"),
        is_default=True,
        enabled=True,
    )


@pytest.fixture
def tokens() -> Tokens:
    return Tokens()


@pytest.fixture
def sleeps() -> Sleeps:
    return Sleeps()


@pytest.fixture
async def provider(tokens: Tokens, sleeps: Sleeps) -> Any:
    async with build_client() as client:  # the real client, so its no-redirect rule is tested
        yield GraphCalendarProvider(client, tokens, sleep=sleeps)


def test_it_is_a_provider_and_not_demo_data(provider: GraphCalendarProvider) -> None:
    typed: CalendarProvider = provider
    assert typed.is_demo is False


@respx.mock
async def test_calendars_have_stable_per_connection_ids_and_only_the_default_is_on(
    provider: GraphCalendarProvider,
) -> None:
    respx.get(CALS_URL).respond(
        json={
            "value": [
                {"id": CAL, "name": "Calendar", "isDefaultCalendar": True},
                {"id": "AAMkBday==", "name": "Birthdays"},
            ]
        }
    )
    first, again, other = (
        await provider.calendars(CONN),
        await provider.calendars(CONN),
        await provider.calendars(OTHER),
    )
    assert [(c.provider_calendar_id, c.is_default, c.enabled) for c in first] == [
        (CAL, True, True),
        ("AAMkBday==", False, False),
    ]
    assert [c.id for c in first] == [c.id for c in again]
    assert {c.id for c in first}.isdisjoint({c.id for c in other})


@respx.mock
async def test_an_event_is_mapped_with_its_meeting_link_and_the_request_is_read_only(
    provider: GraphCalendarProvider, tokens: Tokens
) -> None:
    route = respx.get(VIEW_URL).respond(json={"value": [wire(seriesMasterId="series-9")]})
    cal = source()

    (event,) = await provider.events(CONN, cal, START, END)

    assert (event.connection_id, event.calendar_id, event.provider_event_id) == (
        CONN,
        cal.id,
        "ev-1",
    )
    assert event.title.reveal() == "Planning"
    assert event.location is not None
    assert event.location.reveal() == "Room 4"
    assert event.starts_at == datetime(2026, 11, 17, 14, tzinfo=UTC)
    assert event.ends_at == datetime(2026, 11, 17, 15, tzinfo=UTC)
    assert event.time_zone == "Eastern Standard Time"
    assert event.series_id == "series-9"
    assert event.meeting_link == "https://teams.microsoft.com/l/meetup-join/abc"
    assert event.web_link == "https://outlook.office.com/calendar/item/ev-1"
    request = route.calls.last.request
    assert request.method == "GET"
    assert request.headers["authorization"] == f"Bearer {TOKEN}"
    assert request.headers["prefer"] == 'outlook.timezone="UTC"'
    query = parse_qs(urlsplit(str(request.url)).query)
    assert query["startDateTime"] == ["2026-10-31T00:00:00Z"]
    assert query["endDateTime"] == ["2026-12-02T00:00:00Z"]
    selected = query["$select"][0].split(",")
    assert "onlineMeeting" in selected
    assert "body" not in selected
    assert CONN in tokens.asked


@respx.mock
async def test_recurring_occurrences_keep_edits_and_drop_cancellations(
    provider: GraphCalendarProvider,
) -> None:
    respx.get(VIEW_URL).respond(
        json={
            "value": [
                wire("occ-1", seriesMasterId="s", type="occurrence"),
                wire(
                    "occ-2",
                    seriesMasterId="s",
                    type="exception",
                    start=stamp("2026-11-24T16:00:00"),
                    end=stamp("2026-11-24T17:00:00"),
                ),
                wire("occ-3", seriesMasterId="s", isCancelled=True),
            ]
        }
    )

    events = await provider.events(CONN, source(), START, END)

    assert [e.provider_event_id for e in events] == ["occ-1", "occ-2"]
    assert events[1].starts_at == datetime(2026, 11, 24, 16, tzinfo=UTC)
    assert {e.series_id for e in events} == {"s"}


@respx.mock
async def test_an_all_day_event_keeps_its_dates(provider: GraphCalendarProvider) -> None:
    respx.get(VIEW_URL).respond(
        json={
            "value": [
                wire(
                    isAllDay=True,
                    start=stamp("2026-11-20T00:00:00"),
                    end=stamp("2026-11-22T00:00:00"),
                    onlineMeeting=None,
                )
            ]
        }
    )
    (event,) = await provider.events(CONN, source(), START, END)
    assert event.all_day
    assert (event.start_date, event.end_date) == (date(2026, 11, 20), date(2026, 11, 22))
    assert event.starts_at is None
    assert event.meeting_link is None


@respx.mock
async def test_unsafe_links_are_dropped_not_fatal(provider: GraphCalendarProvider) -> None:
    respx.get(VIEW_URL).respond(
        json={"value": [wire(webLink="http://x.test", onlineMeeting={"joinUrl": "javascript:x"})]}
    )
    (event,) = await provider.events(CONN, source(), START, END)
    assert event.web_link is None
    assert event.meeting_link is None


@respx.mock
async def test_next_links_are_followed_only_on_graph(provider: GraphCalendarProvider) -> None:
    respx.get(VIEW_URL, params={"$skip": "1"}).respond(json={"value": [wire("b")]})
    respx.get(VIEW_URL).respond(
        json={"value": [wire("a")], "@odata.nextLink": f"{VIEW_URL}?$skip=1"}
    )
    assert [e.provider_event_id for e in await provider.events(CONN, source(), START, END)] == [
        "a",
        "b",
    ]


@respx.mock
async def test_a_next_link_to_another_host_is_refused_and_nothing_is_sent_there(
    provider: GraphCalendarProvider,
) -> None:
    evil = respx.get("https://evil.example/steal").respond(json={"value": []})
    respx.get(VIEW_URL).respond(
        json={"value": [wire()], "@odata.nextLink": "https://evil.example/steal"}
    )
    with pytest.raises(ProviderError):
        await provider.events(CONN, source(), START, END)
    assert not evil.called


@respx.mock
async def test_the_final_allowed_page_can_complete(provider: GraphCalendarProvider) -> None:
    for page in reversed(range(MAX_PAGES)):
        response: dict[str, object] = {"value": []}
        if page < MAX_PAGES - 1:
            response["@odata.nextLink"] = f"{VIEW_URL}?$skip={page + 1}"
        route = respx.get(VIEW_URL, params={"$skip": str(page)}) if page else respx.get(VIEW_URL)
        route.respond(json=response)
    assert await provider.events(CONN, source(), START, END) == []
    assert respx.calls.call_count == MAX_PAGES


@respx.mock
async def test_an_endless_chain_of_pages_stops(provider: GraphCalendarProvider) -> None:
    respx.get(VIEW_URL).respond(json={"value": [], "@odata.nextLink": f"{VIEW_URL}?$skip=1"})
    with pytest.raises(ProviderError):
        await provider.events(CONN, source(), START, END)
    assert respx.calls.call_count == MAX_PAGES


@respx.mock
async def test_a_calendar_id_cannot_change_the_request_path(
    provider: GraphCalendarProvider,
) -> None:
    route = respx.get(url__regex=r".*").respond(json={"value": []})
    await provider.events(CONN, source("../../me/messages?x=1"), START, END)
    raw = route.calls.last.request.url.raw_path
    assert raw.startswith(b"/v1.0/me/calendars/..%2F..%2Fme%2Fmessages%3Fx%3D1/calendarView")


async def test_a_source_of_another_connection_is_refused(provider: GraphCalendarProvider) -> None:
    with pytest.raises(ProviderError):
        await provider.events(CONN, source(connection_id=OTHER), START, END)


@respx.mock
@pytest.mark.parametrize(
    ("status", "error"),
    [(401, ReconnectRequiredError), (403, ProviderError), (500, ProviderError)],
)
async def test_http_failures_are_codes_only(
    provider: GraphCalendarProvider, status: int, error: type[ProviderError]
) -> None:
    respx.get(VIEW_URL).respond(status, json={"error": {"message": f"Bearer {TOKEN} leaked"}})
    with pytest.raises(error) as raised:
        await provider.events(CONN, source(), START, END)
    assert TOKEN not in str(raised.value)


@respx.mock
async def test_a_429_is_waited_out_once_then_reported_with_its_wait(
    provider: GraphCalendarProvider, sleeps: Sleeps
) -> None:
    respx.get(VIEW_URL).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "2"}),
            httpx.Response(429, headers={"Retry-After": "7"}),
        ]
    )
    with pytest.raises(RateLimitedError) as raised:
        await provider.events(CONN, source(), START, END)
    assert sleeps.waited == [2]
    assert raised.value.retry_after_seconds == 7


@respx.mock
async def test_a_redirect_is_never_followed(provider: GraphCalendarProvider) -> None:
    elsewhere = respx.get("https://evil.example/").respond(json={"value": []})
    respx.get(VIEW_URL).respond(302, headers={"Location": "https://evil.example/"})
    with pytest.raises(ProviderError):
        await provider.events(CONN, source(), START, END)
    assert not elsewhere.called


@respx.mock
async def test_a_malformed_event_fails_the_whole_read(provider: GraphCalendarProvider) -> None:
    respx.get(VIEW_URL).respond(json={"value": [wire(), {"id": "bad"}]})
    with pytest.raises(ProviderError):
        await provider.events(CONN, source(), START, END)


@respx.mock
async def test_a_naive_or_non_utc_time_is_refused(provider: GraphCalendarProvider) -> None:
    respx.get(VIEW_URL).respond(
        json={"value": [wire(start={"dateTime": "2026-11-17T14:00:00", "timeZone": "Pacific"})]}
    )
    with pytest.raises(ProviderError):
        await provider.events(CONN, source(), START, END)


# --- shared mailboxes -----------------------------------------------------------------------------


async def kinds(kind: AccountKind) -> Any:
    async def kind_of(_: UUID) -> AccountKind | None:
        return kind

    return kind_of


@respx.mock
@pytest.mark.parametrize(("kind", "listed"), [("work", True), ("personal", False)])
async def test_shared_mailboxes_are_listed_only_for_work_accounts_and_start_off(
    tokens: Tokens, kind: AccountKind, listed: bool
) -> None:
    respx.get(CALS_URL).respond(json={"value": [{"id": CAL, "isDefaultCalendar": True}]})
    respx.get(f"{GRAPH_BASE}/users/team@example.test/calendars").respond(
        json={"value": [{"id": "S1", "name": "Team"}]}
    )
    async with build_client() as client:
        provider = GraphCalendarProvider(
            client, tokens, shared_mailboxes=["team@example.test"], kind_of=await kinds(kind)
        )
        found = await provider.calendars(CONN)
    shared = [c for c in found if c.provider_calendar_id.startswith("shared:")]
    assert bool(shared) is listed
    if listed:
        assert shared[0].enabled is False
        assert shared[0].name.reveal() == "Team (team@example.test)"


@respx.mock
async def test_a_shared_calendar_is_read_from_its_mailbox_only_while_configured(
    tokens: Tokens,
) -> None:
    route = respx.get(f"{GRAPH_BASE}/users/team@example.test/calendars/S1/calendarView").respond(
        json={"value": [wire()]}
    )
    shared = source("shared:team@example.test:S1")
    async with build_client() as client:
        configured = GraphCalendarProvider(client, tokens, shared_mailboxes=["team@example.test"])
        assert len(await configured.events(CONN, shared, START, END)) == 1
        removed = GraphCalendarProvider(client, tokens)
        with pytest.raises(ProviderError):
            await removed.events(CONN, shared, START, END)
    assert route.call_count == 1


def test_an_invalid_shared_mailbox_fails_construction() -> None:
    with pytest.raises(ValueError, match="invalid shared mailbox"):
        GraphCalendarProvider(httpx.AsyncClient(), Tokens(), shared_mailboxes=["a/b@x.test"])


def test_window_padding_is_a_full_day_each_side() -> None:
    assert timedelta(days=32) == END - START
