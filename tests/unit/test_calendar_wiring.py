"""The API wires the calendar: listeners start when configured, nothing calls a provider at
startup, the fetch tool is allowlisted, and the callbacks stop on the way down."""

import socket
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from apps.api.calendar_runtime import CalendarFactories
from apps.api.main import create_app
from packages.calendar.auth.google import GOOGLE_CALLBACK_PATH
from packages.core.advisory_lock import Release
from packages.core.settings import OUTLOOK_CALLBACK_PATH, Settings
from packages.policy.memory import InMemoryApprovalStore, InMemoryAuditLog
from tests.calendar_rig import CLIENT_ID, FakeMsal

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
URL = "postgresql+asyncpg://app:pw@127.0.0.1:1/none"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {TOKEN}"}
FAILED_TEXT = b"Sign-in did not complete. Start again from SIVART."


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class Recorder:
    def __init__(self) -> None:
        self.built_msal = 0
        self.persisted = 0


def factories(recorder: Recorder, google_port: int) -> CalendarFactories:
    def msal(*_args: Any) -> Any:
        recorder.built_msal += 1
        return FakeMsal()

    def persistence(_location: str) -> Any:
        recorder.persisted += 1
        raise RuntimeError("no encryption on this host")

    return CalendarFactories(
        persistence=persistence, msal=msal, http=httpx.AsyncClient, google_port=google_port
    )


@pytest.fixture(autouse=True)
def _memory_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    def approvals(_database: AsyncEngine) -> InMemoryApprovalStore:
        return InMemoryApprovalStore()

    def audit(_database: AsyncEngine) -> InMemoryAuditLog:
        return InMemoryAuditLog()

    async def lock(_database: AsyncEngine, _name: str) -> Release:
        async def release() -> None:
            return None

        return release

    monkeypatch.setattr("apps.api.main.SqlApprovalStore", approvals)
    monkeypatch.setattr("apps.api.main.SqlAuditLog", audit)
    monkeypatch.setattr("apps.api.main.acquire_advisory_lock", lock)  # no database in these tests


def settings_for(outlook_port: int, tmp_path: Path, **extra: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": URL,
        "owner_api_token": TOKEN,
        "outlook_client_id": CLIENT_ID,
        "outlook_redirect_uri": f"http://127.0.0.1:{outlook_port}{OUTLOOK_CALLBACK_PATH}",
        "outlook_token_cache_dir": str(tmp_path / "tokens"),
        "google_calendar_client_id": "desktop-client",
        "google_calendar_client_secret": SecretStr("desktop-secret"),
        **extra,
    }
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


@asynccontextmanager
async def running(app: FastAPI) -> AsyncGenerator[httpx.AsyncClient]:
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


async def page(port: int, path: str) -> httpx.Response:
    async with httpx.AsyncClient(trust_env=False, timeout=5) as client:
        return await client.get(f"http://127.0.0.1:{port}{path}?code=c&state=unknown")


async def test_both_callbacks_listen_and_the_owner_routes_are_mounted(tmp_path: Path) -> None:
    outlook_port, google_port, recorder = free_port(), free_port(), Recorder()
    app = create_app(
        settings_for(outlook_port, tmp_path),
        checks=[],
        calendar_factories=factories(recorder, google_port),
    )

    async with running(app) as api:
        assert recorder.built_msal == 0  # nothing calls Microsoft at startup
        outlook = await page(outlook_port, OUTLOOK_CALLBACK_PATH)
        google = await page(google_port, GOOGLE_CALLBACK_PATH)
        providers = await api.get("/calendar/providers", headers=AUTH)

    assert (outlook.status_code, FAILED_TEXT in outlook.content) == (400, True)
    assert (google.status_code, FAILED_TEXT in google.content) == (400, True)
    body = providers.json()
    assert body["outlook"]["sign_in_available"]
    assert body["google"]["sign_in_available"]
    for port in (outlook_port, google_port):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as again:
            again.bind(("127.0.0.1", port))  # stopped and freed on shutdown


async def test_an_unconfigured_api_starts_no_listener(tmp_path: Path) -> None:
    recorder = Recorder()
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=URL,
        owner_api_token=TOKEN,
        outlook_token_cache_dir=str(tmp_path),  # never the real folder: it may hold saved ids
    )
    app = create_app(settings, checks=[], calendar_factories=factories(recorder, free_port()))

    async with running(app) as api:
        body = (await api.get("/calendar/providers", headers=AUTH)).json()

    assert not body["outlook"]["configured"]
    assert not body["google"]["configured"]
    assert (recorder.built_msal, recorder.persisted) == (0, 0)


async def test_a_taken_port_does_not_stop_the_api(tmp_path: Path) -> None:
    outlook_port = free_port()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as squatter:
        squatter.bind(("127.0.0.1", outlook_port))
        squatter.listen()
        app = create_app(
            settings_for(outlook_port, tmp_path),
            checks=[],
            calendar_factories=factories(Recorder(), free_port()),
        )
        async with running(app) as api:
            body = (await api.get("/calendar/providers", headers=AUTH)).json()
            started = await api.post(
                "/calendar/connections/outlook", headers=AUTH, json={"label": "W"}
            )

    assert body["outlook"]["listener"] == "port_unavailable"
    assert started.json() == {"detail": "sign_in_unavailable"}
