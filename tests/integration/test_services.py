"""Runs against the real docker compose services (`make services-up`). Skipped in CI."""

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from apps.api.main import create_app
from packages.core.health import build_checks
from packages.core.settings import Settings

pytestmark = pytest.mark.integration


@pytest.fixture
def settings() -> Settings:
    loaded = Settings()  # reads the git-ignored .env
    if loaded.database_url is None or loaded.redis_url is None:
        pytest.skip("DATABASE_URL / REDIS_URL not configured; run `make setup`")
    return loaded


async def test_real_postgres_and_redis_checks_pass(settings: Settings) -> None:
    for check in build_checks(settings):
        try:
            await check.check()
        finally:
            await check.aclose()


async def test_ready_endpoint_reports_both_services_ok(settings: Settings) -> None:
    app = create_app(settings)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"postgres": "ok", "redis": "ok"}}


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
