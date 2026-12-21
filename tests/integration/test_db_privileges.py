"""What the application's database role may and may not do. Needs `make services-up`.

Sessions switch to the app role with the `role` server setting, so no role password is involved
and the dev role's login is never touched.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import TextClause, text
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
        await connection.execute(text("TRUNCATE approvals, run_proposals"))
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
        "UPDATE runs SET parent_run_id = NULL",
        "UPDATE runs SET parent_run_id = id",
        "UPDATE run_events SET payload = '{}'",
        "DELETE FROM run_events",
        "TRUNCATE run_events",
        "ALTER TABLE run_events DISABLE TRIGGER ALL",
        "DELETE FROM artifacts",
        "UPDATE artifacts SET sha256 = 'swapped'",
        "DELETE FROM signals",
        "TRUNCATE signals",
        "UPDATE signals SET text = 'rewritten'",
        "UPDATE signals SET dedupe_key = 'swapped'",
        "DROP TABLE signals",
        "DELETE FROM work_orders",
        "TRUNCATE work_orders",
        "DROP TABLE work_orders",
        "UPDATE work_orders SET type = 'create_task'",
        "UPDATE work_orders SET params = '{}'",
        "UPDATE work_orders SET requested_by = 'someone'",
        "UPDATE work_orders SET signal_id = NULL",
        "UPDATE work_orders SET created_at = now()",
        "DELETE FROM work_order_steps",
        "TRUNCATE work_order_steps",
        "UPDATE work_order_steps SET arguments = '{}'",
        "UPDATE work_order_steps SET tool = 'other.tool'",
        "UPDATE work_order_steps SET idempotency_key = 'swapped'",
        "DELETE FROM work_order_events",
        "TRUNCATE work_order_events",
        "UPDATE work_order_events SET reason = 'rewritten'",
        "ALTER TABLE work_order_events DISABLE TRIGGER ALL",
        "ALTER TABLE work_orders DISABLE TRIGGER ALL",
        "DELETE FROM receipts",
        "TRUNCATE receipts",
        "UPDATE receipts SET adapter = 'real'",
        "UPDATE receipts SET source = 'executor'",
        "DELETE FROM verification_results",
        "TRUNCATE verification_results",
        "UPDATE verification_results SET status = 'passed'",
        "DELETE FROM fake_tasks",
        "TRUNCATE fake_tasks",
        "UPDATE fake_tasks SET title = 'rewritten'",
        "UPDATE fake_tasks SET idempotency_key = 'swapped'",
        "DROP TABLE fake_tasks",
        "DELETE FROM calendar_connections",
        "TRUNCATE calendar_connections",
        "DROP TABLE calendar_connections",
        "UPDATE calendar_connections SET provider = 'demo'",
        "UPDATE calendar_connections SET subject = 'swapped'",
        "UPDATE calendar_connections SET kind = 'personal'",
        "UPDATE calendar_connections SET created_at = now()",
        "DELETE FROM calendar_sources",
        "TRUNCATE calendar_sources",
        "DROP TABLE calendar_sources",
        "UPDATE calendar_sources SET connection_id = gen_random_uuid()",
        "UPDATE calendar_sources SET provider_calendar_id = 'swapped'",
        "DELETE FROM calendar_month_events",
        "TRUNCATE calendar_month_events",
        "DROP TABLE calendar_month_events",
        "UPDATE calendar_month_events SET connection_id = gen_random_uuid()",
        "UPDATE calendar_month_events SET calendar_id = gen_random_uuid()",
        "UPDATE calendar_month_events SET month = '2000-01'",
        "UPDATE calendar_month_events SET provider_event_id = 'swapped'",
        "DELETE FROM calendar_month_fetches",
        "TRUNCATE calendar_month_fetches",
        "DROP TABLE calendar_month_fetches",
        "UPDATE calendar_month_fetches SET outcome = 'ok'",
        "UPDATE calendar_month_fetches SET fetched = 0",
        "UPDATE calendar_month_fetches SET connection_id = gen_random_uuid()",
        "UPDATE calendar_month_fetches SET idempotency_key = 'swapped'",
        "DELETE FROM run_proposals",
        "TRUNCATE run_proposals",
        "DROP TABLE run_proposals",
        "ALTER TABLE run_proposals DISABLE TRIGGER ALL",
        "UPDATE run_proposals SET tool = 'email.send'",
        "UPDATE run_proposals SET fingerprint = 'forged'",
        "UPDATE run_proposals SET idempotency_key = 'swapped'",
        "UPDATE run_proposals SET arguments_redacted = '{}'",
        "UPDATE run_proposals SET hidden_fields = '[]'",
        "UPDATE run_proposals SET sealed_arguments = 'swapped'",
        "UPDATE run_proposals SET run_id = gen_random_uuid()",
        "UPDATE run_proposals SET root_run_id = gen_random_uuid()",
        "UPDATE run_proposals SET created_at = now()",
        "UPDATE run_proposals SET expires_at = now() + interval '1 year'",
    ],
)
async def test_app_role_is_denied(app: AsyncEngine, statement: str) -> None:
    await SqlAuditLog(app).append(
        AuditEvent(at=NOW, event_type="call_evaluated", actor="agent", fingerprint=uuid4().hex)
    )

    with pytest.raises(DBAPIError, match=r"permission denied|must be owner"):
        async with app.begin() as connection:
            await connection.execute(text(statement))


def _insert_approval(status: str) -> TextClause:
    return text(
        "INSERT INTO approvals (id, tool, fingerprint, idempotency_key, arguments_redacted, "
        "hidden_fields, requested_by, status, created_at, expires_at) VALUES "
        "(:id, 't', 'f', :key, '{}', '[]', 'a', :status, now(), now())"
    ).bindparams(status=status)


async def _seed_in_status(owner: AsyncEngine, path: list[str], key: str | None = None) -> UUID:
    """Insert a pending approval and walk it through `path` (as the table owner)."""
    request_id = uuid4()
    async with owner.begin() as connection:
        await connection.execute(
            _insert_approval("pending"), {"id": request_id, "key": key or uuid4().hex}
        )
        for status in path:
            await connection.execute(
                text("UPDATE approvals SET status = :status WHERE id = :id"),
                {"status": status, "id": request_id},
            )
    return request_id


@pytest.mark.parametrize("status", ["approved", "consumed", "denied", "expired", "failed"])
async def test_approvals_can_only_be_created_pending(app: AsyncEngine, status: str) -> None:
    with pytest.raises(DBAPIError, match="must be created as pending"):
        async with app.begin() as connection:
            await connection.execute(_insert_approval(status), {"id": uuid4(), "key": uuid4().hex})


@pytest.mark.parametrize(
    ("path", "target"),
    [
        (["denied"], "approved"),  # a refusal cannot be reversed
        (["denied"], "pending"),
        (["expired"], "approved"),
        (["approved", "consumed"], "approved"),  # a spent approval cannot be spent again
        (["approved", "consumed"], "denied"),
        (["approved", "consumed", "failed"], "consumed"),
        (["approved", "consumed", "failed"], "approved"),
        (["approved"], "pending"),
        (["approved"], "failed"),  # it must be consumed before it can fail
        ([], "consumed"),  # pending cannot skip approval
        ([], "failed"),
    ],
)
async def test_illegal_approval_transitions_are_rejected(
    owner: AsyncEngine, app: AsyncEngine, path: list[str], target: str
) -> None:
    request_id = await _seed_in_status(owner, path)

    with pytest.raises(DBAPIError, match="illegal approval transition"):
        async with app.begin() as connection:
            await connection.execute(
                text("UPDATE approvals SET status = :status WHERE id = :id"),
                {"status": target, "id": request_id},
            )


async def test_a_terminal_approval_cannot_be_rewritten_in_place(
    owner: AsyncEngine, app: AsyncEngine
) -> None:
    request_id = await _seed_in_status(owner, ["denied"])

    with pytest.raises(DBAPIError, match="illegal approval transition"):
        async with app.begin() as connection:
            await connection.execute(
                text("UPDATE approvals SET decided_by = 'someone' WHERE id = :id"),
                {"id": request_id},
            )


@pytest.mark.parametrize(
    ("path", "target"),
    [
        ([], "approved"),
        ([], "denied"),
        ([], "expired"),
        (["approved"], "consumed"),
        (["approved"], "expired"),
        (["approved"], "denied"),  # the owner may revoke before it runs
        (["approved", "consumed"], "failed"),
    ],
)
async def test_every_transition_the_code_makes_is_allowed(
    owner: AsyncEngine, app: AsyncEngine, path: list[str], target: str
) -> None:
    request_id = await _seed_in_status(owner, path)

    async with app.begin() as connection:
        await connection.execute(
            text("UPDATE approvals SET status = :status WHERE id = :id"),
            {"status": target, "id": request_id},
        )


async def test_a_retried_key_may_have_a_dead_row_but_never_two_live_ones(
    owner: AsyncEngine, app: AsyncEngine
) -> None:
    key = uuid4().hex
    await _seed_in_status(owner, ["expired"], key)  # dead rows free the key and may pile up
    await _seed_in_status(owner, ["approved", "consumed", "failed"], key)
    async with app.begin() as connection:
        await connection.execute(_insert_approval("pending"), {"id": uuid4(), "key": key})

    with pytest.raises(DBAPIError, match="uq_approvals_tool_idempotency_key"):
        async with app.begin() as connection:
            await connection.execute(_insert_approval("pending"), {"id": uuid4(), "key": key})
