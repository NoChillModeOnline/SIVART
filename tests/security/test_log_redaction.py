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


# --- sign-in material (Phase 2, slice 6): tokens, codes, PKCE verifiers ---------------------------

# Built from three pieces so the whole token never appears as one line in the source.
JWT = ".".join(["eyJhbGciOiJSUzI1NiJ9", "eyJ0aWQiOiJhYmMxMjMifQ", "c2lnbmF0dXJlLWJ5dGVzLWhlcmU"])


def test_prefixed_token_names_inside_a_string_are_scrubbed() -> None:
    text = " ".join(
        [
            "msal said access_token=abc123secret",  # pragma: allowlist secret
            "then refresh_token: 'r3fresh'",  # pragma: allowlist secret
            '{"id_token": "idvalue123"}',  # pragma: allowlist secret
            "code_verifier=verifier987",  # pragma: allowlist secret
            "client_secret=s3cr3t",  # pragma: allowlist secret
        ]
    )

    result = redact({"msg": text})["msg"]

    for leaked in ("abc123secret", "r3fresh", "idvalue123", "verifier987", "s3cr3t"):
        assert leaked not in result


def test_a_callback_query_string_loses_the_code_and_state() -> None:
    line = " ".join(
        [
            "GET /integrations/outlook/callback?code=0.AXYZ-authcode",  # pragma: allowlist secret
            "&state=Sx9state&session_state=ss1&client_info=eyJ1aWQiOiJ4In0",
            "HTTP/1.1",
        ]
    ).replace(" &", "&")

    result = redact({"msg": line})["msg"]

    for leaked in ("0.AXYZ-authcode", "Sx9state", "ss1", "eyJ1aWQiOiJ4In0"):
        assert leaked not in result
    assert (
        "/integrations/outlook/callback" in result
    )  # the path stays: it is what an operator needs


def test_an_error_description_in_a_query_string_is_scrubbed() -> None:
    result = redact({"msg": "/cb?error=access_denied&error_description=AADSTS65004+user+declined"})

    assert "user+declined" not in result["msg"]
    assert "error=access_denied" in result["msg"]


def test_a_jwt_anywhere_in_text_is_scrubbed() -> None:
    result = redact({"msg": f"token endpoint returned {JWT} for the user"})["msg"]

    assert JWT not in result
    assert "token endpoint returned" in result


def test_sign_in_keys_are_redacted_but_ordinary_code_and_state_fields_are_not() -> None:
    event = {
        "code_verifier": "v",
        "client_info": "ci",
        "auth_code_flow": {"state": "s", "code_verifier": "v2"},
        "verifier": "x",
        "client_secret": "cs",  # pragma: allowlist secret
        "status_code": 500,
        "state": "running",
        "code": 7,
        "http_code": 404,
    }

    result = redact(event)

    for key in ("code_verifier", "client_info", "auth_code_flow", "verifier", "client_secret"):
        assert result[key] == REDACTED
    # plain `code` and `state` are common field names and must stay readable
    assert (result["status_code"], result["state"], result["code"], result["http_code"]) == (
        500,
        "running",
        7,
        404,
    )


def test_a_logged_msal_result_dictionary_shows_no_token_material() -> None:
    result = redact(
        {
            "msal_result": {
                "access_token": "at-value",  # pragma: allowlist secret
                "refresh_token": "rt-value",  # pragma: allowlist secret
                "id_token": JWT,
                "id_token_claims": {"tid": "t", "preferred_username": "owner@example.test"},
                "client_info": "ci-value",
                "error_description": "AADSTS70008: the refresh token has expired",
            }
        }
    )

    text = json.dumps(result)
    for leaked in ("at-value", "rt-value", JWT, "ci-value"):
        assert leaked not in text
