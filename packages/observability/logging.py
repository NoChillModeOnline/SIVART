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
    r"|private[_-]?key|signing|encryption|database_url|redis_url|dsn",
    re.IGNORECASE,
)
_SCALARS = (int, float, bool, type(None))
_SECRET_TYPES = (SecretStr, SecretBytes)

_URL_CREDENTIALS = re.compile(r"(?P<scheme>[a-zA-Z][a-zA-Z0-9+.-]*://)[^:/@\s]*:[^@/\s]+@")
_KEY_VALUE_SECRET = re.compile(
    r"(?P<key>\b(?:password|passwd|pwd|secret|token|api[_-]?key)\b\s*[=:]\s*)\S+", re.IGNORECASE
)
_TOKEN_SHAPES = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE),
    re.compile(r"\b[\w-]{24}\.[\w-]{6}\.[\w-]{27,}\b"),  # Discord bot token shape
)


def _scrub(text: str) -> str:
    text = _URL_CREDENTIALS.sub(lambda m: f"{m['scheme']}{REDACTED}@", text)
    text = _KEY_VALUE_SECRET.sub(lambda m: f"{m['key']}{REDACTED}", text)
    for pattern in _TOKEN_SHAPES:
        text = pattern.sub(REDACTED, text)
    return text


def redact(value: Any, key: str | None = None) -> Any:
    """Return a redacted copy of value. Never mutates its input."""
    if isinstance(value, _SECRET_TYPES):
        return REDACTED
    if key is not None and _SENSITIVE_KEY.search(key) and not isinstance(value, _SCALARS):
        return REDACTED
    if isinstance(value, Mapping):
        return {k: redact(v, str(k)) for k, v in cast("Mapping[Any, Any]", value).items()}
    if isinstance(value, list):
        return [redact(v) for v in cast("list[Any]", value)]
    if isinstance(value, tuple):
        return tuple(redact(v) for v in cast("tuple[Any, ...]", value))
    if isinstance(value, str):
        return _scrub(value)
    return value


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
