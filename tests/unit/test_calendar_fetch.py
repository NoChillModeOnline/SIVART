"""calendar.fetch_month end to end through the real gate and executor, all in memory (ADR 0007).

Covers the allow path (allowlisted external read), the deny path (not allowlisted), replay by key,
per-connection isolation, every provider failure, the owner's calendar choices, and that a failure
never hides an earlier good month.
"""

from datetime import UTC, datetime, timedelta

import pytest

from packages.calendar.fetch import CALENDAR_FETCH_MONTH
from packages.calendar.models import ConnectionStatus, FetchOutcome
from packages.calendar.provider import (
    ConsentRequiredError,
    ProviderError,
    RateLimitedError,
    ReconnectRequiredError,
)
from packages.calendar.providers.demo import HOSTILE_TITLE, DemoCalendarProvider
from packages.tools.registry import RiskTier
from tests.calendar_rig import NOW, Scripted, add_connection, fetch, gated, timed

NOV_3 = datetime(2026, 11, 3, 9, 0, tzinfo=UTC)


def test_the_tool_is_an_external_read() -> None:
    assert CALENDAR_FETCH_MONTH.risk_tier is RiskTier.EXTERNAL_READ


async def test_a_month_is_fetched_through_the_gate_and_stored() -> None:
    rig = gated()
    conn = await add_connection(rig.store)
    provider = Scripted({"primary": True})
    provider.by_calendar["primary"] = [timed("a", NOV_3), timed("b", NOV_3 + timedelta(days=1))]
    rig.providers[conn.id] = provider

    report = await fetch(rig, conn.id)

    assert (report.outcome, report.fetched, report.calendars) == ("ok", 2, 1)
    events = await rig.store.month_events([conn.id], "2026-11")
    assert [e.provider_event_id for e in events] == ["a", "b"]
    audited = [(e.tool, e.event_type) for e in rig.audit.events]
    assert (CALENDAR_FETCH_MONTH.name, "execution_succeeded") in audited
    _start, _end = provider.event_calls[0][1:]
    assert _start == datetime(2026, 10, 31, tzinfo=UTC)
    assert _end == datetime(2026, 12, 2, tzinfo=UTC)


async def test_a_fetch_that_is_not_allowlisted_is_refused_and_runs_nothing() -> None:
    rig = gated(allowlisted=False)
    conn = await add_connection(rig.store)
    provider = Scripted()
    rig.providers[conn.id] = provider

    report = await fetch(rig, conn.id)

    assert report.outcome == "refused"
    assert provider.calendar_calls == 0
    assert await rig.store.last_fetch(conn.id) is None


async def test_the_same_key_replays_the_recorded_answer_and_never_runs_twice() -> None:
    rig = gated()
    conn = await add_connection(rig.store)
    provider = Scripted()
    rig.providers[conn.id] = provider

    first = await fetch(rig, conn.id, key="k1")
    again = await fetch(rig, conn.id, key="k1")

    assert first.outcome == again.outcome == "ok"
    assert again.replayed
    assert provider.calendar_calls == 1


async def test_a_key_reused_for_another_month_is_refused() -> None:
    rig = gated()
    conn = await add_connection(rig.store)
    rig.providers[conn.id] = Scripted()

    await fetch(rig, conn.id, "2026-11", key="k1")
    report = await fetch(rig, conn.id, "2026-12", key="k1")

    assert (report.outcome, report.reason) == ("refused", "FetchKeyConflictError")


async def test_a_disconnected_or_unknown_connection_is_refused() -> None:
    rig = gated()
    conn = await add_connection(rig.store, status=ConnectionStatus.DISCONNECTED)
    rig.providers[conn.id] = Scripted()

    report = await fetch(rig, conn.id)

    assert (report.outcome, report.reason) == ("refused", "ConnectionNotFetchableError")


async def test_a_connection_with_no_provider_is_refused_never_served_sample_data() -> None:
    rig = gated()
    conn = await add_connection(rig.store, provider="outlook")

    report = await fetch(rig, conn.id)

    assert (report.outcome, report.reason) == ("refused", "ProviderUnavailableError")
    assert await rig.store.month_events([conn.id], "2026-11") == []


@pytest.mark.parametrize(
    ("error", "outcome", "status"),
    [
        (ReconnectRequiredError(), "reconnect_required", ConnectionStatus.RECONNECT_REQUIRED),
        (ConsentRequiredError(), "consent_required", ConnectionStatus.CONSENT_REQUIRED),
        (RateLimitedError(30), "rate_limited", ConnectionStatus.RATE_LIMITED),
        (ProviderError(), "unavailable", ConnectionStatus.UNAVAILABLE),
    ],
)
async def test_a_provider_failure_is_recorded_as_a_code_and_sets_the_status(
    error: ProviderError, outcome: str, status: ConnectionStatus
) -> None:
    rig = gated()
    conn = await add_connection(rig.store)
    provider = Scripted()
    provider.list_error = error
    rig.providers[conn.id] = provider

    report = await fetch(rig, conn.id)

    assert report.outcome == outcome
    assert report.retry_after_seconds == (30 if outcome == "rate_limited" else None)
    stored = await rig.store.get_connection(conn.id)
    assert stored is not None
    assert stored.status is status


async def test_one_connection_failing_leaves_every_other_connection_alone() -> None:
    rig = gated()
    good, bad = (
        await add_connection(rig.store, label="A"),
        await add_connection(rig.store, label="B"),
    )
    working = Scripted()
    working.by_calendar["primary"] = [timed("kept", NOV_3)]
    broken = Scripted()
    broken.list_error = ReconnectRequiredError()
    rig.providers[good.id], rig.providers[bad.id] = working, broken

    await fetch(rig, good.id)
    await fetch(rig, bad.id)

    assert [e.provider_event_id for e in await rig.store.month_events([good.id], "2026-11")] == [
        "kept"
    ]
    good_now = await rig.store.get_connection(good.id)
    assert good_now is not None
    assert good_now.status is ConnectionStatus.CONNECTED


async def test_a_failed_fetch_never_hides_the_last_good_month() -> None:
    rig = gated()
    conn = await add_connection(rig.store)
    provider = Scripted()
    provider.by_calendar["primary"] = [timed("a", NOV_3)]
    rig.providers[conn.id] = provider
    await fetch(rig, conn.id)

    provider.event_errors["primary"] = ProviderError()
    report = await fetch(rig, conn.id)

    assert report.outcome == "unavailable"
    assert [e.provider_event_id for e in await rig.store.month_events([conn.id], "2026-11")] == [
        "a"
    ]
    ok = await rig.store.last_fetch(conn.id, "2026-11", ok_only=True)
    assert ok is not None
    assert ok.outcome is FetchOutcome.OK


async def test_an_event_gone_at_the_provider_disappears_from_its_month() -> None:
    rig = gated()
    conn = await add_connection(rig.store)
    provider = Scripted()
    provider.by_calendar["primary"] = [timed("a", NOV_3), timed("cancelled", NOV_3)]
    rig.providers[conn.id] = provider
    await fetch(rig, conn.id)

    provider.by_calendar["primary"] = [timed("a", NOV_3)]
    await fetch(rig, conn.id)

    assert [e.provider_event_id for e in await rig.store.month_events([conn.id], "2026-11")] == [
        "a"
    ]


async def test_only_enabled_calendars_are_read_and_the_owner_choice_sticks() -> None:
    rig = gated()
    conn = await add_connection(rig.store)
    provider = Scripted({"primary": True, "team": False})
    provider.by_calendar["team"] = [timed("t", NOV_3)]
    rig.providers[conn.id] = provider
    await fetch(rig, conn.id)
    assert [c[0] for c in provider.event_calls] == ["primary"]

    team = next(
        s for s in await rig.store.list_sources(conn.id) if s.provider_calendar_id == "team"
    )
    await rig.store.set_source_enabled(team.id, enabled=True, at=NOW)
    await fetch(rig, conn.id)

    assert "team" in [c[0] for c in provider.event_calls]
    assert [e.provider_event_id for e in await rig.store.month_events([conn.id], "2026-11")] == [
        "t"
    ]


async def test_two_connections_with_the_same_provider_event_ids_stay_apart() -> None:
    rig = gated()
    first, second = await add_connection(rig.store), await add_connection(rig.store)
    demo = DemoCalendarProvider(lambda: NOW)
    rig.providers[first.id] = rig.providers[second.id] = demo

    await fetch(rig, first.id)
    await fetch(rig, second.id)

    mine = await rig.store.month_events([first.id], "2026-11")
    theirs = await rig.store.month_events([second.id], "2026-11")
    assert {e.provider_event_id for e in mine} == {e.provider_event_id for e in theirs}
    assert {e.connection_id for e in mine} == {first.id}
    assert any(e.title.reveal() == HOSTILE_TITLE for e in mine)  # stored, never acted on


async def test_nothing_from_the_provider_reaches_the_audit_trail() -> None:
    rig = gated()
    conn = await add_connection(rig.store)
    rig.providers[conn.id] = DemoCalendarProvider(lambda: NOW)

    await fetch(rig, conn.id)

    trail = repr(rig.audit.events)
    assert HOSTILE_TITLE not in trail
    assert "Team standup" not in trail
