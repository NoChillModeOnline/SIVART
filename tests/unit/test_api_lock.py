"""The API takes one lock per database before anything starts, and fails closed without it."""

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from apps.api.main import API_LOCK_NAME, ApiAlreadyRunningError, ApiLockUnavailableError, create_app
from packages.core.advisory_lock import Release
from packages.core.settings import Settings
from packages.policy.memory import InMemoryApprovalStore, InMemoryAuditLog

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
URL = "postgresql+asyncpg://app:hunter2@127.0.0.1:1/none"  # pragma: allowlist secret


@pytest.fixture(autouse=True)
def _memory_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    def approvals(_database: AsyncEngine) -> InMemoryApprovalStore:
        return InMemoryApprovalStore()

    def audit(_database: AsyncEngine) -> InMemoryAuditLog:
        return InMemoryAuditLog()

    monkeypatch.setattr("apps.api.main.SqlApprovalStore", approvals)
    monkeypatch.setattr("apps.api.main.SqlAuditLog", audit)


def make_app(database_url: str | None = URL):
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=database_url,
        owner_api_token=TOKEN,
    )
    return create_app(settings, checks=[])


async def test_a_refused_lock_stops_the_api_before_it_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    names: list[str] = []

    async def refused(_engine: AsyncEngine, name: str) -> Release | None:
        names.append(name)
        return None

    monkeypatch.setattr("apps.api.main.acquire_advisory_lock", refused)
    app = make_app()

    with pytest.raises(ApiAlreadyRunningError, match=r"^api_already_running$"):
        async with app.router.lifespan_context(app):
            pytest.fail("the API must not start")

    assert names == [API_LOCK_NAME]


async def test_a_granted_lock_is_held_while_running_and_released_on_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []

    async def granted(_engine: AsyncEngine, _name: str) -> Release | None:
        events.append("acquired")

        async def release() -> None:
            events.append("released")

        return release

    monkeypatch.setattr("apps.api.main.acquire_advisory_lock", granted)
    app = make_app()

    async with app.router.lifespan_context(app):
        events.append("running")

    assert events == ["acquired", "running", "released"]


async def test_an_unreachable_database_fails_closed_without_leaking_the_url() -> None:
    app = make_app()  # nothing listens on port 1

    with pytest.raises(ApiLockUnavailableError) as refused:
        async with app.router.lifespan_context(app):
            pytest.fail("the API must not start without its lock")

    assert str(refused.value) == "api_lock_unavailable"
    assert "hunter2" not in repr(refused.value)
    assert refused.value.__cause__ is None
    assert refused.value.__suppress_context__


async def test_without_a_database_no_lock_is_taken(monkeypatch: pytest.MonkeyPatch) -> None:
    async def never(_engine: AsyncEngine, _name: str) -> Release | None:
        pytest.fail("no database, no lock")

    monkeypatch.setattr("apps.api.main.acquire_advisory_lock", never)
    app = make_app(None)

    async with app.router.lifespan_context(app):
        pass
