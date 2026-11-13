"""Turn raw owner text into a Signal. Duplicates share a dedupe key, so they share a work order."""

import hashlib
import unicodedata
from datetime import datetime
from uuid import uuid4

from packages.orchestrator.models import MAX_DEDUPE_KEY_LENGTH, MAX_SIGNAL_LENGTH, Signal


class InvalidSignalError(ValueError):
    """`code` is a stable machine-readable reason."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def normalize_text(raw: str) -> str:
    """NFKC, control characters dropped, whitespace collapsed."""
    folded = unicodedata.normalize("NFKC", raw)
    printable = "".join(c if c.isprintable() or c.isspace() else " " for c in folded)
    text = " ".join(printable.split())
    if not text:
        raise InvalidSignalError("empty_signal")
    if len(text) > MAX_SIGNAL_LENGTH:
        raise InvalidSignalError("signal_too_long")
    return text


def build_signal(raw: str, *, dedupe_key: str | None, now: datetime) -> Signal:
    text = normalize_text(raw)
    key = (dedupe_key or "").strip()
    if len(key) > MAX_DEDUPE_KEY_LENGTH:
        raise InvalidSignalError("dedupe_key_too_long")
    if not key:
        # shortcut: identical text on the same UTC day is one signal; upgrade if that is too coarse.
        digest = hashlib.sha256(f"{now.date()}\n{text.casefold()}".encode()).hexdigest()
        key = f"sig:{digest[:32]}"
    return Signal(id=uuid4(), source="owner", text=text, dedupe_key=key, received_at=now)
