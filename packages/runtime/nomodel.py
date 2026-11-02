from collections.abc import AsyncGenerator

from packages.runtime.provider import ProviderEvent


class NoModelProvider:
    """Degraded mode: no model reachable. Skills fall back to their deterministic template."""

    name = "none"
    is_model = False

    async def stream(self, system: str, user: str) -> AsyncGenerator[ProviderEvent]:
        return
        yield  # pragma: no cover - makes this an async generator that yields nothing
