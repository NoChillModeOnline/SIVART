"""/propose is mounted only when both the Anthropic key and the owner token are configured."""

from typing import Any

import httpx
import pytest
import structlog.testing
from anthropic import AsyncAnthropic

from apps.api import main
from apps.api.main import DEFAULT_PROPOSER_MODEL, choose_proposer, create_app
from packages.core.settings import Settings
from packages.models import ollama as ollama_module
from packages.models.ollama import OllamaProposer
from packages.models.proposer import AnthropicProposer
from packages.tools.notes import NOTES_CREATE
from packages.tools.registry import ToolRegistry

OWNER_TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
API_KEY = "sk-ant-synthetic-test-value"  # pragma: allowlist secret


def _settings(monkeypatch: pytest.MonkeyPatch, **env: str) -> Settings:
    names = ("ANTHROPIC_API_KEY", "OWNER_API_TOKEN", "PLANNER_MODEL", "OLLAMA_MODEL")
    for name in (*names, "OLLAMA_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return Settings(_env_file=None)  # type: ignore[call-arg]


async def _status(settings: Settings) -> int:
    app = create_app(settings, checks=[])
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        return (await client.post("/propose", json={"request": "hi"})).status_code


async def test_mounted_and_owner_guarded_when_fully_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(monkeypatch, ANTHROPIC_API_KEY=API_KEY, OWNER_API_TOKEN=OWNER_TOKEN)

    assert await _status(settings) == 401  # present, and closed to unauthenticated callers


async def test_absent_without_any_model_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(monkeypatch, OWNER_API_TOKEN=OWNER_TOKEN)

    assert await _status(settings) == 404


async def test_absent_without_an_owner_token(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(monkeypatch, ANTHROPIC_API_KEY=API_KEY, OLLAMA_MODEL="qwen3.5:latest")

    assert await _status(settings) == 404


async def test_a_local_model_needs_no_anthropic_key(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(monkeypatch, OLLAMA_MODEL="qwen3.5:latest", OWNER_API_TOKEN=OWNER_TOKEN)

    assert await _status(settings) == 401


def test_a_local_model_wins_over_the_hosted_one(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(
        monkeypatch,
        OLLAMA_MODEL="qwen3.5:latest",
        ANTHROPIC_API_KEY=API_KEY,
        OWNER_API_TOKEN=OWNER_TOKEN,
    )

    chosen = choose_proposer(settings, ToolRegistry([NOTES_CREATE]))

    assert chosen is not None
    assert isinstance(chosen[0], OllamaProposer)


def _unreachable_local_model(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """A configured backend that fails fast (port 9 refuses), so requests cost nothing."""
    return _settings(
        monkeypatch,
        OLLAMA_MODEL="qwen3.5:latest",
        OLLAMA_BASE_URL="http://127.0.0.1:9",
        OWNER_API_TOKEN=OWNER_TOKEN,
    )


async def test_propose_is_rate_limited_to_ten_a_minute(monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(_unreachable_local_model(monkeypatch), checks=[])
    headers = {"Authorization": f"Bearer {OWNER_TOKEN}"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        statuses = [
            (await client.post("/propose", json={"request": "hi"}, headers=headers)).status_code
            for _ in range(11)
        ]

    assert statuses == [502] * 10 + [429]


async def test_bad_tokens_lock_the_client_out_after_five(monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(_unreachable_local_model(monkeypatch), checks=[])
    bad = {"Authorization": "Bearer wrong"}
    good = {"Authorization": f"Bearer {OWNER_TOKEN}"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        failed = [
            (await client.post("/propose", json={"request": "x"}, headers=bad)).status_code
            for _ in range(5)
        ]
        locked = await client.post("/propose", json={"request": "x"}, headers=good)

    assert failed == [401] * 5
    assert locked.status_code == 429


def test_the_default_model_is_sonnet() -> None:
    assert DEFAULT_PROPOSER_MODEL == "claude-sonnet-5-5"


# --- local-only clients and the hosted client's limits --------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("http://127.0.0.1:11434", "http://127.0.0.1:11434"),
        (" http://localhost:11434/ ", "http://localhost:11434"),
        ("http://[::1]:11434", "http://[::1]:11434"),
        ("https://127.0.0.1:11434", None),
        ("http://example.com:11434", None),
        ("http://127.0.0.1.evil.com:11434", None),
        ("http://user@127.0.0.1:11434", None),
        ("http://127.0.0.1@evil.com:11434", None),
        ("http://127.0.0.1", None),  # no port
        ("ftp://127.0.0.1:11434", None),
        ("not a url", None),
    ],
)
def test_ollama_must_be_a_loopback_http_address(
    monkeypatch: pytest.MonkeyPatch, value: str, expected: str | None
) -> None:
    assert _settings(monkeypatch, OLLAMA_BASE_URL=value).ollama_base_url_checked == expected


def test_a_remote_ollama_address_counts_as_no_ollama(monkeypatch: pytest.MonkeyPatch) -> None:
    remote = "http://evil.example:11434"
    registry = ToolRegistry([NOTES_CREATE])
    only_ollama = _settings(monkeypatch, OLLAMA_MODEL="qwen3.5:latest", OLLAMA_BASE_URL=remote)
    with structlog.testing.capture_logs() as logs:
        assert choose_proposer(only_ollama, registry) is None
    assert [entry["event"] for entry in logs] == ["ollama.base_url_not_loopback"]
    assert "evil.example" not in repr(logs)  # a reason code, never the address

    with_key = _settings(
        monkeypatch,
        OLLAMA_MODEL="qwen3.5:latest",
        OLLAMA_BASE_URL=remote,
        ANTHROPIC_API_KEY=API_KEY,
    )
    chosen = choose_proposer(with_key, registry)
    assert chosen is not None
    assert isinstance(chosen[0], AnthropicProposer)


def test_local_and_hosted_clients_are_built_with_safe_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    http_options: list[dict[str, Any]] = []
    hosted_options: list[dict[str, Any]] = []

    class RecordingHttpClient(httpx.AsyncClient):
        def __init__(self, **options: Any) -> None:
            http_options.append(options)
            super().__init__(**options)

    class RecordingAnthropic(AsyncAnthropic):
        def __init__(self, **options: Any) -> None:
            hosted_options.append(options)
            super().__init__(**options)

    monkeypatch.setattr(ollama_module.httpx, "AsyncClient", RecordingHttpClient)
    monkeypatch.setattr(main, "AsyncAnthropic", RecordingAnthropic)
    registry = ToolRegistry([NOTES_CREATE])

    choose_proposer(_settings(monkeypatch, OLLAMA_MODEL="qwen3.5:latest"), registry)
    choose_proposer(_settings(monkeypatch, ANTHROPIC_API_KEY=API_KEY), registry)

    assert [o["trust_env"] for o in http_options] == [False]  # a system proxy must not see prompts
    assert hosted_options[0]["timeout"] == main.ANTHROPIC_TIMEOUT_SECONDS
    assert hosted_options[0]["max_retries"] == 1
