"""Postgres-backed policy persistence. Needs `make services-up`; uses a throwaway database."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from packages.policy.engine import PolicyEngine
from packages.policy.gate import ActionGate, GateKind
from packages.policy.models import AuditEvent
from packages.policy.sql import SqlApprovalStore, SqlAuditLog
from packages.tools.calls import ToolCall
from packages.tools.registry import ToolRegistry

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
async def engine(migrated_database_url: str) -> AsyncIterator[AsyncEngine]:
    created = create_async_engine(migrated_database_url)
    async with created.begin() as connection:
        await connection.execute(text("TRUNCATE approvals, run_proposals"))
    yield created
    await created.dispose()


def sample_event(**overrides: object) -> AuditEvent:
    fields: dict[str, object] = {
        "at": NOW,
        "event_type": "call_evaluated",
        "actor": "agent",
        "tool": "email.send",
        "fingerprint": uuid4().hex,
        "request_id": uuid4(),
        "decision": "require_approval",
        "reason": "external_effect_requires_approval",
    }
    return AuditEvent.model_validate({**fields, **overrides})


async def test_audit_events_round_trip(engine: AsyncEngine) -> None:
    event = sample_event()

    await SqlAuditLog(engine).append(event)

    async with engine.connect() as connection:
        row = (
            await connection.execute(
                text(
                    "SELECT at, event_type, actor, tool, fingerprint, request_id, decision, reason "
                    "FROM audit_log WHERE fingerprint = :fp"
                ),
                {"fp": event.fingerprint},
            )
        ).one()
    assert tuple(row) == (
        event.at,
        event.event_type,
        event.actor,
        event.tool,
        event.fingerprint,
        event.request_id,
        event.decision,
        event.reason,
    )


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_log SET actor = 'tampered'",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
    ],
)
async def test_audit_log_is_append_only(engine: AsyncEngine, statement: str) -> None:
    await SqlAuditLog(engine).append(sample_event())

    with pytest.raises(DBAPIError, match="append-only"):
        async with engine.begin() as connection:
            await connection.execute(text(statement))


async def test_database_rejects_unknown_approval_statuses(engine: AsyncEngine) -> None:
    insert = text(
        "INSERT INTO approvals (id, tool, fingerprint, idempotency_key, arguments_redacted, "
        "hidden_fields, requested_by, status, created_at, expires_at) VALUES "
        "(:id, 't', 'f', 'k', '{}', '[]', 'a', 'bogus', now(), now())"
    )

    with pytest.raises(DBAPIError):
        async with engine.begin() as connection:
            await connection.execute(insert, {"id": uuid4()})


async def test_full_gate_flow_on_postgres(engine: AsyncEngine, registry: ToolRegistry) -> None:
    gate = ActionGate(
        engine=PolicyEngine(registry),
        approvals=SqlApprovalStore(engine),
        audit=SqlAuditLog(engine),
        owner_id="travis",
        ttl=timedelta(minutes=15),
    )
    call = ToolCall(
        tool="email.send",
        arguments={"to": "a@b.c", "subject": uuid4().hex},
        idempotency_key=uuid4().hex,
    )

    pending = await gate.submit(call, requested_by="agent")
    assert pending.request is not None
    await gate.decide(pending.request.id, approver="travis", approve=True)
    first = await gate.authorize_approved(pending.request.id, call)
    second = await gate.authorize_approved(pending.request.id, call)

    assert pending.kind is GateKind.PENDING
    assert first.kind is GateKind.AUTHORIZED
    assert (second.kind, second.reason) == (GateKind.DENIED, "not_approved")
    async with engine.connect() as connection:
        rows = await connection.execute(
            text("SELECT event_type FROM audit_log WHERE fingerprint = :fp ORDER BY id"),
            {"fp": pending.request.fingerprint},
        )
    event_types = [row[0] for row in rows]
    assert event_types[:4] == [
        "call_evaluated",
        "approval_requested",
        "approval_granted",
        "approval_consumed",
    ]
    assert event_types[-1] == "approval_rejected"


def test_models_match_migrations(migrated_database_url: str) -> None:
    config = Config(str(REPO_ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", migrated_database_url.replace("%", "%%"))

    command.check(config)  # raises if the table definitions drift from the migrations
