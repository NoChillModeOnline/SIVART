import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

import httpx

from packages.runtime.nomodel import NoModelProvider
from packages.runtime.ollama import OllamaProvider
from packages.runtime.provider import ModelProvider


@dataclass(frozen=True)
class Selection:
    provider: ModelProvider
    reason: str  # recorded on the run so the routing choice is auditable


async def select_provider(
    *,
    client: httpx.AsyncClient,
    ollama_model: str | None,
    fallback_models: Sequence[str] = (),
) -> Selection:
    """Deterministic, local-only routing. It never falls through to a paid provider by itself.

    The primary model wins; otherwise the first installed fallback, in the order given.
    Fallbacks alone never turn a model on.
    """
    if not ollama_model:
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
