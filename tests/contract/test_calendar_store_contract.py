"""Behaviour every CalendarStore must share. The sql param needs Postgres (marked integration)."""

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from packages.integrations.outlook.memory import InMemoryCalendarStore
from packages.integrations.outlook.models import (
    AccountStatus,
    CalendarAccount,
    CalendarEvent,
    CalendarInfo,
    SyncOutcome,
    SyncResult,
)
from packages.integrations.outlook.sql import SqlCalendarStore
from packages.integrations.outlook.store import (
    AccountUnavailableError,
    CalendarStore,
    DuplicateSyncKeyError,
)
from packages.integrations.outlook.untrusted import UntrustedText
from packages.policy.db import APP_ROLE

NOW = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)
LATER = NOW + timedelta(hours=1)
START = datetime(2026, 11, 16, 0, 0, tzinfo=UTC)  # a sync window is [START, END)
END = START + timedelta(days=10)


@pytest.fixture(params=["memory", pytest.param("sql", marks=pytest.mark.integration)])
async def store(request: pytest.FixtureRequest) -> AsyncIterator[CalendarStore]:
    if request.param == "memory":
        yield InMemoryCalendarStore()
        return
    url: str = request.getfixturevalue("migrated_database_url")
    owner = create_async_engine(url)
    async with owner.begin() as connection:
        await connection.execute(
            text("TRUNCATE calendar_events, calendar_syncs, calendars, integration_accounts")
        )
    await owner.dispose()
    # Runs as the least-privilege application role, exactly as in production.
    engine = create_async_engine(url, connect_args={"server_settings": {"role": APP_ROLE}})
    yield SqlCalendarStore(engine)
    await engine.dispose()


def _key() -> str:
    return uuid4().hex


async def _account(
    store: CalendarStore, label: str = "Work", kind: Literal["work", "personal"] = "work"
) -> UUID:
    account = CalendarAccount(
        id=uuid4(),
        provider="fake",
        label=label,
        tenant_kind=kind,
        status=AccountStatus.CONNECTED,
    )
    await store.add_account(account, msal_account_id=None, at=NOW)
    return account.id


async def _calendar(
    store: CalendarStore, account: UUID, provider_id: str = "primary", enabled: bool = True
) -> UUID:
    info = CalendarInfo(
        id=uuid4(),
        account_id=account,
        provider_calendar_id=provider_id,
        name=UntrustedText(provider_id.title()),
        enabled=enabled,
    )
    (stored,) = await store.upsert_calendars(account, [info], at=NOW)
    return stored.id


def _event(
    account: UUID,
    calendar: UUID,
    provider_event_id: str,
    starts_at: datetime,
    subject: str = "Planning",
) -> CalendarEvent:
    return CalendarEvent(
        account_id=account,
        calendar_id=calendar,
        provider_event_id=provider_event_id,
        subject=UntrustedText(subject),
        starts_at=starts_at,
        ends_at=starts_at + timedelta(hours=1),
        time_zone="UTC",
        fetched_at=NOW,
    )


def _all_day(account: UUID, calendar: UUID, provider_event_id: str, day: date) -> CalendarEvent:
    return CalendarEvent(
        account_id=account,
        calendar_id=calendar,
        provider_event_id=provider_event_id,
        subject=UntrustedText("Holiday"),
        all_day=True,
        start_date=day,
        end_date=day + timedelta(days=1),
        fetched_at=NOW,
    )


async def _visible(store: CalendarStore, account: UUID) -> set[str]:
    events = await store.list_events(
        account_ids=[account], start=START - timedelta(days=30), end=END
    )
    return {e.provider_event_id for e in events}


def _result(
    account: UUID, outcome: SyncOutcome = SyncOutcome.OK, at: datetime = NOW, fetched: int = 3
) -> SyncResult:
    return SyncResult(
        account_id=account,
        outcome=outcome,
        fetched=fetched,
        started_at=at,
        finished_at=at + timedelta(seconds=2),
    )


# --- behaviour from slice 3 that both stores must keep -----------------------------------------


async def test_the_same_provider_event_id_in_two_accounts_is_two_events(
    store: CalendarStore,
) -> None:
    work, personal = await _account(store, "Work"), await _account(store, "Personal", "personal")
    work_calendar, personal_calendar = (
        await _calendar(store, work),
        await _calendar(store, personal),
    )
    at = START + timedelta(days=1)
    await store.upsert_events([_event(work, work_calendar, "same", at)])
    await store.upsert_events([_event(personal, personal_calendar, "same", at)])

    events = await store.list_events(account_ids=[work, personal], start=START, end=END)

    assert {e.account_id for e in events} == {work, personal}
    assert len({e.key for e in events}) == 2


async def test_a_calendar_refresh_keeps_the_stored_id_and_the_owners_choice(
    store: CalendarStore,
) -> None:
    account = await _account(store)
    primary = await _calendar(store, account, "primary")
    await store.set_calendar_enabled(primary, enabled=False, at=LATER)

    (refreshed,) = await store.upsert_calendars(
        account,
        [
            CalendarInfo(
                id=uuid4(),
                account_id=account,
                provider_calendar_id="primary",
                name=UntrustedText("Renamed"),
                enabled=True,
            )
        ],
        at=LATER,
    )

    assert refreshed.id == primary
    assert refreshed.enabled is False
    assert refreshed.name.reveal() == "Renamed"


async def test_removed_events_are_hidden_and_removing_an_account_hides_only_its_events(
    store: CalendarStore,
) -> None:
    work, personal = await _account(store, "Work"), await _account(store, "Personal", "personal")
    work_calendar, personal_calendar = (
        await _calendar(store, work),
        await _calendar(store, personal),
    )
    at = START + timedelta(days=1)
    await store.upsert_events(
        [_event(work, work_calendar, "a", at), _event(work, work_calendar, "b", at)]
    )
    await store.upsert_events([_event(personal, personal_calendar, "a", at)])

    await store.mark_removed(work, work_calendar, ["a"])
    assert await _visible(store, work) == {"b"}

    await store.disconnect_account(work, at=LATER)
    assert await _visible(store, work) == set()
    assert await _visible(store, personal) == {"a"}
    stored = {a.id: a for a in await store.list_accounts()}
    assert stored[work].status is AccountStatus.DISCONNECTED
    assert stored[personal].status is AccountStatus.CONNECTED


# --- apply_calendar_snapshot -------------------------------------------------------------------


async def test_a_snapshot_hides_only_events_missing_from_it_inside_the_window(
    store: CalendarStore,
) -> None:
    account = await _account(store)
    calendar = await _calendar(store, account)
    inside = START + timedelta(days=2)
    await store.upsert_events(
        [
            _event(account, calendar, "kept", inside),
            _event(account, calendar, "gone", inside),
            _event(account, calendar, "before", START - timedelta(days=3)),  # outside the window
            _event(account, calendar, "after", END + timedelta(days=3)),
        ]
    )

    hidden = await store.apply_calendar_snapshot(
        account,
        calendar,
        [
            _event(account, calendar, "kept", inside, subject="Renamed"),
            _event(account, calendar, "new", inside),
        ],
        start=START,
        end=END,
    )

    assert hidden == 1
    events = {
        e.provider_event_id: e
        for e in await store.list_events(
            account_ids=[account], start=START - timedelta(days=30), end=END + timedelta(days=30)
        )
    }
    assert set(events) == {"kept", "new", "before", "after"}  # "gone" is hidden, out-of-window stay
    assert events["kept"].subject.reveal() == "Renamed"  # and the snapshot refreshed what it holds


async def test_an_empty_snapshot_hides_the_whole_window_but_nothing_outside_it(
    store: CalendarStore,
) -> None:
    account = await _account(store)
    calendar = await _calendar(store, account)
    await store.upsert_events(
        [
            _event(account, calendar, "inside", START + timedelta(days=1)),
            _event(account, calendar, "outside", END + timedelta(days=1)),
        ]
    )

    hidden = await store.apply_calendar_snapshot(account, calendar, [], start=START, end=END)

    assert hidden == 1
    assert await store.list_events(account_ids=[account], start=START, end=END) == []
    assert await _visible_far(store, account) == {"outside"}


async def _visible_far(store: CalendarStore, account: UUID) -> set[str]:
    far = await store.list_events(
        account_ids=[account], start=START - timedelta(days=400), end=END + timedelta(days=400)
    )
    return {e.provider_event_id for e in far}


async def test_a_reappearing_event_is_visible_again(store: CalendarStore) -> None:
    account = await _account(store)
    calendar = await _calendar(store, account)
    at = START + timedelta(days=1)
    await store.upsert_events([_event(account, calendar, "x", at)])
    await store.apply_calendar_snapshot(account, calendar, [], start=START, end=END)
    assert await _visible(store, account) == set()

    await store.apply_calendar_snapshot(
        account, calendar, [_event(account, calendar, "x", at)], start=START, end=END
    )

    assert await _visible(store, account) == {"x"}


async def test_a_snapshot_leaves_other_calendars_and_accounts_alone(store: CalendarStore) -> None:
    work, personal = await _account(store, "Work"), await _account(store, "Personal", "personal")
    primary, other = await _calendar(store, work, "primary"), await _calendar(store, work, "other")
    personal_primary = await _calendar(store, personal, "primary")
    at = START + timedelta(days=1)
    await store.upsert_events(
        [
            _event(work, primary, "same", at),
            _event(work, other, "same", at),
            _event(personal, personal_primary, "same", at),
        ]
    )

    await store.apply_calendar_snapshot(work, primary, [], start=START, end=END)

    events = await store.list_events(account_ids=[work, personal], start=START, end=END)
    assert {(e.account_id, e.calendar_id) for e in events} == {
        (work, other),
        (personal, personal_primary),
    }


async def test_all_day_events_count_from_midnight_utc_for_the_window(store: CalendarStore) -> None:
    account = await _account(store)
    calendar = await _calendar(store, account)
    await store.upsert_events(
        [
            _all_day(account, calendar, "first-day", START.date()),  # 00:00 on START: inside
            _all_day(account, calendar, "day-before", START.date() - timedelta(days=1)),
            _all_day(
                account, calendar, "end-day", END.date()
            ),  # 00:00 on END: outside [START, END)
        ]
    )

    hidden = await store.apply_calendar_snapshot(account, calendar, [], start=START, end=END)

    assert hidden == 1  # only "first-day" starts inside the window
    assert await _visible_far(store, account) == {"day-before", "end-day"}


async def test_a_snapshot_for_a_disconnected_account_writes_nothing(store: CalendarStore) -> None:
    account = await _account(store)
    calendar = await _calendar(store, account)
    at = START + timedelta(days=1)
    await store.upsert_events([_event(account, calendar, "old", at)])
    await store.disconnect_account(account, at=LATER)

    with pytest.raises(AccountUnavailableError):
        await store.apply_calendar_snapshot(
            account, calendar, [_event(account, calendar, "new", at)], start=START, end=END
        )

    far = await store.list_events(account_ids=[account], start=START, end=END, include_removed=True)
    assert {(e.provider_event_id, e.removed) for e in far} == {("old", True)}  # no "new", no unhide


async def test_a_snapshot_for_an_unknown_account_is_refused(store: CalendarStore) -> None:
    with pytest.raises(AccountUnavailableError):
        await store.apply_calendar_snapshot(uuid4(), uuid4(), [], start=START, end=END)


async def test_a_snapshot_refuses_events_of_another_calendar_and_writes_nothing(
    store: CalendarStore,
) -> None:
    account = await _account(store)
    calendar, other = await _calendar(store, account, "a"), await _calendar(store, account, "b")
    at = START + timedelta(days=1)
    await store.upsert_events([_event(account, calendar, "old", at)])

    with pytest.raises(ValueError, match="snapshot"):
        await store.apply_calendar_snapshot(
            account,
            calendar,
            [_event(account, calendar, "fine", at), _event(account, other, "stray", at)],
            start=START,
            end=END,
        )

    assert await _visible(store, account) == {"old"}  # "old" not hidden, "fine" not stored


# --- finish_sync and sync_by_key ---------------------------------------------------------------


async def test_finish_sync_records_the_row_and_sets_the_status_together(
    store: CalendarStore,
) -> None:
    account = await _account(store)
    result = _result(account, SyncOutcome.RATE_LIMITED)
    limited = result.model_copy(update={"retry_after_seconds": 30})

    applied = await store.finish_sync(
        limited, AccountStatus.RATE_LIMITED, idempotency_key=_key(), at=LATER
    )

    assert applied is True
    assert await store.last_sync(account) == limited
    stored = await store.get_account(account)
    assert stored is not None
    assert stored.status is AccountStatus.RATE_LIMITED


async def test_finish_sync_never_reconnects_a_disconnected_account(store: CalendarStore) -> None:
    account = await _account(store)
    await store.disconnect_account(account, at=NOW)
    result = _result(account)

    applied = await store.finish_sync(
        result, AccountStatus.CONNECTED, idempotency_key=_key(), at=LATER
    )

    assert applied is False  # the sync ran and is recorded, but the owner's disconnect stands
    assert await store.last_sync(account) == result
    stored = await store.get_account(account)
    assert stored is not None
    assert stored.status is AccountStatus.DISCONNECTED


async def test_finish_sync_for_an_unknown_account_is_refused(store: CalendarStore) -> None:
    with pytest.raises(AccountUnavailableError):
        await store.finish_sync(
            _result(uuid4()), AccountStatus.CONNECTED, idempotency_key=_key(), at=NOW
        )


async def test_sync_by_key_returns_the_recorded_result_or_nothing(store: CalendarStore) -> None:
    account = await _account(store)
    key = _key()
    result = _result(account, fetched=7)
    assert await store.sync_by_key(key) is None

    await store.finish_sync(result, AccountStatus.CONNECTED, idempotency_key=key, at=NOW)

    assert await store.sync_by_key(key) == result
    assert await store.sync_by_key(_key()) is None


async def test_a_second_finish_with_the_same_key_is_rejected_and_changes_nothing(
    store: CalendarStore,
) -> None:
    account = await _account(store)
    key = _key()
    first = _result(account, fetched=1)
    await store.finish_sync(first, AccountStatus.CONNECTED, idempotency_key=key, at=NOW)

    with pytest.raises(DuplicateSyncKeyError):
        await store.finish_sync(
            _result(account, SyncOutcome.ERROR, at=LATER, fetched=0),
            AccountStatus.ERROR,
            idempotency_key=key,
            at=LATER,
        )

    assert await store.sync_by_key(key) == first
    assert await store.last_sync(account) == first
    stored = await store.get_account(account)
    assert stored is not None
    assert stored.status is AccountStatus.CONNECTED  # the rejected finish did not touch the status


async def test_keyless_sync_rows_still_record_and_the_last_ok_skips_failures(
    store: CalendarStore,
) -> None:
    account = await _account(store)
    ok = _result(account, SyncOutcome.OK, at=NOW)
    failed = _result(account, SyncOutcome.ERROR, at=LATER, fetched=0)
    await store.record_sync(ok)
    await store.record_sync(failed)

    assert await store.last_sync(account) == failed
    assert await store.last_ok_sync(account) == ok
    assert await store.sync_by_key(_key()) is None


# --- looking an account up by its sign-in (a repeat sign-in refreshes instead of failing) --------


async def _signed_in(
    store: CalendarStore, msal_id: str, provider: Literal["outlook", "fake"] = "outlook"
) -> UUID:
    account = CalendarAccount(
        id=uuid4(),
        provider=provider,
        label=f"Account {msal_id}",
        tenant_kind="work",
        status=AccountStatus.CONNECTED,
    )
    await store.add_account(account, msal_account_id=msal_id, at=NOW)
    return account.id


async def test_an_account_is_found_by_its_provider_and_sign_in_identifier(
    store: CalendarStore,
) -> None:
    work = await _signed_in(store, "uid-1.tenant-a")
    personal = await _signed_in(store, "uid-2.9188040d")

    found = await store.account_for_sign_in("outlook", "uid-1.tenant-a")
    other = await store.account_for_sign_in("outlook", "uid-2.9188040d")

    assert found is not None
    assert other is not None
    assert (found.id, other.id) == (work, personal)
    assert found.provider == "outlook"


async def test_a_sign_in_is_never_matched_across_providers_or_when_unknown(
    store: CalendarStore,
) -> None:
    await _signed_in(store, "shared-id", provider="fake")

    assert await store.account_for_sign_in("outlook", "shared-id") is None  # other provider
    assert await store.account_for_sign_in("outlook", "never-seen") is None
    assert await store.account_for_sign_in("fake", "shared-id") is not None


async def test_a_disconnected_account_is_still_found_so_signing_in_again_can_revive_it(
    store: CalendarStore,
) -> None:
    account = await _signed_in(store, "uid-3.tenant-b")
    await store.disconnect_account(account, at=LATER)

    found = await store.account_for_sign_in("outlook", "uid-3.tenant-b")

    assert found is not None
    assert (found.id, found.status) == (account, AccountStatus.DISCONNECTED)


async def test_accounts_added_without_a_sign_in_never_match_a_lookup(store: CalendarStore) -> None:
    await _account(store, "No sign-in")  # msal_account_id is None

    assert await store.account_for_sign_in("fake", "None") is None
    assert await store.account_for_sign_in("fake", "") is None
