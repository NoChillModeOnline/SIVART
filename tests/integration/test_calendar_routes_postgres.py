"""The calendar routes against real Postgres, as the restricted app role.

One walk through what the owner does: make a demo account, sync it, read its events, switch a
calendar off and on, remove the account. It proves the routes need only the privileges `sivart_app`
has (read, insert, update; never delete) and that event text never reaches an audit row.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from apps.api.calendar_routes import build_calendar_router
from apps.api.integrations import OutlookRuntime
from packages.core.settings import Settings
from packages.integrations.outlook.fake import HOSTILE_SUBJECT
from packages.integrations.outlook.resolve import default_resolver
from packages.integrations.outlook.sql import SqlCalendarStore
from packages.integrations.outlook.sync import CALENDAR_SYNC, CalendarSyncHandler
from packages.policy.db import APP_ROLE
from packages.policy.engine import PolicyEngine
from packages.policy.executor import Executor
from packages.policy.gate import ActionGate
from packages.policy.seal import ActionSealer
from packages.policy.sql import SqlApprovalStore, SqlAuditLog
from packages.tools.registry import ToolRegistry
from tests.fakes import owner_access

pytestmark = pytest.mark.integration

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
OWNER = "travis"
TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
WINDOW = {
    "start": (NOW - timedelta(days=7)).isoformat(),
    "end": (NOW + timedelta(days=30)).isoformat(),
}


@pytest.fixture
async def app_engine(migrated_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(
        migrated_database_url, connect_args={"server_settings": {"role": APP_ROLE}}
    )
    yield engine
    await engine.dispose()


@pytest.fixture
async def api(app_engine: AsyncEngine) -> AsyncIterator[httpx.AsyncClient]:
    store, sealer, audit = SqlCalendarStore(app_engine), ActionSealer(), SqlAuditLog(app_engine)
    gate = ActionGate(
        engine=PolicyEngine(
            ToolRegistry([CALENDAR_SYNC]), external_read_allowlist=[CALENDAR_SYNC.name]
        ),
        approvals=SqlApprovalStore(app_engine),
        audit=audit,
        owner_id=OWNER,
        sealer=sealer,
    )
    handler = CalendarSyncHandler(store, default_resolver(lambda: NOW), clock=lambda: NOW)
    executor = Executor(
        handlers={CALENDAR_SYNC.name: handler}, sealer=sealer, audit=audit, clock=lambda: NOW
    )
    runtime = OutlookRuntime(
        settings=Settings(_env_file=None),  # type: ignore[call-arg]
        store=store,
        clock=lambda: NOW,
    )
    app = FastAPI()
    app.include_router(
        build_calendar_router(
            access=owner_access(),
            store=store,
            runtime=runtime,
            gate=gate,
            executor=executor,
            owner_id=OWNER,
            clock=lambda: NOW,
            demo_enabled=True,
        )
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": f"Bearer {TOKEN}"},
    ) as client:
        yield client


async def events(api: httpx.AsyncClient, **params: str) -> list[dict[str, object]]:
    response = await api.get("/integrations/calendar/events", params={**WINDOW, **params})
    assert response.status_code == 200, response.text
    found: list[dict[str, object]] = response.json()["events"]
    return found


async def test_the_owners_whole_walk_works_with_only_the_app_roles_privileges(
    api: httpx.AsyncClient, app_engine: AsyncEngine
) -> None:
    base = "/integrations/calendar"
    key = uuid4().hex

    made = await api.post(f"{base}/demo-accounts", json={"label": "Try it", "idempotency_key": key})
    account = made.json()["id"]
    repeat = await api.post(
        f"{base}/demo-accounts", json={"label": "Try it", "idempotency_key": key}
    )
    synced = await api.post(
        f"{base}/accounts/{account}/sync", json={"idempotency_key": uuid4().hex}
    )
    listed = (await api.get(f"{base}/accounts")).json()["accounts"]
    mine = next(a for a in listed if a["id"] == account)  # other tests share this database
    shown = await events(api, account_id=account)
    subjects = {str(e["subject"]) for e in shown}

    assert (made.status_code, repeat.status_code) == (201, 200)
    assert repeat.json()["id"] == account  # one account, however many times the key is used
    assert synced.json()["outcome"] == "ok"
    assert mine["last_ok_sync"]["outcome"] == "ok"
    assert {"Team standup", "Offsite", HOSTILE_SUBJECT} <= subjects
    assert all(e["demo"] is True for e in shown)

    calendars = (await api.get(f"{base}/accounts/{account}/calendars")).json()
    primary = next(c for c in calendars["calendars"] if c["name"] == "Calendar")
    assert calendars["synced"] is True
    switch = f"{base}/accounts/{account}/calendars/{primary['id']}"
    assert (await api.patch(switch, json={"enabled": False})).json() == {
        "id": primary["id"],
        "enabled": False,
    }
    assert (
        await events(api, account_id=account) == []
    )  # switched off: hidden at once, nothing deleted
    await api.patch(switch, json={"enabled": True})
    assert await events(api, account_id=account)  # and back

    removed = await api.delete(f"{base}/accounts/{account}")
    assert removed.json() == {"account_id": account, "status": "removed"}
    assert account not in {str(e["account_id"]) for e in await events(api)}
    assert (
        await api.get(f"{base}/events", params={**WINDOW, "account_id": account})
    ).status_code == 404
    assert (
        await api.post(f"{base}/accounts/{account}/sync", json={"idempotency_key": "x"})
    ).status_code == 404
    assert (await api.delete(f"{base}/accounts/{account}")).status_code == 200  # safe to repeat

    async with app_engine.connect() as connection:
        audit_rows = (
            (await connection.execute(text("SELECT row_to_json(a)::text FROM audit_log a")))
            .scalars()
            .all()
        )
        stored = (
            await connection.execute(text("SELECT count(*) FROM calendar_events"))
        ).scalar_one()
    assert audit_rows  # the sync was audited...
    assert not [row for row in audit_rows if HOSTILE_SUBJECT in row]  # ...and holds no event text
    assert stored > 0  # the events were hidden, never erased
