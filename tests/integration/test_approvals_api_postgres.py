"""The real app factory serving approvals from Postgres. Uses the throwaway database."""

from uuid import uuid4

import httpx
import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from apps.api.main import create_app
from packages.core.settings import Settings
from packages.policy.engine import PolicyEngine
from packages.policy.gate import ActionGate
from packages.policy.sql import SqlApprovalStore, SqlAuditLog
from packages.tools.calls import ToolCall
from packages.tools.registry import ToolRegistry

pytestmark = pytest.mark.integration

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {TOKEN}"}


async def test_owner_can_list_and_approve_through_the_real_app(
    migrated_database_url: str, registry: ToolRegistry
) -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=migrated_database_url,
        owner_api_token=TOKEN,
        owner_id="travis",
    )
    seeding_engine = create_async_engine(migrated_database_url)
    seeding_gate = ActionGate(
        engine=PolicyEngine(registry),
        approvals=SqlApprovalStore(seeding_engine),
        audit=SqlAuditLog(seeding_engine),
        owner_id="travis",
    )
    call = ToolCall(
        tool="email.send",
        arguments={"to": "a@b.c", "subject": uuid4().hex},
        idempotency_key=uuid4().hex,
    )
    pending = await seeding_gate.submit(call, requested_by="agent")
    assert pending.request is not None
    request_id = str(pending.request.id)
    app = create_app(settings, checks=[])

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            unauthenticated = await client.get("/approvals")
            listed = await client.get("/approvals", headers=AUTH, params={"status": "pending"})
            approved = await client.post(f"/approvals/{request_id}/approve", headers=AUTH)

    stored = await SqlApprovalStore(seeding_engine).get(pending.request.id)
    await seeding_engine.dispose()
    assert unauthenticated.status_code == 401
    assert request_id in [item["id"] for item in listed.json()]
    assert approved.status_code == 200
    assert stored is not None
    assert stored.status.value == "approved"
    assert stored.decided_by == "travis"
