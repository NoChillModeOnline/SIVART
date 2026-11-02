"""Deterministic provider for tests and offline end-to-end runs. Never selected by the router."""

from collections.abc import AsyncIterator
from dataclasses import dataclass

from packages.runtime.provider import ProviderError, ProviderEvent, Usage


@dataclass(frozen=True)
class Call:
    system: str
    user: str


class FakeProvider:
    name = "fake"
    is_model = True

    def __init__(self, chunks: list[str], *, error: str | None = None) -> None:
        self._chunks = chunks
        self._error = error
        self.calls: list[Call] = []

    async def stream(self, system: str, user: str) -> AsyncIterator[ProviderEvent]:
        self.calls.append(Call(system, user))
        if self._error is not None:
            raise ProviderError(self._error)
        for chunk in self._chunks:
            yield ProviderEvent(kind="text", text=chunk)
        yield ProviderEvent(
            kind="usage",
            usage=Usage(input_tokens=1, output_tokens=1, measured=True, billed_usd=0.0),
        )
