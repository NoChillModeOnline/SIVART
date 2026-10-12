from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol, cast

from redis.asyncio import Redis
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


class SupportsPing(Protocol):
    async def ping(self) -> Any: ...

    async def aclose(self) -> None: ...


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


class RedisCheck:
    name = "redis"

    def __init__(self, client: SupportsPing) -> None:
        self._client = client

    async def check(self) -> None:
        try:
            replied = await self._client.ping()
        except Exception as exc:  # boundary: any client error means "not ready"
            raise ConnectivityError("redis unreachable") from exc
        if not replied:
            raise ConnectivityError("redis did not answer ping")

    async def aclose(self) -> None:
        await self._client.aclose()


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

    redis: HealthCheck
    if settings.redis_url is None:
        redis = MisconfiguredCheck("redis")
    else:
        # redis-py's overloaded sync/async typing does not match SupportsPing structurally.
        client = Redis.from_url(settings.redis_url.get_secret_value())  # pyright: ignore[reportUnknownMemberType]
        redis = RedisCheck(cast("SupportsPing", client))

    return [postgres, redis]
