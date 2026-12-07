"""Whole-app checks that the shared limits and cookie rules hold on every owner route."""

from typing import Any

import httpx
import pytest

from apps.api import main
from apps.api.auth import AUTH_FAILURE_LIMIT
from apps.api.main import create_app
from packages.core.settings import Settings

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
GOOD = {"Authorization": f"Bearer {TOKEN}"}
BAD = {"Authorization": "Bearer not-the-token"}
URL = "postgresql+asyncpg://app:pw@localhost:5432/none"  # pragma: allowlist secret
AUDIO = {"Content-Type": "audio/webm"}


def make_app() -> Any:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=URL,
        owner_api_token=TOKEN,
        voice_stt_model="base.en",  # never loaded: every request here is refused first
        voice_tts_url="http://127.0.0.1:4123",
    )
    return create_app(settings, checks=[])


def client_for(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost")


@pytest.mark.parametrize(
    ("method", "path", "extra", "base"),
    [
        ("GET", "/approvals", {}, {}),
        ("POST", "/actions", {"json": {}}, {}),
        ("POST", "/voice/transcribe", {"content": b"x"}, AUDIO),
        ("POST", "/voice/speak", {"json": {"text": "hi"}}, {}),
    ],
)
async def test_bad_tokens_lock_the_client_out_of_every_owner_route(
    method: str, path: str, extra: dict[str, Any], base: dict[str, str]
) -> None:
    async with client_for(make_app()) as client:
        for _ in range(AUTH_FAILURE_LIMIT):
            sent = await client.request(method, path, headers={**base, **BAD}, **extra)
            assert sent.status_code == 401
        locked = await client.request(method, path, headers={**base, **GOOD}, **extra)
    assert locked.status_code == 429
    assert "retry-after" in locked.headers


async def test_the_lockout_is_shared_between_routes() -> None:
    async with client_for(make_app()) as client:
        for _ in range(AUTH_FAILURE_LIMIT):
            await client.get("/approvals", headers=BAD)
        speak = await client.post("/voice/speak", json={"text": "hi"}, headers=GOOD)
    assert speak.status_code == 429


async def test_cookie_requests_to_the_voice_routes_need_the_csrf_header() -> None:
    async with client_for(make_app()) as client:
        assert (await client.post("/session", headers=GOOD)).status_code == 200
        transcribe = await client.post("/voice/transcribe", content=b"x", headers=AUDIO)
        speak = await client.post("/voice/speak", json={"text": "hi"})
    assert transcribe.status_code == 403
    assert speak.status_code == 403


async def test_the_speech_client_ignores_proxy_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, Any]] = []

    class Recording(httpx.AsyncClient):
        def __init__(self, **options: Any) -> None:
            seen.append(options)
            super().__init__(**options)

    monkeypatch.setattr(main.httpx, "AsyncClient", Recording)
    make_app()
    # Every client (speech, local model lookup) stays on this machine: none reads proxy settings.
    assert seen
    assert all(o["trust_env"] is False for o in seen)
