from dataclasses import dataclass

import httpx

from packages.runtime.nomodel import NoModelProvider
from packages.runtime.ollama import OllamaProvider
from packages.runtime.provider import ModelProvider


@dataclass(frozen=True)
class Selection:
    provider: ModelProvider
    reason: str  # recorded on the run so the routing choice is auditable


async def select_provider(*, client: httpx.AsyncClient, ollama_model: str | None) -> Selection:
    """Deterministic, local-only routing. It never falls through to a paid provider by itself."""
    if not ollama_model:
        return Selection(NoModelProvider(), "no_model_configured")
    ollama = OllamaProvider(client=client, model=ollama_model)
    if await ollama.available():
        return Selection(ollama, "ollama_available")
    return Selection(NoModelProvider(), "ollama_unavailable")
