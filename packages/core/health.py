from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from packages.core.settings import Settings


class ConnectivityError(RuntimeError):
    """A backing service is unreachable. Messages must never contain credentials."""


class HealthCheck(Protocol):
    name: str

    async def check(self) -> None: ...

    async def aclose(self) -> None: ...


class SupportsConnect(Protocol):
    def connect(self) -> AbstractAsyncContextManager[Any]: ...

    async def dispose(self) -> None: ...


class PostgresCheck:
    name = "postgres"

    def __init__(self, engine: SupportsConnect) -> None:
        self._engine = engine

    async def check(self) -> None:
        try:
            async with self._engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
        except Exception as exc:  # boundary: any driver error means "not ready"
            raise ConnectivityError("postgres unreachable") from exc

    async def aclose(self) -> None:
        await self._engine.dispose()


class MisconfiguredCheck:
    """Placeholder for a service whose connection setting is missing: always not ready."""

    def __init__(self, name: str) -> None:
        self.name = name

    async def check(self) -> None:
        raise ConnectivityError(f"{self.name} is not configured")

    async def aclose(self) -> None:
        return None


def build_checks(settings: Settings) -> list[HealthCheck]:
    """Build lazy readiness checks (nothing connects until check() is called)."""
    postgres: HealthCheck
    if settings.database_url is None:
        postgres = MisconfiguredCheck("postgres")
    else:
        postgres = PostgresCheck(
            create_async_engine(settings.database_url.get_secret_value(), pool_pre_ping=True)
        )

    return [postgres]
