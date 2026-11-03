"""What the application's database role may and may not do. Needs `make services-up`.

Sessions switch to the app role with the `role` server setting, so no role password is involved
and the dev role's login is never touched.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from packages.policy.db import APP_ROLE
from packages.policy.engine import PolicyEngine
from packages.policy.gate import ActionGate, GateKind
from packages.policy.models import AuditEvent
from packages.policy.sql import SqlApprovalStore, SqlAuditLog
from packages.tools.calls import ToolCall
from packages.tools.registry import ToolRegistry

pytestmark = pytest.mark.integration

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
async def owner(migrated_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(migrated_database_url)
    async with engine.begin() as connection:
        await connection.execute(text("TRUNCATE approvals"))
    yield engine
    await engine.dispose()


@pytest.fixture
async def app(migrated_database_url: str, owner: AsyncEngine) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(
        migrated_database_url, connect_args={"server_settings": {"role": APP_ROLE}}
    )
    yield engine
    await engine.dispose()


async def test_sessions_really_run_as_the_app_role(app: AsyncEngine) -> None:
    async with app.connect() as connection:
        current = (await connection.execute(text("SELECT current_user"))).scalar_one()

    assert current == APP_ROLE


async def test_app_role_can_run_the_whole_approval_flow(
    app: AsyncEngine, registry: ToolRegistry
) -> None:
    gate = ActionGate(
        engine=PolicyEngine(registry),
        approvals=SqlApprovalStore(app),
        audit=SqlAuditLog(app),
        owner_id="travis",
    )
    call = ToolCall(
        tool="email.send",
        arguments={"to": "a@b.c", "subject": uuid4().hex},
        idempotency_key=uuid4().hex,
    )

    pending = await gate.submit(call, requested_by="agent")
    assert pending.request is not None
    await gate.decide(pending.request.id, approver="travis", approve=True)
    outcome = await gate.authorize_approved(pending.request.id, call)

    assert outcome.kind is GateKind.AUTHORIZED


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_log SET actor = 'tampered'",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
        "ALTER TABLE audit_log DISABLE TRIGGER ALL",
        "DROP TABLE audit_log",
        "DELETE FROM approvals",
        "TRUNCATE approvals",
        "DROP TABLE approvals",
        "UPDATE approvals SET fingerprint = 'forged'",
        "UPDATE approvals SET arguments_redacted = '{}'",
        "UPDATE approvals SET idempotency_key = 'swapped'",
        "UPDATE approvals SET sealed_arguments = 'swapped'",
        "CREATE TABLE smuggled (id int)",
        "DELETE FROM notes",
        "TRUNCATE notes",
        "UPDATE notes SET title = 'rewritten'",
        "DROP TABLE notes",
        "DELETE FROM runs",
        "TRUNCATE runs",
        "DROP TABLE runs",
        "UPDATE runs SET manifest_hash = 'forged'",
        "UPDATE runs SET skill_id = 'other-skill'",
        "UPDATE runs SET input = '{}'",
        "UPDATE runs SET requested_by = 'someone'",
        "UPDATE runs SET created_at = now()",
        "UPDATE run_events SET payload = '{}'",
        "DELETE FROM run_events",
        "TRUNCATE run_events",
        "ALTER TABLE run_events DISABLE TRIGGER ALL",
        "DELETE FROM artifacts",
        "UPDATE artifacts SET sha256 = 'swapped'",
    ],
)
async def test_app_role_is_denied(app: AsyncEngine, statement: str) -> None:
    await SqlAuditLog(app).append(
        AuditEvent(at=NOW, event_type="call_evaluated", actor="agent", fingerprint=uuid4().hex)
    )

    with pytest.raises(DBAPIError, match=r"permission denied|must be owner"):
        async with app.begin() as connection:
            await connection.execute(text(statement))
