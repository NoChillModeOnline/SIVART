"""The calendar store against real Postgres, as the least-privilege app role (Phase 2, slice 3)."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from packages.integrations.outlook.fake import HOSTILE_SUBJECT, FakeCalendarProvider
from packages.integrations.outlook.models import (
    AccountStatus,
    CalendarAccount,
    CalendarEvent,
    CalendarInfo,
    SyncOutcome,
    SyncResult,
)
from packages.integrations.outlook.sql import SqlCalendarStore
from packages.integrations.outlook.store import AccountUnavailableError, DuplicateSyncKeyError
from packages.integrations.outlook.untrusted import UntrustedText
from packages.policy.db import APP_ROLE

pytestmark = pytest.mark.integration

TenantKind = Literal["work", "school", "personal", "unknown"]
NOW = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)
LATER = NOW + timedelta(hours=1)
START_OF_WINDOW = datetime(2026, 11, 16, 0, 0, tzinfo=UTC)


@pytest.fixture
async def app_engine(migrated_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(
        migrated_database_url, connect_args={"server_settings": {"role": APP_ROLE}}
    )
    yield engine
    await engine.dispose()


@pytest.fixture
def store(app_engine: AsyncEngine) -> SqlCalendarStore:
    return SqlCalendarStore(app_engine)


def _account(label: str = "Work", kind: TenantKind = "work") -> CalendarAccount:
    return CalendarAccount(
        id=uuid4(),
        provider="fake",
        label=label,
        tenant_kind=kind,
        status=AccountStatus.CONNECTED,
    )


def _calendar(account_id: UUID, provider_id: str = "primary", enabled: bool = True) -> CalendarInfo:
    return CalendarInfo(
        id=uuid4(),
        account_id=account_id,
        provider_calendar_id=provider_id,
        name=UntrustedText(provider_id.title()),
        enabled=enabled,
    )


def _event(
    account_id: UUID,
    calendar_id: UUID,
    provider_event_id: str = "AAMk-1",
    *,
    subject: str = "Planning",
    starts_at: datetime = NOW + timedelta(days=1),
    removed: bool = False,
) -> CalendarEvent:
    return CalendarEvent(
        account_id=account_id,
        calendar_id=calendar_id,
        provider_event_id=provider_event_id,
        subject=UntrustedText(subject),
        starts_at=starts_at,
        ends_at=starts_at + timedelta(hours=1),
        time_zone="UTC",
        source_link="https://outlook.example.test/event/1",
        fetched_at=NOW,
        removed=removed,
    )


async def _connected(store: SqlCalendarStore, label: str = "Work") -> tuple[UUID, UUID]:
    account = _account(label)
    await store.add_account(account, msal_account_id=None, at=NOW)
    (calendar,) = await store.upsert_calendars(account.id, [_calendar(account.id)], at=NOW)
    return account.id, calendar.id


async def test_the_same_provider_event_id_in_two_accounts_is_two_rows(
    store: SqlCalendarStore,
) -> None:
    work, work_calendar = await _connected(store, "Work")
    personal, personal_calendar = await _connected(store, "Personal")

    await store.upsert_events([_event(work, work_calendar, "AAMk-same", subject="Budget")])
    await store.upsert_events([_event(personal, personal_calendar, "AAMk-same", subject="Budget")])

    events = await store.list_events(
        account_ids=[work, personal], start=NOW, end=NOW + timedelta(days=3)
    )
    assert sorted(e.account_id for e in events) == sorted([work, personal])
    assert {e.provider_event_id for e in events} == {"AAMk-same"}
    assert len({e.key for e in events}) == 2


async def test_storing_an_event_twice_updates_it_in_place(store: SqlCalendarStore) -> None:
    account, calendar = await _connected(store)

    await store.upsert_events([_event(account, calendar, subject="Draft")])
    await store.upsert_events([_event(account, calendar, subject="Final")])

    (stored,) = await store.list_events(account_ids=[account], start=NOW, end=NOW + timedelta(2))
    assert stored.subject.reveal() == "Final"


async def test_an_event_cannot_name_a_calendar_of_another_account(
    store: SqlCalendarStore,
) -> None:
    work, _ = await _connected(store, "Work")
    _, personal_calendar = await _connected(store, "Personal")

    with pytest.raises(IntegrityError):
        await store.upsert_events([_event(work, personal_calendar)])


async def test_event_text_round_trips_verbatim_and_stays_untrusted(
    store: SqlCalendarStore,
) -> None:
    account, calendar = await _connected(store)
    hostile = FakeCalendarProvider(lambda: NOW).hostile_event(account, calendar, NOW + timedelta(1))
    attendee = CalendarEvent.model_validate(
        {
            **hostile.model_dump(),
            "provider_event_id": "AAMk-people",
            "organizer": UntrustedText("'; DROP TABLE calendar_events; --"),
            "attendees": (UntrustedText("<script>alert(1)</script>"), UntrustedText("Ana")),
        }
    )

    await store.upsert_events([hostile, attendee])

    stored = {
        e.provider_event_id: e
        for e in await store.list_events(account_ids=[account], start=NOW, end=NOW + timedelta(3))
    }
    assert stored["AAMk-hostile"].subject.reveal() == HOSTILE_SUBJECT
    assert isinstance(stored["AAMk-hostile"].subject, UntrustedText)
    people = stored["AAMk-people"]
    assert people.organizer is not None
    assert people.organizer.reveal() == "'; DROP TABLE calendar_events; --"
    assert [a.reveal() for a in people.attendees] == ["<script>alert(1)</script>", "Ana"]


async def test_an_all_day_event_round_trips_as_dates(store: SqlCalendarStore) -> None:
    account, calendar = await _connected(store)
    holiday = CalendarEvent(
        account_id=account,
        calendar_id=calendar,
        provider_event_id="AAMk-holiday",
        subject=UntrustedText("Holiday"),
        all_day=True,
        start_date=date(2026, 11, 20),
        end_date=date(2026, 11, 21),
        fetched_at=NOW,
    )

    await store.upsert_events([holiday])

    (stored,) = await store.list_events(
        account_ids=[account], start=NOW, end=NOW + timedelta(days=10)
    )
    assert stored == holiday


async def test_listing_is_bounded_by_start_and_ordered(store: SqlCalendarStore) -> None:
    account, calendar = await _connected(store)
    soon = _event(account, calendar, "soon", starts_at=NOW + timedelta(hours=2))
    later = _event(account, calendar, "later", starts_at=NOW + timedelta(days=2))
    past = _event(account, calendar, "past", starts_at=NOW - timedelta(days=2))
    await store.upsert_events([later, past, soon])

    found = await store.list_events(account_ids=[account], start=NOW, end=NOW + timedelta(days=3))

    assert [e.provider_event_id for e in found] == ["soon", "later"]


async def test_removed_events_are_hidden_and_come_back_when_seen_again(
    store: SqlCalendarStore,
) -> None:
    account, calendar = await _connected(store)
    await store.upsert_events([_event(account, calendar, "a"), _event(account, calendar, "b")])

    await store.mark_removed(account, calendar, ["a"])

    start, end = NOW, NOW + timedelta(days=3)
    visible = await store.list_events(account_ids=[account], start=start, end=end)
    assert [e.provider_event_id for e in visible] == ["b"]
    shown = await store.list_events(
        account_ids=[account], start=start, end=end, include_removed=True
    )
    assert {e.provider_event_id: e.removed for e in shown} == {"a": True, "b": False}

    await store.upsert_events([_event(account, calendar, "a")])
    again = await store.list_events(account_ids=[account], start=start, end=end)
    assert {e.provider_event_id for e in again} == {"a", "b"}


async def test_removing_an_account_hides_only_its_events(store: SqlCalendarStore) -> None:
    work, work_calendar = await _connected(store, "Work")
    personal, personal_calendar = await _connected(store, "Personal")
    await store.upsert_events([_event(work, work_calendar), _event(personal, personal_calendar)])

    await store.disconnect_account(work, at=LATER)

    start, end = NOW, NOW + timedelta(days=3)
    remaining = await store.list_events(account_ids=[work, personal], start=start, end=end)
    assert [e.account_id for e in remaining] == [personal]
    (gone,) = await store.list_events(
        account_ids=[work], start=start, end=end, include_removed=True
    )
    assert gone.removed is True
    accounts = {a.id: a for a in await store.list_accounts()}
    assert accounts[work].status is AccountStatus.DISCONNECTED
    assert accounts[personal].status is AccountStatus.CONNECTED


async def test_listing_without_accounts_returns_nothing(store: SqlCalendarStore) -> None:
    account, calendar = await _connected(store)
    await store.upsert_events([_event(account, calendar)])

    assert await store.list_events(account_ids=[], start=NOW, end=NOW + timedelta(days=3)) == []


async def test_the_owners_calendar_choice_survives_a_refresh_from_the_provider(
    store: SqlCalendarStore,
) -> None:
    account = _account()
    await store.add_account(account, msal_account_id=None, at=NOW)
    (primary, birthdays) = await store.upsert_calendars(
        account.id,
        [_calendar(account.id, "primary"), _calendar(account.id, "birthdays")],
        at=NOW,
    )
    await store.set_calendar_enabled(birthdays.id, enabled=False, at=LATER)

    refreshed = await store.upsert_calendars(
        account.id,
        [_calendar(account.id, "birthdays", enabled=True), _calendar(account.id, "primary")],
        at=LATER,
    )

    by_provider = {c.provider_calendar_id: c for c in refreshed}
    assert by_provider["birthdays"].id == birthdays.id  # the stored id wins over the offered one
    assert by_provider["birthdays"].enabled is False
    assert by_provider["primary"].id == primary.id
    assert by_provider["primary"].enabled is True


async def test_account_status_changes_and_lists(store: SqlCalendarStore) -> None:
    account = _account("School", "school")
    await store.add_account(account, msal_account_id="home-id-1", at=NOW)

    await store.set_account_status(account.id, AccountStatus.EXPIRED, at=LATER)

    (stored,) = [a for a in await store.list_accounts() if a.id == account.id]
    assert (stored.label, stored.tenant_kind, stored.status) == (
        "School",
        "school",
        AccountStatus.EXPIRED,
    )
    assert await store.get_account(account.id) == stored
    assert await store.get_account(uuid4()) is None
    assert await store.msal_account_id(account.id) == "home-id-1"


async def test_the_same_sign_in_cannot_be_added_twice(store: SqlCalendarStore) -> None:
    await store.add_account(_account(), msal_account_id="home-id-dup", at=NOW)

    with pytest.raises(IntegrityError):
        await store.add_account(_account("Again"), msal_account_id="home-id-dup", at=NOW)


async def test_with_no_sync_row_there_is_no_last_sync(store: SqlCalendarStore) -> None:
    account, _ = await _connected(store)

    assert await store.last_sync(account) is None
    assert await store.last_ok_sync(account) is None


async def test_the_last_sync_is_the_latest_row_and_the_last_ok_skips_failures(
    store: SqlCalendarStore,
) -> None:
    account, _ = await _connected(store)
    ok = SyncResult(
        account_id=account,
        outcome=SyncOutcome.OK,
        fetched=12,
        started_at=NOW,
        finished_at=NOW + timedelta(seconds=3),
    )
    limited = SyncResult(
        account_id=account,
        outcome=SyncOutcome.RATE_LIMITED,
        fetched=0,
        retry_after_seconds=30,
        started_at=LATER,
        finished_at=LATER + timedelta(seconds=1),
    )
    await store.record_sync(ok)
    await store.record_sync(limited)

    assert await store.last_sync(account) == limited
    assert await store.last_ok_sync(account) == ok


async def test_sync_rows_of_two_accounts_stay_separate(store: SqlCalendarStore) -> None:
    work, _ = await _connected(store, "Work")
    personal, _ = await _connected(store, "Personal")
    await store.record_sync(
        SyncResult(
            account_id=work,
            outcome=SyncOutcome.EXPIRED,
            fetched=0,
            started_at=NOW,
            finished_at=NOW,
        )
    )

    assert (await store.last_sync(work)) is not None
    assert await store.last_sync(personal) is None


@pytest.mark.parametrize(
    "statement",
    [
        # A timed event with no end, an all-day event with times, and a backwards event:
        "INSERT INTO calendar_events (id, account_id, calendar_id, provider_event_id, subject, "
        "attendees, all_day, starts_at, fetched_at, removed) "
        "SELECT gen_random_uuid(), a.id, c.id, 'bad-1', 's', '[]', false, now(), now(), false "
        "FROM calendars c JOIN integration_accounts a ON a.id = c.account_id LIMIT 1",
        "INSERT INTO calendar_events (id, account_id, calendar_id, provider_event_id, subject, "
        "attendees, all_day, starts_at, ends_at, start_date, end_date, fetched_at, removed) "
        "SELECT gen_random_uuid(), a.id, c.id, 'bad-2', 's', '[]', true, now(), now(), "
        "current_date, current_date + 1, now(), false "
        "FROM calendars c JOIN integration_accounts a ON a.id = c.account_id LIMIT 1",
        "INSERT INTO calendar_events (id, account_id, calendar_id, provider_event_id, subject, "
        "attendees, all_day, starts_at, ends_at, fetched_at, removed) "
        "SELECT gen_random_uuid(), a.id, c.id, 'bad-3', 's', '[]', false, now(), "
        "now() - interval '1 hour', now(), false "
        "FROM calendars c JOIN integration_accounts a ON a.id = c.account_id LIMIT 1",
    ],
)
async def test_the_database_refuses_a_malformed_event(
    store: SqlCalendarStore, app_engine: AsyncEngine, statement: str
) -> None:
    await _connected(store)

    with pytest.raises(DBAPIError, match="ck_calendar_events_shape"):
        async with app_engine.begin() as connection:
            await connection.execute(text(statement))


async def test_a_snapshot_waits_for_a_disconnect_in_progress_and_then_refuses(
    store: SqlCalendarStore, app_engine: AsyncEngine
) -> None:
    # The snapshot locks the account row. A disconnect that got the lock first must finish before
    # the snapshot looks, so it sees "disconnected" and writes nothing (it cannot un-hide events).
    account, calendar = await _connected(store)
    event = _event(account, calendar, "late", starts_at=START_OF_WINDOW + timedelta(days=1))
    lock = {"id": account}

    async with app_engine.connect() as disconnecting:
        await disconnecting.execute(
            text("SELECT status FROM integration_accounts WHERE id = :id FOR UPDATE"), lock
        )
        snapshot = asyncio.create_task(
            store.apply_calendar_snapshot(
                account,
                calendar,
                [event],
                start=START_OF_WINDOW,
                end=START_OF_WINDOW + timedelta(days=10),
            )
        )
        await asyncio.sleep(0.5)
        assert not snapshot.done()  # blocked on the row lock, not racing past it
        await disconnecting.execute(
            text("UPDATE integration_accounts SET status = 'disconnected' WHERE id = :id"), lock
        )
        await disconnecting.commit()

    with pytest.raises(AccountUnavailableError):
        await snapshot
    window = {"start": START_OF_WINDOW, "end": START_OF_WINDOW + timedelta(days=10)}
    assert await store.list_events(account_ids=[account], include_removed=True, **window) == []


async def test_many_finishes_racing_on_one_key_record_exactly_one_sync(
    store: SqlCalendarStore, app_engine: AsyncEngine
) -> None:
    account, _ = await _connected(store)
    key = uuid4().hex

    def result(fetched: int) -> SyncResult:
        return SyncResult(
            account_id=account,
            outcome=SyncOutcome.OK,
            fetched=fetched,
            started_at=NOW,
            finished_at=NOW + timedelta(seconds=1),
        )

    outcomes = await asyncio.gather(
        *[
            store.finish_sync(result(n), AccountStatus.CONNECTED, idempotency_key=key, at=LATER)
            for n in range(6)
        ],
        return_exceptions=True,
    )

    assert [o for o in outcomes if o is True] == [True]  # exactly one finish won
    assert sum(isinstance(o, DuplicateSyncKeyError) for o in outcomes) == 5
    async with app_engine.connect() as connection:
        rows = (
            await connection.execute(
                text("SELECT count(*) FROM calendar_syncs WHERE idempotency_key = :key"),
                {"key": key},
            )
        ).scalar_one()
    assert rows == 1
    assert await store.sync_by_key(key) is not None
