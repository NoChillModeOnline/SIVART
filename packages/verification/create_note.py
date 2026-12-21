"""Verifier for create_note: reads the note back from the vault and compares its hash.

It sees only a `NoteReader`, so it cannot call the write handler and never uses the executor's
output. The reader goes through `resolve_within`, which refuses links and anything outside the
vault, and only ever opens a path of the form Inbox/<name>.md. Evidence holds booleans, never note
text or paths.
"""

import asyncio
import hashlib
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Protocol
from uuid import UUID

from packages.core.clock import utc_now
from packages.orchestrator.models import NOTE_PATH
from packages.skills.paths import PathDeniedError, resolve_within
from packages.verification.models import VerificationResult, VerificationStatus

NAME = "create_note"


class NoteReader(Protocol):
    async def read_back(self, path: str) -> str | None:
        """The note's text, or None if there is no regular note of ours at that path."""
        ...


class VaultNoteReader:
    def __init__(self, vault: Path) -> None:
        self._vault = vault

    async def read_back(self, path: str) -> str | None:
        return await asyncio.to_thread(self._read, path)

    def _read(self, path: str) -> str | None:
        if NOTE_PATH.fullmatch(path) is None:
            return None  # only the Inbox files this adapter writes are ever opened
        try:
            note = resolve_within(self._vault / path, [self._vault])
        except PathDeniedError:
            return None  # missing, a link, or outside the vault: not the note we wrote
        if not note.is_file():
            return None
        return note.read_text(encoding="utf-8")


class CreateNoteVerifier:
    def __init__(self, reader: NoteReader, clock: Callable[[], datetime] = utc_now) -> None:
        self._reader = reader
        self._clock = clock

    async def verify(
        self, *, work_order_id: UUID, idempotency_key: str, expected: Mapping[str, str]
    ) -> VerificationResult:
        def result(status: VerificationStatus, reason: str, **evidence: bool) -> VerificationResult:
            return VerificationResult(
                work_order_id=work_order_id,
                verifier=NAME,
                status=status,
                reason=reason,
                checked_at=self._clock(),
                evidence=dict(evidence),
            )

        try:
            text = await self._reader.read_back(expected.get("path", ""))
        except Exception as exc:  # boundary: an unreadable effect is inconclusive, not a pass
            return result(VerificationStatus.INCONCLUSIVE, type(exc).__name__)
        if text is None:
            return result(VerificationStatus.FAILED, "note_missing", found=False)
        digest = hashlib.sha256(text.encode()).hexdigest()
        if digest != expected.get("content_sha256"):
            return result(
                VerificationStatus.FAILED, "note_mismatch", found=True, content_matches=False
            )
        return result(VerificationStatus.PASSED, "verified", found=True, content_matches=True)
