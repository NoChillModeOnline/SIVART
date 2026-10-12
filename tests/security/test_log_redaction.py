import io
import json

import structlog
from pydantic import SecretStr

from packages.observability.logging import REDACTED, configure_logging, redact


def test_sensitive_keys_are_redacted() -> None:
    event = {"password": "hunter2", "api_key": "abc", "Authorization": "x", "user": "travis"}

    result = redact(event)

    assert result == {
        "password": REDACTED,
        "api_key": REDACTED,
        "Authorization": REDACTED,
        "user": "travis",
    }


def test_nested_structures_are_redacted() -> None:
    event = {"outer": {"token": "t", "items": [{"secret": "s"}, ("ok", {"cookie": "c"})]}}

    result = redact(event)

    assert result == {
        "outer": {"token": REDACTED, "items": [{"secret": REDACTED}, ("ok", {"cookie": REDACTED})]}
    }


def test_numeric_values_under_sensitive_looking_keys_are_kept() -> None:
    assert redact({"max_tokens": 512}) == {"max_tokens": 512}


def test_secretstr_values_are_redacted_regardless_of_key() -> None:
    assert redact({"harmless_name": SecretStr("hunter2")}) == {"harmless_name": REDACTED}


def test_credentials_inside_urls_are_scrubbed() -> None:
    result = redact({"msg": "connecting to postgresql://sivart:hunter2@localhost:5432/sivart"})

    assert "hunter2" not in result["msg"]
    assert "localhost:5432/sivart" in result["msg"]


def test_url_passwords_containing_at_or_slash_are_fully_scrubbed() -> None:
    result = redact({"msg": "postgresql://u:p@ss/word@db-host:5432/app failed"})

    assert "p@ss" not in result["msg"]
    assert "word" not in result["msg"]
    assert "db-host:5432/app failed" in result["msg"]


def test_quoted_and_json_style_secret_values_are_fully_scrubbed() -> None:
    text = (
        'login password="two words here" '  # pragma: allowlist secret
        'and {"token": "a b c"} '  # pragma: allowlist secret
        "then password: 'x y'"  # pragma: allowlist secret
    )

    scrubbed = redact({"msg": text})["msg"]

    for leaked in ("two words", "words here", "a b c", "b c", "x y"):
        assert leaked not in scrubbed


def test_token_shaped_strings_are_scrubbed() -> None:
    text = "key sk-abcdefghijklmnopqrstuvwx and header Bearer abc.def-123"

    result = redact({"msg": text})

    assert "sk-abcdefghijklmnopqrstuvwx" not in result["msg"]
    assert "abc.def-123" not in result["msg"]


def test_redaction_does_not_mutate_its_input() -> None:
    original = {"password": "hunter2", "nested": {"token": "t"}}

    redact(original)

    assert original == {"password": "hunter2", "nested": {"token": "t"}}


class LeakyRepr:
    def __repr__(self) -> str:
        return "LeakyRepr(dsn=postgresql://u:hunter2@h/db)"


def test_arbitrary_objects_are_stringified_and_scrubbed() -> None:
    assert "hunter2" not in repr(redact({"obj": LeakyRepr()}))


def test_exception_objects_are_scrubbed() -> None:
    result = redact({"error": RuntimeError("failed postgresql://u:hunter2@h/db")})

    assert "hunter2" not in repr(result)


def test_sets_and_bytes_are_scrubbed() -> None:
    url = "postgresql://u:hunter2@h/db"

    result = redact({"urls": {url}, "raw": url.encode()})

    assert "hunter2" not in repr(result)


def test_numeric_secrets_under_sensitive_keys_are_redacted() -> None:
    assert redact({"password": 123456, "token": 99}) == {"password": REDACTED, "token": REDACTED}


def test_exception_objects_in_log_events_are_redacted_end_to_end() -> None:
    stream = io.StringIO()
    configure_logging(level="INFO", stream=stream)

    structlog.get_logger().error("failed", error=RuntimeError("postgresql://u:hunter2@h/db"))

    assert "hunter2" not in stream.getvalue()


def test_configured_logger_emits_json_without_secrets() -> None:
    stream = io.StringIO()
    configure_logging(level="INFO", stream=stream)

    structlog.get_logger().info("login", password="hunter2", dsn="postgresql://u:hunter2@h/db")

    line = json.loads(stream.getvalue())
    assert line["event"] == "login"
    assert line["level"] == "info"
    assert "hunter2" not in stream.getvalue()


def test_exception_tracebacks_are_redacted_too() -> None:
    stream = io.StringIO()
    configure_logging(level="INFO", stream=stream)

    try:
        raise RuntimeError("could not reach postgresql://u:hunter2@h/db")
    except RuntimeError:
        structlog.get_logger().error("boom", exc_info=True)

    assert "hunter2" not in stream.getvalue()
