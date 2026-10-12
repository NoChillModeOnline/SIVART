from contextlib import asynccontextmanager
from typing import Any

import pytest

from packages.core.health import (
    ConnectivityError,
    PostgresCheck,
    RedisCheck,
    build_checks,
)
from packages.core.settings import Settings


class FakeConnection:
    def __init__(self, error: Exception | None) -> None:
        self._error = error
        self.statements: list[str] = []

    async def execute(self, statement: Any) -> None:
        if self._error:
            raise self._error
        self.statements.append(str(statement))


class FakeEngine:
    def __init__(self, error: Exception | None = None) -> None:
        self.connection = FakeConnection(error)
        self.disposed = False

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield self.connection

    async def dispose(self) -> None:
        self.disposed = True


class FakeRedis:
    def __init__(self, reply: bool | Exception) -> None:
        self._reply = reply
        self.closed = False

    async def ping(self) -> bool:
        if isinstance(self._reply, Exception):
            raise self._reply
        return self._reply

    async def aclose(self) -> None:
        self.closed = True


async def test_postgres_check_runs_a_trivial_query() -> None:
    engine = FakeEngine()

    await PostgresCheck(engine).check()

    assert engine.connection.statements == ["SELECT 1"]


async def test_postgres_check_wraps_driver_errors() -> None:
    check = PostgresCheck(FakeEngine(error=OSError("password=hunter2")))

    with pytest.raises(ConnectivityError) as info:
        await check.check()

    assert "hunter2" not in str(info.value)


async def test_postgres_check_disposes_engine_on_close() -> None:
    engine = FakeEngine()

    await PostgresCheck(engine).aclose()

    assert engine.disposed is True


async def test_redis_check_passes_on_pong() -> None:
    await RedisCheck(FakeRedis(True)).check()


async def test_redis_check_fails_on_falsy_reply() -> None:
    with pytest.raises(ConnectivityError):
        await RedisCheck(FakeRedis(False)).check()


async def test_redis_check_wraps_connection_errors() -> None:
    with pytest.raises(ConnectivityError):
        await RedisCheck(FakeRedis(ConnectionError("down"))).check()


async def test_redis_check_closes_client() -> None:
    client = FakeRedis(True)

    await RedisCheck(client).aclose()

    assert client.closed is True


async def test_build_checks_without_urls_yields_failing_checks() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    checks = build_checks(settings)

    assert [c.name for c in checks] == ["postgres", "redis"]
    for check in checks:
        with pytest.raises(ConnectivityError, match="not configured"):
            await check.check()


async def test_build_checks_with_urls_builds_real_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost:5432/db")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")

    checks = build_checks(Settings(_env_file=None))  # type: ignore[call-arg]

    assert [type(c) for c in checks] == [PostgresCheck, RedisCheck]
    for check in checks:  # lazy clients: nothing connected yet, but release them
        await check.aclose()
