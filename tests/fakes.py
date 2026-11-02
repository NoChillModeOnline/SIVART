"""Deterministic test doubles. Nothing under apps/ or packages/ imports this module."""

from collections.abc import AsyncGenerator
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
        self.closed = False  # True once the stream was finished or closed early by the caller

    async def stream(self, system: str, user: str) -> AsyncGenerator[ProviderEvent]:
        self.calls.append(Call(system, user))
        try:
            if self._error is not None:
                raise ProviderError(self._error)
            for chunk in self._chunks:
                yield ProviderEvent(kind="text", text=chunk)
            yield ProviderEvent(
                kind="usage",
                usage=Usage(input_tokens=1, output_tokens=1, measured=True, billed_usd=0.0),
            )
        finally:
            self.closed = True
