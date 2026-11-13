"""Verifiers are trusted, deterministic code looked up by name, never by model output."""

from collections.abc import Mapping
from typing import Protocol
from uuid import UUID

from packages.verification.models import VerificationResult


class UnknownVerifierError(LookupError):
    """No verifier is registered under that name."""


class Verifier(Protocol):
    async def verify(
        self, *, work_order_id: UUID, idempotency_key: str, expected: Mapping[str, str]
    ) -> VerificationResult:
        """Read the effect back through its own path and compare it to `expected`."""
        ...


class VerifierRegistry:
    def __init__(self, verifiers: Mapping[str, Verifier]) -> None:
        self._verifiers = dict(verifiers)

    def get(self, name: str) -> Verifier:
        verifier = self._verifiers.get(name)
        if verifier is None:
            raise UnknownVerifierError(name)
        return verifier
