"""Build the run runtime from settings. The API and the worker share this so they cannot drift."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine

from packages.core.clock import utc_now
from packages.core.settings import Settings
from packages.runs.models import RunStore
from packages.runs.service import RunService
from packages.runs.sql import SqlRunStore
from packages.runtime.router import Selection, select_provider
from packages.skills import project_status
from packages.skills.registry import SkillRegistry

PROVIDER_PROBE_TIMEOUT_SECONDS = 120.0  # the first Ollama call loads the model into memory


@dataclass(frozen=True)
class RunRuntime:
    service: RunService
    store: RunStore
    registry: SkillRegistry
    select_provider: Callable[[], Awaitable[Selection]]
    aclose: Callable[[], Awaitable[None]]


def build_run_runtime(settings: Settings, engine: AsyncEngine) -> RunRuntime:
    registry = SkillRegistry()
    project_status.register(registry)
    store = SqlRunStore(engine)
    ollama = httpx.AsyncClient(
        base_url=settings.ollama_base_url, timeout=PROVIDER_PROBE_TIMEOUT_SECONDS
    )

    async def choose() -> Selection:
        return await select_provider(client=ollama, ollama_model=settings.ollama_model)

    service = RunService(
        store=store,
        registry=registry,
        roots=settings.repo_root_paths,
        artifact_root=settings.artifact_root,
        clock=utc_now,
        select_provider=choose,
    )
    return RunRuntime(service, store, registry, choose, ollama.aclose)
