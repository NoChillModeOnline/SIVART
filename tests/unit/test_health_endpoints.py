import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest

from apps.api.main import create_app
from packages.core.health import ConnectivityError
from packages.core.settings import Settings


class StubCheck:
    def __init__(self, name: str, error: Exception | None = None, delay: float = 0.0) -> None:
        self.name = name
        self._error = error
        self._delay = delay
        self.closed = False

    async def check(self) -> None:
        await asyncio.sleep(self._delay)
        if self._error:
            raise self._error

    async def aclose(self) -> None:
        self.closed = True


async def client_for(*checks: StubCheck, limit: float = 1.0) -> httpx.AsyncClient:
    app = create_app(Settings(_env_file=None), checks=list(checks), check_timeout=limit)  # type: ignore[call-arg]
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.fixture
async def healthy_client() -> AsyncIterator[httpx.AsyncClient]:
    async with await client_for(StubCheck("postgres"), StubCheck("redis")) as client:
        yield client


async def test_live_returns_alive(healthy_client: httpx.AsyncClient) -> None:
    response = await healthy_client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "alive"}


async def test_ready_returns_200_when_all_checks_pass(healthy_client: httpx.AsyncClient) -> None:
    response = await healthy_client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"postgres": "ok", "redis": "ok"}}


async def test_ready_returns_503_when_a_check_fails() -> None:
    failing = StubCheck("redis", error=ConnectivityError("redis unreachable"))

    async with await client_for(StubCheck("postgres"), failing) as client:
        response = await client.get("/health/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "unavailable",
        "checks": {"postgres": "ok", "redis": "fail"},
    }


async def test_ready_does_not_leak_error_details() -> None:
    leaky = StubCheck("postgres", error=RuntimeError("password=hunter2 host=10.0.0.5"))

    async with await client_for(leaky) as client:
        response = await client.get("/health/ready")

    assert response.status_code == 503
    assert "hunter2" not in response.text
    assert "10.0.0.5" not in response.text


async def test_ready_treats_a_slow_check_as_failed() -> None:
    slow = StubCheck("postgres", delay=1.0)

    async with await client_for(slow, limit=0.05) as client:
        response = await client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["checks"] == {"postgres": "fail"}


async def test_app_closes_checks_on_shutdown() -> None:
    check = StubCheck("postgres")
    app = create_app(Settings(_env_file=None), checks=[check])  # type: ignore[call-arg]

    async with app.router.lifespan_context(app):
        assert check.closed is False

    assert check.closed is True
