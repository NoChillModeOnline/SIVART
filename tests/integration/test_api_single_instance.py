"""One API process per database: a second one refuses to start (Postgres advisory lock)."""

import pytest
from cryptography.fernet import Fernet
from sqlalchemy.ext.asyncio import create_async_engine

from apps.api.main import API_LOCK_NAME, ApiAlreadyRunningError, create_app
from packages.core.advisory_lock import acquire_advisory_lock
from packages.core.settings import Settings

pytestmark = pytest.mark.integration

TOKEN = "t" * 40


def app_settings(url: str) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=url,
        owner_api_token=TOKEN,
        owner_id="travis",
        encryption_master_key=Fernet.generate_key().decode(),
    )


async def test_a_second_holder_of_the_same_lock_is_refused_until_the_first_lets_go(
    migrated_database_url: str,
) -> None:
    engine = create_async_engine(migrated_database_url)
    try:
        release = await acquire_advisory_lock(engine, "test-lock-a")
        assert release is not None
        assert await acquire_advisory_lock(engine, "test-lock-a") is None
        other = await acquire_advisory_lock(engine, "test-lock-b")  # a different name is free
        assert other is not None
        await other()

        await release()
        again = await acquire_advisory_lock(engine, "test-lock-a")
        assert again is not None
        await again()
    finally:
        await engine.dispose()


async def test_a_second_api_refuses_to_start_while_the_first_runs(
    migrated_database_url: str,
) -> None:
    first = create_app(app_settings(migrated_database_url), checks=[])
    second = create_app(app_settings(migrated_database_url), checks=[])

    async with first.router.lifespan_context(first):
        with pytest.raises(ApiAlreadyRunningError) as refused:
            async with second.router.lifespan_context(second):
                pytest.fail("a second API process must not start")

    assert str(refused.value) == "api_already_running"
    assert migrated_database_url not in repr(refused.value)


async def test_the_lock_is_released_when_the_api_stops(migrated_database_url: str) -> None:
    for _ in range(2):  # a restart on the same database works
        app = create_app(app_settings(migrated_database_url), checks=[])
        async with app.router.lifespan_context(app):
            pass


async def test_a_held_lock_blocks_the_api_and_the_name_is_the_documented_one(
    migrated_database_url: str,
) -> None:
    engine = create_async_engine(migrated_database_url)
    try:
        release = await acquire_advisory_lock(engine, API_LOCK_NAME)
        assert release is not None
        app = create_app(app_settings(migrated_database_url), checks=[])
        with pytest.raises(ApiAlreadyRunningError):
            async with app.router.lifespan_context(app):
                pytest.fail("the API must not start while the lock is held")
        await release()
    finally:
        await engine.dispose()
