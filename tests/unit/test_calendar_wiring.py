"""The owner API wires calendar.sync: allowlisted and runnable, and never proposable."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from apps.api.main import create_app
from packages.core.settings import Settings
from packages.integrations.outlook.fake import FakeCalendarProvider
from packages.integrations.outlook.graph import GraphCalendarProvider
from packages.integrations.outlook.models import CalendarAccount
from packages.integrations.outlook.resolve import default_resolver
from packages.policy.memory import InMemoryApprovalStore, InMemoryAuditLog

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
URL = "postgresql+asyncpg://app:pw@127.0.0.1:1/none"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _memory_approvals(_database: AsyncEngine) -> InMemoryApprovalStore:
    return InMemoryApprovalStore()


def _memory_audit(_database: AsyncEngine) -> InMemoryAuditLog:
    return InMemoryAuditLog()


def _account(provider: str) -> CalendarAccount:
    return CalendarAccount.model_validate(
        {
            "id": uuid4(),
            "provider": provider,
            "label": "Work",
            "tenant_kind": "work",
            "status": "connected",
        }
    )


async def test_the_owner_api_allows_the_sync_and_runs_it_instead_of_denying_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The gate's own stores are swapped for in-memory ones so the request can reach the tool; the
    # calendar store stays SQL and its database is unreachable, so the run ends inconclusive. What
    # matters is that the policy engine allowlisted the tool and the executor had a handler: a
    # missing allowlist entry would answer 403 external_read_not_allowlisted, and a missing
    # handler would fail differently.
    monkeypatch.setattr("apps.api.main.SqlApprovalStore", _memory_approvals)
    monkeypatch.setattr("apps.api.main.SqlAuditLog", _memory_audit)
    app = create_app(
        Settings(_env_file=None, database_url=URL, owner_api_token=TOKEN),  # type: ignore[call-arg]
        checks=[],
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        allowed = await client.post(
            "/actions",
            headers=AUTH,
            json={
                "tool": "calendar.sync",
                "arguments": {"account_id": str(uuid4())},
                "idempotency_key": "wiring-1",
            },
        )
        keyless = await client.post(
            "/actions",
            headers=AUTH,
            json={"tool": "calendar.sync", "arguments": {"account_id": str(uuid4())}},
        )

    assert allowed.status_code == 502
    assert allowed.json() == {
        "status": "failed",
        "reason": "SyncInconclusiveError",
        "request_id": None,
        "output": None,
    }
    assert keyless.status_code == 403
    assert keyless.json()["reason"] == "missing_idempotency_key"


NOW = datetime(2026, 11, 16, tzinfo=UTC)


def test_a_demo_account_gets_the_demo_provider() -> None:
    resolve = default_resolver(lambda: NOW)

    assert isinstance(resolve(_account("fake")), FakeCalendarProvider)


def test_an_outlook_account_has_no_provider_while_sign_in_is_not_configured() -> None:
    resolve = default_resolver(lambda: NOW)  # no Outlook provider given: not configured

    assert resolve(_account("outlook")) is None  # never sample data for a real account


def test_an_outlook_account_gets_the_graph_provider_once_it_is_configured() -> None:
    graph = GraphCalendarProvider(httpx.AsyncClient(), _NoTokens(), clock=lambda: NOW)
    resolve = default_resolver(lambda: NOW, outlook=graph)

    assert resolve(_account("outlook")) is graph
    assert isinstance(resolve(_account("fake")), FakeCalendarProvider)  # demo is unaffected


class _NoTokens:
    async def access_token(self, account_id: UUID) -> str:
        raise AssertionError("not used")
