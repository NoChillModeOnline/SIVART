"""/propose is mounted only when both the Anthropic key and the owner token are configured."""

import httpx
import pytest

from apps.api.main import DEFAULT_PROPOSER_MODEL, choose_proposer, create_app
from packages.core.settings import Settings
from packages.models.ollama import OllamaProposer
from packages.tools.notes import NOTES_CREATE
from packages.tools.registry import ToolRegistry

OWNER_TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
API_KEY = "sk-ant-synthetic-test-value"  # pragma: allowlist secret


def _settings(monkeypatch: pytest.MonkeyPatch, **env: str) -> Settings:
    for name in ("ANTHROPIC_API_KEY", "OWNER_API_TOKEN", "PLANNER_MODEL", "OLLAMA_MODEL"):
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


def test_the_default_model_is_sonnet() -> None:
    assert DEFAULT_PROPOSER_MODEL == "claude-sonnet-5-5"
