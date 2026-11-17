"""The API starts Outlook sign-in when configured and stops it first on the way down.

A real uvicorn listener on a free loopback port, a stand-in for Microsoft, and the app's own
lifespan. Nothing reaches Microsoft or the owner's real token folder.
"""

import socket
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine

from apps.api import integrations
from apps.api.integrations import CallbackListener, OutlookFactories
from apps.api.main import create_app
from packages.core.settings import OUTLOOK_CALLBACK_PATH, Settings
from packages.integrations.outlook.auth import MsalClient, TokenCache
from packages.policy.memory import InMemoryApprovalStore, InMemoryAuditLog
from tests.outlook_rig import CLIENT_ID, FakeMsal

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
        self.events: list[str] = []
        self.fake = FakeMsal()
        self.built_msal = 0
        self.built_http = 0
        self.persisted = 0


class RecordingHttp(httpx.AsyncClient):
    recorder: Recorder

    async def aclose(self) -> None:
        self.recorder.events.append("http_closed")
        await super().aclose()


def factories(recorder: Recorder) -> OutlookFactories:
    def msal(client_id: str, authority: str, cache: TokenCache) -> MsalClient:
        recorder.built_msal += 1
        return recorder.fake

    def http() -> httpx.AsyncClient:
        recorder.built_http += 1
        client = RecordingHttp()
        client.recorder = recorder
        return client

    def persistence(location: str) -> Any:
        recorder.persisted += 1
        raise RuntimeError("no encryption on this host")

    return OutlookFactories(persistence=persistence, msal=msal, graph_http=http)


def _memory_approvals(_database: AsyncEngine) -> InMemoryApprovalStore:
    return InMemoryApprovalStore()


def _memory_audit(_database: AsyncEngine) -> InMemoryAuditLog:
    return InMemoryAuditLog()


@pytest.fixture(autouse=True)
def _memory_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    # The gate's stores are in memory; the calendar store stays SQL against an unreachable database,
    # which these tests never need to read.
    monkeypatch.setattr("apps.api.main.SqlApprovalStore", _memory_approvals)
    monkeypatch.setattr("apps.api.main.SqlAuditLog", _memory_audit)


def settings_for(port: int, tmp_path: Path, **extra: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": URL,
        "owner_api_token": TOKEN,
        "outlook_client_id": CLIENT_ID,
        "outlook_redirect_uri": f"http://127.0.0.1:{port}{OUTLOOK_CALLBACK_PATH}",
        "outlook_token_cache_dir": str(tmp_path / "cache"),
        **extra,
    }
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


@asynccontextmanager
async def running(app: FastAPI) -> AsyncGenerator[httpx.AsyncClient]:
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


async def callback(port: int) -> httpx.Response:
    async with httpx.AsyncClient(trust_env=False, timeout=5) as client:
        return await client.get(
            f"http://127.0.0.1:{port}{OUTLOOK_CALLBACK_PATH}", params={"state": "nope"}
        )


# --- configured: the listener runs for exactly as long as the app ---------------------------------


async def test_a_configured_api_serves_the_callback_while_it_runs_and_frees_the_port_after(
    tmp_path: Path,
) -> None:
    port, recorder = free_port(), Recorder()
    app = create_app(settings_for(port, tmp_path), checks=[], outlook_factories=factories(recorder))

    async with running(app) as api:
        page = await callback(port)
        started = await api.post(
            "/integrations/outlook/sign-in", headers=AUTH, json={"label": "Work"}
        )

    assert (page.status_code, FAILED_TEXT in page.content) == (400, True)
    assert started.status_code == 200
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as again:
        again.bind(("127.0.0.1", port))  # the listener is gone and the port is free
    assert recorder.persisted == 1  # the cache was built once, at startup, off the event loop


async def test_the_listener_stops_before_the_graph_client_closes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    port, recorder = free_port(), Recorder()
    real_stop = CallbackListener.stop

    async def recording_stop(self: CallbackListener) -> None:
        recorder.events.append("listener_stopped")
        await real_stop(self)

    monkeypatch.setattr(CallbackListener, "stop", recording_stop)
    app = create_app(settings_for(port, tmp_path), checks=[], outlook_factories=factories(recorder))

    async with running(app):
        pass

    assert recorder.events == ["listener_stopped", "http_closed"]


async def test_the_microsoft_client_is_not_built_until_a_sign_in_is_started(
    tmp_path: Path,
) -> None:
    port, recorder = free_port(), Recorder()
    app = create_app(settings_for(port, tmp_path), checks=[], outlook_factories=factories(recorder))

    async with running(app) as api:
        assert recorder.built_msal == 0  # starting the API makes no network call
        await api.post("/integrations/outlook/sign-in", headers=AUTH, json={"label": "Work"})
        assert recorder.built_msal == 1


# --- not configured, and things that go wrong -----------------------------------------------------


async def test_an_unconfigured_api_runs_no_listener_and_builds_nothing(tmp_path: Path) -> None:
    recorder = Recorder()
    settings = Settings(_env_file=None, database_url=URL, owner_api_token=TOKEN)  # type: ignore[call-arg]
    app = create_app(settings, checks=[], outlook_factories=factories(recorder))

    async with running(app) as api:
        response = await api.post(
            "/integrations/outlook/sign-in", headers=AUTH, json={"label": "Work"}
        )

    assert response.json() == {"detail": "outlook_not_configured"}
    assert (recorder.built_msal, recorder.built_http, recorder.persisted) == (0, 0, 0)


async def test_a_taken_port_does_not_stop_the_api_and_sign_in_says_it_is_unavailable(
    tmp_path: Path,
) -> None:
    port, recorder = free_port(), Recorder()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as squatter:
        squatter.bind(("127.0.0.1", port))
        squatter.listen()
        app = create_app(
            settings_for(port, tmp_path), checks=[], outlook_factories=factories(recorder)
        )

        async with running(app) as api:
            health = await api.get("/health/live")
            started = await api.post(
                "/integrations/outlook/sign-in", headers=AUTH, json={"label": "Work"}
            )

    assert health.status_code == 200
    assert started.json() == {"detail": "sign_in_unavailable"}


async def test_a_listener_that_cannot_start_never_breaks_startup_and_leaks_no_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def explode(self: CallbackListener) -> Any:
        raise RuntimeError("secret detail at /home/someone/path")

    monkeypatch.setattr(integrations.CallbackListener, "start", explode)
    port, recorder = free_port(), Recorder()
    app = create_app(settings_for(port, tmp_path), checks=[], outlook_factories=factories(recorder))

    async with running(app) as api:
        started = await api.post(
            "/integrations/outlook/sign-in", headers=AUTH, json={"label": "Work"}
        )

    out, err = capsys.readouterr()
    assert started.json() == {"detail": "sign_in_unavailable"}
    assert "outlook.listener_start_failed" in out + err
    assert "secret detail" not in out + err
    assert "/home/someone" not in out + err


async def test_a_cache_folder_inside_the_repo_is_refused_and_the_cache_stays_in_memory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inside_repo = Path.cwd() / "should-never-be-created"
    port, recorder = free_port(), Recorder()
    app = create_app(
        settings_for(port, tmp_path, outlook_token_cache_dir=str(inside_repo)),
        checks=[],
        outlook_factories=factories(recorder),
    )

    async with running(app):
        pass

    out, err = capsys.readouterr()
    assert "outlook.cache_location_refused" in out + err
    assert not inside_repo.exists()  # nothing was written there
    assert recorder.persisted == 0  # and no persistence was even attempted


# --- routes: always mounted with the database, guarded like the rest ------------------------------


async def test_the_routes_need_the_owners_credentials(tmp_path: Path) -> None:
    app = create_app(
        settings_for(free_port(), tmp_path), checks=[], outlook_factories=factories(Recorder())
    )

    async with running(app) as api:
        status = await api.get("/integrations/outlook")
        start = await api.post("/integrations/outlook/sign-in", json={"label": "Work"})

    assert (status.status_code, start.status_code) == (401, 401)


async def test_without_a_database_there_are_no_outlook_routes() -> None:
    settings = Settings(_env_file=None, owner_api_token=TOKEN)  # type: ignore[call-arg]
    app = create_app(settings, checks=[])

    async with running(app) as api:
        response = await api.get("/integrations/outlook", headers=AUTH)

    assert response.status_code == 404


async def test_the_demo_route_follows_the_owners_setting(tmp_path: Path) -> None:
    body = {"label": "Try it", "idempotency_key": "k"}
    off = create_app(settings_for(free_port(), tmp_path), checks=[])
    on = create_app(
        settings_for(free_port(), tmp_path, demo_calendar_enabled=True),
        checks=[],
    )

    async with running(off) as api:
        refused = await api.post("/integrations/calendar/demo-accounts", headers=AUTH, json=body)
    async with running(on) as api:
        allowed = await api.post("/integrations/calendar/demo-accounts", headers=AUTH, json=body)

    assert refused.status_code == 403
    assert refused.json() == {"detail": "demo_accounts_disabled"}
    assert allowed.status_code != 403  # past the switch (the unreachable test database answers 503)
