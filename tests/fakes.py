"""Deterministic test doubles. Nothing under apps/ or packages/ imports this module."""

from collections.abc import AsyncGenerator, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from pydantic import SecretStr

from apps.api.auth import Limits, OwnerAccess
from packages.runtime.provider import ProviderError, ProviderEvent, Usage

FIXED_NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def owner_access(
    token: str | None = "owner-token-0123456789abcdef0123456789",  # pragma: allowlist secret  # noqa: S107
    *,
    hosts: Sequence[str] = ("test", "localhost", "127.0.0.1"),
    limits: Limits | None = None,
    clock: Callable[[], datetime] = lambda: FIXED_NOW,
) -> OwnerAccess:
    """An OwnerAccess for router tests: unlimited unless the test passes tiny `limits`."""
    secret = SecretStr(token) if token is not None else None
    ttl = timedelta(hours=1)
    if limits is None:
        return OwnerAccess.unlimited(secret, ttl, hosts, clock)
    return OwnerAccess(
        token=secret, session_ttl=ttl, allowed_hosts=hosts, clock=clock, limits=limits
    )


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
