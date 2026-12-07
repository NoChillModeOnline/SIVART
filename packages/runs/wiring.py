"""Build the run runtime from settings. The API and the worker share this so they cannot drift."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine

from packages.calendar.sql import SqlCalendarStore
from packages.core.clock import utc_now
from packages.core.settings import Settings
from packages.models.ollama import build_ollama_client
from packages.runs.models import RunStore
from packages.runs.service import RunService
from packages.runs.sql import SqlRunStore
from packages.runtime.nomodel import NoModelProvider
from packages.runtime.router import Selection, cache_selection, select_provider
from packages.skills import meeting_prep, project_status
from packages.skills.registry import SkillRegistry

SELECTION_TTL_SECONDS = 10.0  # how long a "which model is up" answer is reused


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
    meeting_prep.register(registry, SqlCalendarStore(engine))
    store = SqlRunStore(engine)
    # No model configured, or an Ollama address that is not plain http to this machine, means
    # nothing to talk to, so no HTTP client is built.
    ollama_url = settings.ollama_base_url_checked
    ollama = (
        build_ollama_client(ollama_url)
        if settings.ollama_model and ollama_url is not None
        else None
    )

    async def probe() -> Selection:
        if ollama is None:
            return Selection(NoModelProvider(), "no_model_configured")
        return await select_provider(
            client=ollama,
            ollama_model=settings.ollama_model,
            fallback_models=settings.ollama_fallback_model_list,
        )

    choose = cache_selection(probe, ttl_seconds=SELECTION_TTL_SECONDS)

    async def aclose() -> None:
        if ollama is not None:
            await ollama.aclose()

    service = RunService(
        store=store,
        registry=registry,
        roots=settings.repo_root_paths,
        artifact_root=settings.artifact_root,
        clock=utc_now,
        select_provider=choose,
        poll_seconds=1.0,  # how often a running skill is checked for a cancel request
    )
    return RunRuntime(service, store, registry, choose, aclose)
