"""Exchange Online shared calendars: opt-in settings, scope and Graph targeting. No network."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
import respx

from packages.core.settings import MAX_SHARED_MAILBOXES, Settings, outlook_mailbox
from packages.integrations.outlook.auth import SCOPES, SHARED_SCOPE, scopes_for
from packages.integrations.outlook.graph import (
    GRAPH_BASE,
    GraphCalendarProvider,
    build_graph_client,
)
from packages.integrations.outlook.provider import CalendarProviderError
from packages.integrations.outlook.untrusted import UntrustedText

ACCOUNT = UUID("11111111-1111-4111-8111-111111111111")
NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
START = datetime(2026, 11, 16, 0, 0, tzinfo=UTC)
END = START + timedelta(days=7)
BOX = "team@example.test"
OWN = f"{GRAPH_BASE}/me/calendars"
SHARED = f"{GRAPH_BASE}/users/{BOX}/calendars"
TOKEN = "tok-shared-123"  # pragma: allowlist secret


class _Tokens:
    async def access_token(self, account_id: UUID) -> str:
        return TOKEN


async def _no_sleep(seconds: float) -> None:
    return None


@pytest.fixture
async def shared() -> AsyncIterator[GraphCalendarProvider]:
    async with build_graph_client() as client:
        yield GraphCalendarProvider(
            client, _Tokens(), clock=lambda: NOW, sleep=_no_sleep, shared_mailboxes=(BOX,)
        )


def _calendars(respx_mock: respx.MockRouter, url: str, items: list[dict[str, Any]]) -> respx.Route:
    return respx_mock.get(url).respond(json={"value": items})


def _own(respx_mock: respx.MockRouter) -> respx.Route:
    own = {"id": "OWN1", "name": "Calendar", "isDefaultCalendar": True}
    return _calendars(respx_mock, OWN, [own])


def _event(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "ev-1",
        "subject": "Standup",
        "start": {"dateTime": "2026-11-17T14:00:00.0000000", "timeZone": "UTC"},
        "end": {"dateTime": "2026-11-17T15:00:00.0000000", "timeZone": "UTC"},
        "isAllDay": False,
        "isCancelled": False,
    }
    base.update(over)
    return base


# --- default: nothing changes -----------------------------------------------------------------


async def test_without_shared_mailboxes_only_me_is_ever_requested(
    respx_mock: respx.MockRouter,
) -> None:
    own = _own(respx_mock)  # any other URL would raise: respx rejects unmocked requests
    async with build_graph_client() as client:
        provider = GraphCalendarProvider(client, _Tokens(), clock=lambda: NOW)
        found = await provider.calendars(ACCOUNT)

    assert [c.provider_calendar_id for c in found] == ["OWN1"]
    assert own.call_count == 1


def test_the_default_scope_is_unchanged_and_shared_is_added_only_when_configured() -> None:
    assert SCOPES == ("Calendars.ReadBasic",)
    assert scopes_for(Settings(_env_file=None)) == SCOPES  # type: ignore[call-arg]
    on = Settings(_env_file=None, outlook_shared_mailboxes=BOX)  # type: ignore[call-arg]
    assert scopes_for(on) == (*SCOPES, SHARED_SCOPE)
    assert SHARED_SCOPE == "Calendars.Read.Shared"


# --- settings -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", ()),
        (BOX, (BOX,)),
        (" Team@Example.Test , team@example.test ,ops@example.test", (BOX, "ops@example.test")),
        (f"{BOX},not-an-address", ()),  # one bad entry turns the feature off, never skips it
        (f"{BOX},../me", ()),
        (",".join(f"u{i}@example.test" for i in range(MAX_SHARED_MAILBOXES + 1)), ()),
    ],
)
def test_the_mailbox_setting_is_checked_whole(raw: str, expected: tuple[str, ...]) -> None:
    settings = Settings(_env_file=None, outlook_shared_mailboxes=raw)  # type: ignore[call-arg]

    assert settings.outlook_shared_mailbox_list == expected


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "plain",
        "a@b",
        "a/b@x.test",
        "a@x.test/../me",
        "a@x.test?x=1",
        "a@x.test#f",
        "a b@x.test",
        "a%40b@x.test",
        "a@x.test\n",
        "a@@x.test",
        "ünï@x.test",
        "a@x..test",
        "a@x.test:443",
        "x" * 300 + "@x.test",
    ],
)
def test_only_a_plain_smtp_address_is_a_mailbox(bad: str) -> None:
    assert outlook_mailbox(bad) is None


# --- the provider ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad", ["a/b@x.test", "a@x.test/../me", "nope", "a@x.test?x=1"])
async def test_a_bad_mailbox_fails_construction_not_a_request(bad: str) -> None:
    async with build_graph_client() as client:
        with pytest.raises(ValueError, match="invalid shared mailbox"):
            GraphCalendarProvider(client, _Tokens(), clock=lambda: NOW, shared_mailboxes=(bad,))


async def test_shared_calendars_are_listed_beside_my_own_and_not_enabled(
    respx_mock: respx.MockRouter, shared: GraphCalendarProvider
) -> None:
    _own(respx_mock)
    route = _calendars(
        respx_mock, SHARED, [{"id": "S1", "name": "Team", "isDefaultCalendar": True}]
    )

    found = await shared.calendars(ACCOUNT)

    mine, theirs = found
    assert (mine.provider_calendar_id, mine.enabled) == ("OWN1", True)
    assert theirs.provider_calendar_id.startswith("shared:")
    assert not theirs.enabled  # the owner opts in
    assert theirs.name.reveal() == f"Team ({BOX})"  # says whose it is
    assert isinstance(theirs.name, UntrustedText)
    assert route.calls.last.request.headers["authorization"] == f"Bearer {TOKEN}"
    assert route.calls.last.request.url.host == "graph.microsoft.com"


async def test_the_same_graph_calendar_id_in_my_mailbox_and_a_shared_one_stays_two_calendars(
    respx_mock: respx.MockRouter, shared: GraphCalendarProvider
) -> None:
    _calendars(respx_mock, OWN, [{"id": "SAME", "name": "Mine", "isDefaultCalendar": True}])
    _calendars(respx_mock, SHARED, [{"id": "SAME", "name": "Theirs"}])

    mine, theirs = await shared.calendars(ACCOUNT)

    assert mine.id != theirs.id
    assert mine.provider_calendar_id == "SAME"
    assert theirs.provider_calendar_id != mine.provider_calendar_id


async def test_events_of_a_shared_calendar_are_read_from_that_mailbox_only(
    respx_mock: respx.MockRouter, shared: GraphCalendarProvider
) -> None:
    _own(respx_mock)
    _calendars(respx_mock, SHARED, [{"id": "S1/=x", "name": "Team"}])
    view = respx_mock.get(f"{SHARED}/S1%2F%3Dx/calendarView").respond(
        json={"value": [_event(location={"displayName": "Room 9"})]}
    )
    _, theirs = await shared.calendars(ACCOUNT)

    (event,) = await shared.events(ACCOUNT, theirs.id, START, END)

    assert view.call_count == 1  # the calendar id is escaped to one path segment
    assert (event.account_id, event.calendar_id) == (ACCOUNT, theirs.id)
    assert isinstance(event.subject, UntrustedText)  # shared text is as untrusted as any other
    assert event.location is not None
    assert isinstance(event.location, UntrustedText)
    requested = view.calls.last.request
    # The disclosure boundary is unchanged: the same field list, no body or bodyPreview.
    fields = requested.url.params["$select"].split(",")
    assert "body" not in fields
    assert "bodyPreview" not in fields
    assert {"subject", "location", "organizer", "attendees"} <= set(fields)


async def test_a_denied_shared_mailbox_fails_the_whole_listing_and_remembers_nothing(
    respx_mock: respx.MockRouter, shared: GraphCalendarProvider
) -> None:
    _own(respx_mock)
    respx_mock.get(SHARED).respond(403, json={"error": {"message": f"no access to {BOX}"}})

    with pytest.raises(CalendarProviderError) as caught:
        await shared.calendars(ACCOUNT)

    assert BOX not in str(caught.value)  # never upstream text
    with pytest.raises(CalendarProviderError):  # the half-read listing was not kept as truth
        await shared.events(ACCOUNT, UUID(int=1), START, END)


async def test_a_shared_next_link_off_graph_is_refused(
    respx_mock: respx.MockRouter, shared: GraphCalendarProvider
) -> None:
    _own(respx_mock)
    respx_mock.get(SHARED).respond(
        json={"value": [], "@odata.nextLink": "https://evil.example.test/users/x/calendars"}
    )

    with pytest.raises(CalendarProviderError):
        await shared.calendars(ACCOUNT)


async def test_a_calendar_of_another_account_is_not_served_from_the_shared_map(
    respx_mock: respx.MockRouter, shared: GraphCalendarProvider
) -> None:
    _own(respx_mock)
    _calendars(respx_mock, SHARED, [{"id": "S1", "name": "Team"}])
    _, theirs = await shared.calendars(ACCOUNT)
    other = UUID("22222222-2222-4222-8222-222222222222")
    _own(respx_mock)

    with pytest.raises(CalendarProviderError):
        await shared.events(other, theirs.id, START, END)
