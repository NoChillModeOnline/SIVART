"""Helpers both HTTP providers share: bounded text, Retry-After, a client that never redirects."""

from datetime import UTC, datetime

import httpx

from packages.calendar.untrusted import MAX_UNTRUSTED_LENGTH, UntrustedText

MAX_PAGES = 50  # bounds a loop of page links; far above what a month of events needs
MAX_RETRIES = 1  # a throttled or briefly unavailable call is waited out once, then reported
MAX_RETRY_AFTER_SECONDS = 60  # a longer wait is reported to the owner, not slept through
DEFAULT_RETRY_AFTER_SECONDS = 10
REQUEST_TIMEOUT_SECONDS = 20.0


def build_client() -> httpx.AsyncClient:
    """A client that never follows redirects (a bearer token is never forwarded elsewhere) and
    ignores proxy settings from the environment."""
    return httpx.AsyncClient(
        follow_redirects=False,
        timeout=httpx.Timeout(REQUEST_TIMEOUT_SECONDS),
        trust_env=False,
    )


def retry_after(raw: str | None) -> int:
    if raw is not None and raw.isascii() and raw.isdigit() and len(raw) <= 9:
        return max(1, int(raw))
    return DEFAULT_RETRY_AFTER_SECONDS


def text(value: str | None) -> UntrustedText:
    return UntrustedText((value or "")[:MAX_UNTRUSTED_LENGTH])


def optional_text(value: str | None) -> UntrustedText | None:
    return None if not value else text(value)


def utc_param(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("a window needs timezone-aware times")
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
