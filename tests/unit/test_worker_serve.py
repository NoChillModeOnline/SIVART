"""The worker's entry point: exit codes and clean shutdown, with the heavy parts replaced."""

from types import SimpleNamespace
from typing import Any

import pytest

from apps.worker import main as worker_main
from packages.core.settings import Settings

URL = "postgresql+asyncpg://app:pw@127.0.0.1:5432/none"  # pragma: allowlist secret


class FakeEngine:
    disposed = False

    async def dispose(self) -> None:
        FakeEngine.disposed = True


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"closed": False, "worker_result": True, "stop_seen": None}
    FakeEngine.disposed = False

    async def aclose() -> None:
        state["closed"] = True

    async def fake_run_worker(**kwargs: Any) -> bool:
        state["stop_seen"] = kwargs["stop"]
        return bool(state["worker_result"])

    def fake_engine(*args: object, **kwargs: object) -> FakeEngine:
        return FakeEngine()

    def fake_runtime(settings: object, engine: object) -> SimpleNamespace:
        return SimpleNamespace(store=object(), service=object(), aclose=aclose)

    monkeypatch.setattr(worker_main, "create_async_engine", fake_engine)
    monkeypatch.setattr(worker_main, "build_run_runtime", fake_runtime)
    monkeypatch.setattr(worker_main, "run_worker", fake_run_worker)
    return state


def make(**env: str) -> Settings:
    return Settings(_env_file=None, **env)  # type: ignore[call-arg]


async def test_without_a_database_it_exits_2() -> None:
    assert await worker_main.serve(make()) == 2


async def test_it_runs_the_worker_then_closes_the_runtime_and_the_engine(
    wired: dict[str, Any],
) -> None:
    assert await worker_main.serve(make(database_url=URL)) == 0
    assert wired["closed"] is True
    assert FakeEngine.disposed is True
    assert wired["stop_seen"] is not None


async def test_it_exits_3_when_another_worker_already_runs(wired: dict[str, Any]) -> None:
    wired["worker_result"] = False
    assert await worker_main.serve(make(database_url=URL)) == 3
    assert wired["closed"] is True
    assert FakeEngine.disposed is True
