import logging
import re
import sys
from collections.abc import Mapping, MutableMapping
from typing import Any, TextIO, cast

import structlog
from pydantic import SecretBytes, SecretStr

REDACTED = "[REDACTED]"

_SENSITIVE_KEY = re.compile(
    r"pass(word|wd|phrase)?\b|secret|token|api[_-]?key|authorization|cookie|credential"
    r"|private[_-]?key|signing|encryption|database_url|redis_url|dsn"
    # Sign-in material (Outlook, ADR 0006). Plain `code` and `state` are deliberately NOT keys: they
    # are common field names (status_code, state=running) and redacting them would blind the logs.
    r"|verifier|client_info|auth_code_flow",
    re.IGNORECASE,
)
# Plural "tokens" names counters (max_tokens, total_tokens), not credentials.
_COUNT_KEY = re.compile(r"tokens$", re.IGNORECASE)
_SECRET_TYPES = (SecretStr, SecretBytes)
_PLAIN_SCALARS = (int, float, bool, type(None))

# Greedy to the LAST "@" in the token, so passwords containing "@" or "/" are fully covered.
_URL_CREDENTIALS = re.compile(r"(?P<scheme>[a-zA-Z][a-zA-Z0-9+.-]*://)[^\s/@:]*:\S*@")
# Value is quoted ("..." or '...') or a bare word; the key may itself be quoted (JSON style).
# An optional lowercase prefix (access_, refresh_, id_, client_, code_) catches access_token=...,
# client_secret=... and code_verifier=...; a plain \b would stop at the underscore and miss them.
_KEY_VALUE_SECRET = re.compile(
    r"""(?P<key>(?<![A-Za-z0-9])(?:[a-z]+[_-])?"""
    r"""(?:password|passwd|pwd|secret|token|api[_-]?key|verifier)(?![A-Za-z0-9])["']?\s*[=:]\s*)"""
    r"""(?:"[^"]*"|'[^']*'|\S+)""",
    re.IGNORECASE,
)
# The query string of an OAuth redirect: the authorization code and state must never reach a log.
_QUERY_SECRET = re.compile(
    r"(?P<key>[?&](?:code|state|client_info|id_token|access_token|refresh_token|code_verifier"
    r"|session_state|error_description)=)[^&\s]*",
    re.IGNORECASE,
)
_TOKEN_SHAPES = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE),
    re.compile(r"\b[\w-]{24}\.[\w-]{6}\.[\w-]{27,}\b"),  # Discord bot token shape
    re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}"),  # a JWT
)


def _scrub(text: str) -> str:
    text = _URL_CREDENTIALS.sub(lambda m: f"{m['scheme']}{REDACTED}@", text)
    text = _KEY_VALUE_SECRET.sub(lambda m: f"{m['key']}{REDACTED}", text)
    text = _QUERY_SECRET.sub(lambda m: f"{m['key']}{REDACTED}", text)
    for pattern in _TOKEN_SHAPES:
        text = pattern.sub(REDACTED, text)
    return text


def _is_harmless_under_sensitive_key(value: Any, key: str) -> bool:
    if value is None:
        return True
    is_number = isinstance(value, int | float) and not isinstance(value, bool)
    return is_number and _COUNT_KEY.search(key) is not None


def redact(value: Any, key: str | None = None) -> Any:
    """Return a redacted copy of value. Never mutates its input.

    Unknown object types are rendered with str() and scrubbed, so exceptions, sets, bytes and
    custom classes cannot carry secrets past the renderer.
    """
    if isinstance(value, _SECRET_TYPES):
        return REDACTED
    if (
        key is not None
        and _SENSITIVE_KEY.search(key)
        and not _is_harmless_under_sensitive_key(value, key)
    ):
        return REDACTED
    if isinstance(value, Mapping):
        return {k: redact(v, str(k)) for k, v in cast("Mapping[Any, Any]", value).items()}
    if isinstance(value, list):
        return [redact(v) for v in cast("list[Any]", value)]
    if isinstance(value, tuple):
        return tuple(redact(v) for v in cast("tuple[Any, ...]", value))
    if isinstance(value, set | frozenset):
        return [redact(v) for v in cast("set[Any]", value)]
    if isinstance(value, bytes | bytearray):
        return _scrub(bytes(value).decode(errors="replace"))
    if isinstance(value, str):
        return _scrub(value)
    if isinstance(value, _PLAIN_SCALARS):
        return value
    try:
        return _scrub(str(value))
    except Exception:  # a broken __str__ must not break logging
        return "<unprintable>"


def redact_processor(
    _logger: Any, _method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    return redact(dict(event_dict))  # type: ignore[no-any-return]


def configure_logging(level: str = "INFO", stream: TextIO | None = None) -> None:
    """JSON logs to stream (default stdout) with redaction as the last step before rendering."""
    level_number = logging.getLevelNamesMapping()[level.upper()]
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            redact_processor,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level_number),
        logger_factory=structlog.PrintLoggerFactory(file=stream or sys.stdout),
        cache_logger_on_first_use=False,
    )
