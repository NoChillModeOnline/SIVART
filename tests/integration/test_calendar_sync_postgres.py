"""calendar.sync through the real gate and executor against Postgres, as the app role."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from packages.integrations.outlook.models import AccountStatus, CalendarAccount
from packages.integrations.outlook.resolve import default_resolver
from packages.integrations.outlook.sql import SqlCalendarStore
from packages.integrations.outlook.sync import CALENDAR_SYNC, CalendarSyncHandler, request_sync
from packages.policy.db import APP_ROLE
from packages.policy.engine import PolicyEngine
from packages.policy.executor import Executor
from packages.policy.gate import ActionGate
from packages.policy.seal import ActionSealer
from packages.policy.sql import SqlApprovalStore, SqlAuditLog
from packages.tools.registry import ToolRegistry

pytestmark = pytest.mark.integration

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
OWNER = "travis"


@pytest.fixture
async def app_engine(migrated_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(
        migrated_database_url, connect_args={"server_settings": {"role": APP_ROLE}}
    )
    yield engine
    await engine.dispose()


def build(engine: AsyncEngine) -> tuple[SqlCalendarStore, ActionGate, Executor]:
    store, sealer, audit = SqlCalendarStore(engine), ActionSealer(), SqlAuditLog(engine)
    gate = ActionGate(
        engine=PolicyEngine(
            ToolRegistry([CALENDAR_SYNC]), external_read_allowlist=[CALENDAR_SYNC.name]
        ),
        approvals=SqlApprovalStore(engine),
        audit=audit,
        owner_id=OWNER,
        sealer=sealer,
    )
    handler = CalendarSyncHandler(store, default_resolver(lambda: NOW), clock=lambda: NOW)
    executor = Executor(
        handlers={CALENDAR_SYNC.name: handler}, sealer=sealer, audit=audit, clock=lambda: NOW
    )
    return store, gate, executor


async def add_account(store: SqlCalendarStore, label: str, provider: str = "fake") -> UUID:
    account = CalendarAccount.model_validate(
        {
            "id": uuid4(),
            "provider": provider,
            "label": label,
            "tenant_kind": "work",
            "status": "connected",
        }
    )
    await store.add_account(account, msal_account_id=None, at=NOW)
    return account.id


async def visible_ids(store: SqlCalendarStore, account: UUID) -> set[str]:
    events = await store.list_events(
        account_ids=[account], start=NOW - timedelta(days=60), end=NOW + timedelta(days=90)
    )
    return {e.provider_event_id for e in events}


async def test_a_sync_stores_the_events_once_per_key_and_audits_every_request(
    app_engine: AsyncEngine,
) -> None:
    store, gate, executor = build(app_engine)
    account = await add_account(store, "Work")
    key = uuid4().hex

    first = await request_sync(
        gate=gate, executor=executor, owner_id=OWNER, account_id=account, idempotency_key=key
    )
    replay = await request_sync(
        gate=gate, executor=executor, owner_id=OWNER, account_id=account, idempotency_key=key
    )

    assert (first.outcome, first.replayed) == ("ok", False)
    assert (replay.outcome, replay.replayed, replay.fetched) == ("ok", True, first.fetched)
    assert len(await visible_ids(store, account)) == first.fetched > 0
    row = await store.sync_by_key(key)
    assert row is not None
    assert row.account_id == account
    stored = await store.get_account(account)
    assert stored is not None
    assert stored.status is AccountStatus.CONNECTED
    async with app_engine.connect() as connection:
        events = (
            (
                await connection.execute(
                    text(
                        "SELECT event_type FROM audit_log WHERE tool = 'calendar.sync' ORDER BY id"
                    )
                )
            )
            .scalars()
            .all()
        )
    assert events.count("call_evaluated") >= 2  # every request audited, replay included
    assert "execution_failed" not in events


async def test_an_event_that_vanishes_is_hidden_and_two_accounts_stay_apart(
    app_engine: AsyncEngine,
) -> None:
    store, gate, executor = build(app_engine)
    one, two = await add_account(store, "One"), await add_account(store, "Two")
    for account in (one, two):
        report = await request_sync(
            gate=gate,
            executor=executor,
            owner_id=OWNER,
            account_id=account,
            idempotency_key=uuid4().hex,
        )
        assert report.outcome == "ok"
    before_one, before_two = await visible_ids(store, one), await visible_ids(store, two)
    assert before_one == before_two  # the fake gives every account the same provider ids

    calendars = {c.provider_calendar_id: c.id for c in await store.list_calendars(one)}
    await store.mark_removed(one, calendars["primary"], ["AAMk-offsite"])

    assert "AAMk-offsite" not in await visible_ids(store, one)
    assert "AAMk-offsite" in await visible_ids(store, two)  # the other account is untouched
    # the next sync of "one" brings the event back, because the provider still has it
    again = await request_sync(
        gate=gate, executor=executor, owner_id=OWNER, account_id=one, idempotency_key=uuid4().hex
    )
    assert again.outcome == "ok"
    assert "AAMk-offsite" in await visible_ids(store, one)


async def test_a_disconnected_account_and_an_unsignable_one_write_nothing(
    app_engine: AsyncEngine,
) -> None:
    store, gate, executor = build(app_engine)
    gone = await add_account(store, "Gone")
    await store.disconnect_account(gone, at=NOW)
    outlook = await add_account(store, "Real", provider="outlook")

    refused = await request_sync(
        gate=gate, executor=executor, owner_id=OWNER, account_id=gone, idempotency_key=uuid4().hex
    )
    no_provider = await request_sync(
        gate=gate,
        executor=executor,
        owner_id=OWNER,
        account_id=outlook,
        idempotency_key=uuid4().hex,
    )

    assert (refused.outcome, refused.reason) == ("refused", "AccountNotSyncableError")
    assert (no_provider.outcome, no_provider.reason) == ("refused", "ProviderUnavailableError")
    assert await store.last_sync(gone) is None
    assert await store.last_sync(outlook) is None
    assert await visible_ids(store, outlook) == set()
