"""A work-order approval whose link write was lost is still refused by the generic execute route.

Runs against real Postgres through `create_app`, so it covers the wiring in `apps/api/main.py`
(`work_order_approval_check`) and the SQL `has_step`, not only the helper with the in-memory store.
"""

from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from apps.api.main import create_app
from packages.core.settings import Settings
from packages.orchestrator.models import WorkOrder, WorkOrderStatus
from packages.orchestrator.sql import SqlWorkOrderStore

pytestmark = pytest.mark.integration

OWNER = "travis"
TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {TOKEN}"}

FIND_APPROVAL = text(
    "SELECT a.id FROM approvals a "
    "JOIN work_order_steps s ON s.tool = a.tool AND s.idempotency_key = a.idempotency_key "
    "JOIN work_orders w ON w.id = s.work_order_id WHERE w.params->>'title' = :title"
)
FIND_ORDER = text(
    "SELECT status, approval_request_id FROM work_orders WHERE params->>'title' = :title"
)
COUNT_TASKS = text("SELECT count(*) FROM fake_tasks WHERE title = :title")


async def test_generic_execute_refuses_an_approval_whose_link_was_never_written(
    migrated_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = SqlWorkOrderStore.transition

    async def die_before_the_link(
        self: SqlWorkOrderStore, work_order_id: UUID, **kwargs: Any
    ) -> WorkOrder | None:
        if kwargs["to"] is WorkOrderStatus.AWAITING_APPROVAL:
            raise RuntimeError("process died after gate.submit, before the link was written")
        return await real(self, work_order_id, **kwargs)

    monkeypatch.setattr(SqlWorkOrderStore, "transition", die_before_the_link)
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=migrated_database_url,
        owner_api_token=TOKEN,
        owner_id=OWNER,
        encryption_master_key=Fernet.generate_key().decode(),
    )
    app = create_app(settings, checks=[])
    title = f"unlinked {uuid4().hex[:8]}"
    database = create_async_engine(migrated_database_url)

    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                with pytest.raises(RuntimeError):
                    await client.post("/signals", headers=AUTH, json={"text": f"add task: {title}"})
                async with database.connect() as connection:
                    found = await connection.execute(FIND_APPROVAL, {"title": title})
                    request_id = found.scalar_one()
                approved = await client.post(f"/approvals/{request_id}/approve", headers=AUTH)
                refused = await client.post(f"/approvals/{request_id}/execute", headers=AUTH)
        async with database.connect() as connection:
            tasks = (await connection.execute(COUNT_TASKS, {"title": title})).scalar_one()
            order = (await connection.execute(FIND_ORDER, {"title": title})).one()
    finally:
        await database.dispose()

    assert approved.status_code == 200
    assert (refused.status_code, refused.json()["reason"]) == (409, "work_order_approval")
    assert tasks == 0  # nothing ran outside the work-order flow
    assert tuple(order) == ("planned", None)  # the order never got its link
