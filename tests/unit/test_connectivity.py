from contextlib import asynccontextmanager
from typing import Any

import pytest

from packages.core.health import (
    ConnectivityError,
    PostgresCheck,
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


async def test_build_checks_without_urls_yields_failing_checks() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    checks = build_checks(settings)

    assert [c.name for c in checks] == ["postgres"]
    for check in checks:
        with pytest.raises(ConnectivityError, match="not configured"):
            await check.check()


async def test_build_checks_with_urls_builds_real_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost:5432/db")

    checks = build_checks(Settings(_env_file=None))  # type: ignore[call-arg]

    assert [type(c) for c in checks] == [PostgresCheck]
    for check in checks:  # lazy clients: nothing connected yet, but release them
        await check.aclose()
