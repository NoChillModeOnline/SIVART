import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Literal

import httpx
import structlog

from packages.runtime.local_models import ModelCatalog
from packages.runtime.nomodel import NoModelProvider
from packages.runtime.ollama import OllamaProvider, installed_models
from packages.runtime.provider import ModelProvider

log = structlog.get_logger(__name__)

# Whether a worker is running. "unknown" means the check itself failed, and it is never "absent":
# "absent" tells the owner to start a worker, which is wrong advice when the truth is only "unsure".
WorkerState = Literal["running", "absent", "unknown"]


@dataclass(frozen=True)
class Selection:
    provider: ModelProvider
    reason: str  # recorded on the run so the routing choice is auditable


async def select_provider(
    *,
    client: httpx.AsyncClient,
    ollama_model: str | None,
    fallback_models: Sequence[str] = (),
    catalog: ModelCatalog | None = None,
) -> Selection:
    """Deterministic, local-only routing. It never falls through to a paid provider by itself.

    The owner's pick in the app wins; then the primary model; otherwise the first installed
    fallback, in the order given. Fallbacks alone never turn a model on. With no model set, the
    first chat model installed on this machine is used (`ollama_detected`), so nothing has to be
    typed into .env.
    """
    # The owner's pick, if still installed, beats OLLAMA_MODEL. Never a server not picked.
    picked = catalog.read_choice() if catalog is not None else None
    if catalog is not None and picked is not None and picked in await catalog.detect():
        return Selection(catalog.provider(picked), "local_chosen")
    if not ollama_model:
        # shortcut: the first model the server lists, no ranking by size; pin one with OLLAMA_MODEL.
        for name in await installed_models(client):
            return Selection(OllamaProvider(client=client, model=name), "ollama_detected")
        return Selection(NoModelProvider(), "no_model_configured")
    primary = OllamaProvider(client=client, model=ollama_model)
    if await primary.available():
        return Selection(primary, "ollama_available")
    for name in fallback_models:
        fallback = OllamaProvider(client=client, model=name)
        if await fallback.available():
            return Selection(fallback, "ollama_fallback")
    return Selection(NoModelProvider(), "ollama_unavailable")


def cache_selection(
    select: Callable[[], Awaitable[Selection]],
    *,
    ttl_seconds: float,
    clock: Callable[[], float] = time.monotonic,
) -> Callable[[], Awaitable[Selection]]:
    """Reuse a selection for `ttl_seconds`, so a polling GUI does not ask Ollama on every request.

    A stale answer is safe: if the model went away, the run's stream fails and the skill falls
    back to its template. A probe that raises is not cached.
    """
    cached: tuple[float, Selection] | None = None

    async def select_cached() -> Selection:
        nonlocal cached
        now = clock()
        if cached is not None and now - cached[0] < ttl_seconds:
            return cached[1]
        selection = await select()
        cached = (now, selection)
        return selection

    return select_cached


def cache_worker_probe(
    held: Callable[[], Awaitable[bool]],
    *,
    ttl_seconds: float,
    clock: Callable[[], float] = time.monotonic,
) -> Callable[[], Awaitable[WorkerState]]:
    """Whether a worker is running, reusing an answer for `ttl_seconds` so a polling GUI is cheap.

    `held` reports whether the one-worker lock is taken. A check that raises is `unknown` (the
    exception type is logged, never its message) and is not cached, so the next call asks again.
    """
    cached: tuple[float, WorkerState] | None = None

    async def state() -> WorkerState:
        nonlocal cached
        now = clock()
        if cached is not None and now - cached[0] < ttl_seconds:
            return cached[1]
        try:
            answer: WorkerState = "running" if await held() else "absent"
        except Exception as error:
            log.warning("worker.probe_failed", error_type=type(error).__name__)
            return "unknown"
        cached = (now, answer)
        return answer

    return state
