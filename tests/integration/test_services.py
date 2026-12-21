"""Runs against real Postgres: `make services-up` locally, service containers in CI."""

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from apps.api.main import create_app
from packages.core.health import build_checks
from packages.core.settings import Settings

pytestmark = pytest.mark.integration


@pytest.fixture
def settings(integration_settings: Settings) -> Settings:
    return integration_settings


async def test_real_postgres_check_passes(settings: Settings) -> None:
    for check in build_checks(settings):
        try:
            await check.check()
        finally:
            await check.aclose()


async def test_ready_endpoint_reports_postgres_ok(
    settings: Settings, migrated_database_url: str
) -> None:
    # A throwaway database: the API holds a per-database lock, so this must not collide with a
    # development API that is running on the real one.
    app = create_app(settings.model_copy(update={"database_url": SecretStr(migrated_database_url)}))

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"postgres": "ok"}}


async def test_pgvector_extension_is_installed(settings: Settings) -> None:
    assert settings.database_url is not None
    engine = create_async_engine(settings.database_url.get_secret_value())
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            )
            assert result.scalar_one_or_none() is not None
    finally:
        await engine.dispose()
