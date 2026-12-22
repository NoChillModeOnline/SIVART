"""Build the run runtime from settings. The API and the worker share this so they cannot drift."""

import os
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncEngine

from packages.calendar.auth.tokens import (
    TokenCacheLocationError,
    forbidden_roots,
    resolve_cache_dir,
)
from packages.calendar.sql import SqlCalendarStore
from packages.core.clock import utc_now
from packages.core.settings import Settings
from packages.models.ollama import build_ollama_client
from packages.policy.crypto import ArgumentCipher
from packages.runs.models import RunStore
from packages.runs.proposals import ProposalSink
from packages.runs.service import RunService
from packages.runs.sql import SqlProposalStore, SqlRunStore
from packages.runtime.local_models import CHOICE_FILE, OPENAI_PORTS, ModelCatalog
from packages.runtime.nomodel import NoModelProvider
from packages.runtime.provider import ModelProvider, Stage
from packages.runtime.router import Selection, cache_selection, select_provider
from packages.skills import meeting_prep, project_briefing, project_status, status_note
from packages.skills.registry import SkillRegistry
from packages.tools.obsidian import vault_tools
from packages.tools.registry import RiskTier, ToolRegistry

SELECTION_TTL_SECONDS = 10.0  # how long a "which model is up" answer is reused


@dataclass(frozen=True)
class RunRuntime:
    service: RunService
    store: RunStore
    registry: SkillRegistry
    select_provider: Callable[[], Awaitable[Selection]]
    aclose: Callable[[], Awaitable[None]]
    catalog: ModelCatalog | None = None  # None when the Ollama address is not this machine


def _choice_file(settings: Settings) -> Path | None:
    """Where the owner's model pick is kept: the per-user folder the calendar tokens use, never
    inside the repo or any folder the app reads or writes. None where that is not allowed."""
    try:
        folder = resolve_cache_dir(
            settings.outlook_token_cache_dir,
            platform=sys.platform,
            env=os.environ,
            home=Path.home(),
            forbidden=forbidden_roots(settings),
        )
    except TokenCacheLocationError:
        return None
    return folder / CHOICE_FILE


def proposal_sink(settings: Settings, engine: AsyncEngine) -> ProposalSink:
    """What a run may propose: the approval-gated tools that are configured (obsidian.write needs
    OBSIDIAN_VAULT). Without ENCRYPTION_MASTER_KEY the sink refuses to park anything, because the
    arguments could neither be stored safely nor run after approval."""
    key = settings.encryption_master_key
    gated = [
        spec
        for spec in vault_tools(settings.obsidian_vault_path)
        if spec.risk_tier is RiskTier.EXTERNAL_EFFECT
    ]
    return ProposalSink(
        store=SqlProposalStore(engine),
        registry=ToolRegistry(gated),
        cipher=ArgumentCipher(key.get_secret_value()) if key is not None else None,
        clock=utc_now,
    )


def build_run_runtime(settings: Settings, engine: AsyncEngine) -> RunRuntime:
    registry = SkillRegistry()
    project_status.register(registry)
    meeting_prep.register(registry, SqlCalendarStore(engine))
    status_note.register(registry)
    project_briefing.register(registry)
    store = SqlRunStore(engine)
    # An Ollama address that is not plain http to this machine means nothing to talk to, so no HTTP
    # client is built. Otherwise it also asks the local server what is installed if no model is set.
    ollama_url = settings.ollama_base_url_checked
    ollama = build_ollama_client(ollama_url) if ollama_url is not None else None
    catalog = (
        ModelCatalog(
            {
                "ollama": ollama,
                **{
                    r: build_ollama_client(f"http://127.0.0.1:{p}") for r, p in OPENAI_PORTS.items()
                },
            },
            _choice_file(settings),
        )
        if ollama is not None
        else None
    )

    async def probe() -> Selection:
        if ollama is None:
            return Selection(NoModelProvider(), "no_model_configured")
        return await select_provider(
            client=ollama,
            ollama_model=settings.ollama_model,
            fallback_models=settings.ollama_fallback_model_list,
            catalog=catalog,
        )

    choose = cache_selection(probe, ttl_seconds=SELECTION_TTL_SECONDS)

    async def stage_provider(stage: Stage) -> ModelProvider | None:
        if catalog is None:
            return None
        picked = catalog.read_choice(stage)
        if picked is None or picked not in await catalog.detect():  # only what is installed now
            return None
        return catalog.provider(picked)

    async def aclose() -> None:
        if catalog is not None:
            await catalog.aclose()  # closes the Ollama client too

    service = RunService(
        store=store,
        registry=registry,
        roots=settings.repo_root_paths,
        artifact_root=settings.artifact_root,
        clock=utc_now,
        select_provider=choose,
        poll_seconds=1.0,  # how often a running skill is checked for a cancel request
        proposals=proposal_sink(settings, engine),
        stage_provider=stage_provider,
    )
    return RunRuntime(service, store, registry, choose, aclose, catalog)
