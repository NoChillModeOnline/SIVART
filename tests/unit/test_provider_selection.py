"""Provider choice: cached status checks (finding 11) and no client when no model is set (12)."""

from pathlib import Path

import httpx
import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from packages.core.settings import Settings
from packages.runs import wiring
from packages.runs.wiring import build_run_runtime
from packages.runtime.nomodel import NoModelProvider
from packages.runtime.router import Selection, cache_selection

URL = "postgresql+asyncpg://app:pw@127.0.0.1:5432/none"  # pragma: allowlist secret


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


async def test_a_selection_is_reused_inside_its_lifetime_and_refreshed_after_it() -> None:
    clock = Clock()
    probes: list[int] = []

    async def probe() -> Selection:
        probes.append(1)
        return Selection(NoModelProvider(), f"probe-{len(probes)}")

    cached = cache_selection(probe, ttl_seconds=10.0, clock=clock)

    first = await cached()
    clock.now += 9.9
    second = await cached()
    clock.now += 0.2
    third = await cached()

    assert (first.reason, second.reason, third.reason) == ("probe-1", "probe-1", "probe-2")
    assert len(probes) == 2


async def test_a_failed_probe_is_not_cached() -> None:
    clock = Clock()
    calls = {"n": 0}

    async def flaky() -> Selection:
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError("down")
        return Selection(NoModelProvider(), "ok")

    cached = cache_selection(flaky, ttl_seconds=10.0, clock=clock)

    with pytest.raises(httpx.ConnectError):
        await cached()
    assert (await cached()).reason == "ok"


async def test_without_a_model_no_http_client_is_built(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def forbidden(*args: object, **kwargs: object) -> httpx.AsyncClient:
        raise AssertionError("an Ollama client was built although OLLAMA_MODEL is unset")

    monkeypatch.setattr(wiring.httpx, "AsyncClient", forbidden)
    settings = Settings(_env_file=None, artifact_root=tmp_path)  # type: ignore[call-arg]
    engine = create_async_engine(URL)
    runtime = build_run_runtime(settings, engine)
    try:
        chosen = await runtime.select_provider()
        assert chosen.provider.is_model is False
        assert chosen.reason == "no_model_configured"
    finally:
        await runtime.aclose()
        await engine.dispose()


async def test_with_a_model_the_client_is_built_and_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    built: list[httpx.AsyncClient] = []
    real = httpx.AsyncClient

    def tracking(*args: object, **kwargs: object) -> httpx.AsyncClient:
        client = real(*args, **kwargs)  # type: ignore[arg-type]
        built.append(client)
        return client

    monkeypatch.setattr(wiring.httpx, "AsyncClient", tracking)
    settings = Settings(_env_file=None, artifact_root=tmp_path, ollama_model="m")  # type: ignore[call-arg]
    engine = create_async_engine(URL)
    runtime = build_run_runtime(settings, engine)
    await runtime.aclose()
    await engine.dispose()

    assert len(built) == 1
    assert built[0].is_closed


def test_fallback_models_are_trimmed_and_drop_blanks_and_the_primary(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        artifact_root=tmp_path,
        ollama_model="a",
        ollama_fallback_models=" b, ,a,c ",
    )
    assert settings.ollama_fallback_model_list == ("b", "c")
