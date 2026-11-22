"""Behaviour every CalendarStore shares. The sql param needs Postgres (marked integration) and runs
as the least-privilege application role, exactly as in production."""

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4, uuid5

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from packages.calendar.memory import InMemoryCalendarStore
from packages.calendar.models import (
    CalendarEvent,
    CalendarSource,
    Connection,
    ConnectionStatus,
    FetchOutcome,
    MonthFetch,
    Provider,
)
from packages.calendar.sql import SqlCalendarStore
from packages.calendar.store import (
    CalendarStore,
    ConnectionUnavailableError,
    DuplicateConnectionError,
    DuplicateFetchKeyError,
)
from packages.calendar.untrusted import UntrustedText
from packages.policy.db import APP_ROLE

NOW = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)
NS = UUID("6a1d2c3b-0000-4000-8000-0000000000aa")


@pytest.fixture(params=["memory", pytest.param("sql", marks=pytest.mark.integration)])
async def store(request: pytest.FixtureRequest) -> AsyncIterator[CalendarStore]:
    if request.param == "memory":
        yield InMemoryCalendarStore()
        return
    url: str = request.getfixturevalue("migrated_database_url")
    owner = create_async_engine(url)
    async with owner.begin() as db:
        await db.execute(
            text(
                "TRUNCATE calendar_month_events, calendar_month_fetches, calendar_sources, "
                "calendar_connections"
            )
        )
    await owner.dispose()
    engine = create_async_engine(url, connect_args={"server_settings": {"role": APP_ROLE}})
    yield SqlCalendarStore(engine)
    await engine.dispose()


async def connect(
    store: CalendarStore,
    provider: Provider = "outlook",
    subject: str | None = None,
    email: str | None = None,
    at: datetime = NOW,
) -> Connection:
    made = Connection(
        id=uuid4(),
        provider=provider,
        label="Work",
        kind="work",
        email=email,
        status=ConnectionStatus.CONNECTED,
        created_at=at,
        updated_at=at,
    )
    await store.add_connection(made, subject=subject or uuid4().hex)
    return made


def calendar(connection_id: UUID, name: str = "primary", enabled: bool = True) -> CalendarSource:
    return CalendarSource(
        id=uuid5(NS, f"{connection_id}:{name}"),
        connection_id=connection_id,
        provider_calendar_id=name,
        name=UntrustedText(name.title()),
        is_default=name == "primary",
        enabled=enabled,
    )


def event(conn: UUID, cal: UUID, event_id: str, starts: datetime, **extra: object) -> CalendarEvent:
    return CalendarEvent.model_validate(
        {
            "connection_id": conn,
            "calendar_id": cal,
            "provider_event_id": event_id,
            "title": UntrustedText(f"Event {event_id}"),
            "starts_at": starts,
            "ends_at": starts + timedelta(hours=1),
            **extra,
        }
    )


def fetch(
    conn: UUID, month: str, outcome: FetchOutcome = FetchOutcome.OK, at: datetime = NOW
) -> MonthFetch:
    return MonthFetch(
        connection_id=conn,
        month=month,
        outcome=outcome,
        fetched=1,
        retry_after_seconds=30 if outcome is FetchOutcome.RATE_LIMITED else None,
        started_at=at,
        finished_at=at,
    )


# --- connections ----------------------------------------------------------------------------------


async def test_a_connection_round_trips_and_is_found_by_its_provider_account(
    store: CalendarStore,
) -> None:
    made = await connect(store, subject="home.tenant", email="ana@contoso.com")
    assert await store.get_connection(made.id) == made
    assert await store.connection_for_subject("outlook", "home.tenant") == made
    assert await store.connection_for_subject("google", "home.tenant") is None
    assert await store.subject_of(made.id) == "home.tenant"


async def test_the_same_provider_account_cannot_be_stored_twice(store: CalendarStore) -> None:
    await connect(store, subject="same")
    with pytest.raises(DuplicateConnectionError):
        await connect(store, subject="same")
    await connect(store, provider="google", subject="same")  # another provider is fine


async def test_connections_list_oldest_first(store: CalendarStore) -> None:
    late = await connect(store, at=NOW + timedelta(hours=1))
    early = await connect(store, at=NOW)
    assert [c.id for c in await store.list_connections()] == [early.id, late.id]


async def test_an_update_changes_only_what_is_given(store: CalendarStore) -> None:
    made = await connect(store, email="a@x.test")
    later = NOW + timedelta(minutes=5)
    await store.update_connection(made.id, at=later, status=ConnectionStatus.RECONNECT_REQUIRED)
    after = await store.get_connection(made.id)
    assert after is not None
    assert (after.status, after.email, after.label) == (
        ConnectionStatus.RECONNECT_REQUIRED,
        "a@x.test",
        "Work",
    )
    await store.update_connection(made.id, at=later, email="b@x.test")
    again = await store.get_connection(made.id)
    assert again is not None
    assert again.email == "b@x.test"


async def test_disconnecting_hides_events_and_keeps_the_rows(store: CalendarStore) -> None:
    made = await connect(store)
    (cal,) = await store.upsert_sources(made.id, [calendar(made.id)], at=NOW)
    await store.apply_month(made.id, cal.id, "2026-11", [event(made.id, cal.id, "a", NOW)])

    await store.disconnect(made.id, at=NOW)

    gone = await store.get_connection(made.id)
    assert gone is not None
    assert gone.status is ConnectionStatus.DISCONNECTED
    assert await store.month_events([made.id], "2026-11") == []
    with pytest.raises(ConnectionUnavailableError):
        await store.apply_month(made.id, cal.id, "2026-11", [])


# --- calendars ------------------------------------------------------------------------------------


async def test_upserting_calendars_keeps_the_owner_choice_and_refreshes_names(
    store: CalendarStore,
) -> None:
    made = await connect(store)
    await store.upsert_sources(
        made.id, [calendar(made.id), calendar(made.id, "team", False)], at=NOW
    )
    team = next(s for s in await store.list_sources(made.id) if s.provider_calendar_id == "team")
    await store.set_source_enabled(team.id, enabled=True, at=NOW)

    renamed = calendar(made.id, "team", False).model_copy(update={"name": UntrustedText("Squad")})
    (kept,) = await store.upsert_sources(made.id, [renamed], at=NOW)

    assert kept.id == team.id
    assert kept.enabled is True
    assert kept.name.reveal() == "Squad"


async def test_a_calendar_missing_from_a_listing_is_no_longer_listed_until_it_returns(
    store: CalendarStore,
) -> None:
    made = await connect(store)
    await store.upsert_sources(
        made.id, [calendar(made.id), calendar(made.id, "team", False)], at=NOW
    )
    team = next(s for s in await store.list_sources(made.id) if s.provider_calendar_id == "team")
    await store.set_source_enabled(team.id, enabled=True, at=NOW)

    await store.upsert_sources(made.id, [calendar(made.id)], at=NOW)  # team removed upstream

    assert [s.provider_calendar_id for s in await store.list_sources(made.id)] == ["primary"]
    back = await store.upsert_sources(
        made.id, [calendar(made.id), calendar(made.id, "team", False)], at=NOW
    )
    assert {s.provider_calendar_id: s.enabled for s in back} == {"primary": True, "team": True}
    assert len(await store.list_sources(made.id)) == 2


async def test_calendars_of_a_disconnected_connection_cannot_be_upserted(
    store: CalendarStore,
) -> None:
    made = await connect(store)
    await store.disconnect(made.id, at=NOW)
    with pytest.raises(ConnectionUnavailableError):
        await store.upsert_sources(made.id, [calendar(made.id)], at=NOW)


# --- months ---------------------------------------------------------------------------------------


async def test_a_month_is_replaced_and_vanished_events_are_hidden(store: CalendarStore) -> None:
    made = await connect(store)
    (cal,) = await store.upsert_sources(made.id, [calendar(made.id)], at=NOW)
    first = [event(made.id, cal.id, "a", NOW), event(made.id, cal.id, "b", NOW + timedelta(days=1))]
    await store.apply_month(made.id, cal.id, "2026-11", first)

    moved = event(
        made.id, cal.id, "a", NOW + timedelta(days=2), meeting_link="https://meet.x.test/a"
    )
    await store.apply_month(made.id, cal.id, "2026-11", [moved])

    (only,) = await store.month_events([made.id], "2026-11")
    assert only.provider_event_id == "a"
    assert only.starts_at == NOW + timedelta(days=2)
    assert only.meeting_link == "https://meet.x.test/a"


async def test_an_empty_month_hides_everything_in_that_calendar_month_only(
    store: CalendarStore,
) -> None:
    made = await connect(store)
    (cal,) = await store.upsert_sources(made.id, [calendar(made.id)], at=NOW)
    dec = datetime(2026, 12, 3, tzinfo=UTC)
    await store.apply_month(made.id, cal.id, "2026-11", [event(made.id, cal.id, "n", NOW)])
    await store.apply_month(made.id, cal.id, "2026-12", [event(made.id, cal.id, "d", dec)])

    await store.apply_month(made.id, cal.id, "2026-11", [])

    assert await store.month_events([made.id], "2026-11") == []
    assert [e.provider_event_id for e in await store.month_events([made.id], "2026-12")] == ["d"]


async def test_connections_never_see_each_others_events(store: CalendarStore) -> None:
    mine, theirs = await connect(store), await connect(store)
    (my_cal,) = await store.upsert_sources(mine.id, [calendar(mine.id)], at=NOW)
    (their_cal,) = await store.upsert_sources(theirs.id, [calendar(theirs.id)], at=NOW)
    await store.apply_month(mine.id, my_cal.id, "2026-11", [event(mine.id, my_cal.id, "same", NOW)])
    await store.apply_month(
        theirs.id, their_cal.id, "2026-11", [event(theirs.id, their_cal.id, "same", NOW)]
    )

    assert {e.connection_id for e in await store.month_events([mine.id], "2026-11")} == {mine.id}
    assert len(await store.month_events([mine.id, theirs.id], "2026-11")) == 2


async def test_an_event_cannot_be_applied_to_another_connections_calendar(
    store: CalendarStore,
) -> None:
    mine, theirs = await connect(store), await connect(store)
    (their_cal,) = await store.upsert_sources(theirs.id, [calendar(theirs.id)], at=NOW)
    with pytest.raises((ValueError, Exception)):
        await store.apply_month(
            mine.id, their_cal.id, "2026-11", [event(mine.id, their_cal.id, "x", NOW)]
        )


async def test_events_between_spans_months_once_per_event_and_includes_all_day(
    store: CalendarStore,
) -> None:
    made = await connect(store)
    (cal,) = await store.upsert_sources(made.id, [calendar(made.id)], at=NOW)
    edge = event(made.id, cal.id, "edge", datetime(2026, 11, 30, 23, tzinfo=UTC))
    day = event(
        made.id,
        cal.id,
        "day",
        NOW,
        all_day=True,
        starts_at=None,
        ends_at=None,
        start_date=date(2026, 12, 1),
        end_date=date(2026, 12, 2),
    )
    await store.apply_month(made.id, cal.id, "2026-11", [edge, day])  # padded windows overlap
    await store.apply_month(made.id, cal.id, "2026-12", [edge, day])

    found = await store.events_between(
        [made.id], datetime(2026, 11, 30, tzinfo=UTC), datetime(2026, 12, 2, tzinfo=UTC)
    )

    assert sorted(e.provider_event_id for e in found) == ["day", "edge"]


# --- fetch log ------------------------------------------------------------------------------------


async def test_a_fetch_is_recorded_once_per_key_and_sets_the_status(store: CalendarStore) -> None:
    made = await connect(store)
    limited = fetch(made.id, "2026-11", FetchOutcome.RATE_LIMITED)
    await store.record_fetch(limited, ConnectionStatus.RATE_LIMITED, idempotency_key="k1")

    with pytest.raises(DuplicateFetchKeyError):
        await store.record_fetch(limited, ConnectionStatus.RATE_LIMITED, idempotency_key="k1")
    assert await store.fetch_by_key("k1") == limited
    after = await store.get_connection(made.id)
    assert after is not None
    assert after.status is ConnectionStatus.RATE_LIMITED


async def test_the_latest_fetch_can_be_asked_per_month_and_for_successes(
    store: CalendarStore,
) -> None:
    made = await connect(store)
    ok = fetch(made.id, "2026-11", FetchOutcome.OK, NOW)
    failed = fetch(made.id, "2026-11", FetchOutcome.UNAVAILABLE, NOW + timedelta(minutes=1))
    other = fetch(made.id, "2026-12", FetchOutcome.OK, NOW + timedelta(minutes=2))
    for index, item in enumerate((ok, failed, other)):
        await store.record_fetch(item, ConnectionStatus.CONNECTED, idempotency_key=f"k{index}")

    assert await store.last_fetch(made.id) == other
    assert await store.last_fetch(made.id, "2026-11") == failed
    assert await store.last_fetch(made.id, "2026-11", ok_only=True) == ok
    assert await store.last_fetch(made.id, "2027-01") is None


async def test_a_fetch_for_a_disconnected_connection_is_refused(store: CalendarStore) -> None:
    made = await connect(store)
    await store.disconnect(made.id, at=NOW)
    with pytest.raises(ConnectionUnavailableError):
        await store.record_fetch(
            fetch(made.id, "2026-11"), ConnectionStatus.CONNECTED, idempotency_key="k"
        )
