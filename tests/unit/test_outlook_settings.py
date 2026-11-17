"""The Outlook settings: what counts as configured, and which addresses are refused."""

from pathlib import Path

import pytest

from packages.core.settings import OUTLOOK_CALLBACK_PATH, Settings

CLIENT_ID = "0f1e2d3c-4b5a-4968-8776-655443322110"
REDIRECT = f"http://127.0.0.1:8765{OUTLOOK_CALLBACK_PATH}"


def make(**values: str) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def test_nothing_is_configured_by_default() -> None:
    settings = make()

    assert settings.outlook_configured is False
    assert settings.outlook_client_id_checked is None
    # the default redirect is valid, so it names a port; the listener starts only if configured
    assert settings.outlook_callback_port == 8765
    # the defaults themselves are safe and valid, so adding only a client id is enough
    assert settings.outlook_authority_checked == "https://login.microsoftonline.com/common"
    assert settings.outlook_redirect_uri_checked == REDIRECT


def test_a_client_id_alone_configures_sign_in_with_the_documented_defaults() -> None:
    settings = make(outlook_client_id=CLIENT_ID)

    assert settings.outlook_configured is True
    assert settings.outlook_client_id_checked == CLIENT_ID
    assert settings.outlook_callback_port == 8765


@pytest.mark.parametrize(
    "client_id",
    ["", "   ", "not-a-guid", CLIENT_ID + "0", CLIENT_ID[:-1], f"{{{CLIENT_ID}}}", "'; DROP--"],
)
def test_a_malformed_client_id_is_not_configured(client_id: str) -> None:
    settings = make(outlook_client_id=client_id)

    assert settings.outlook_client_id_checked is None
    assert settings.outlook_configured is False


@pytest.mark.parametrize(
    "authority",
    [
        "https://login.microsoftonline.com/common",
        "https://login.microsoftonline.com/organizations",
        "https://login.microsoftonline.com/consumers",
        f"https://login.microsoftonline.com/{CLIENT_ID}",
        "https://login.microsoftonline.com/common/",
    ],
)
def test_the_microsoft_authorities_are_accepted(authority: str) -> None:
    settings = make(outlook_client_id=CLIENT_ID, outlook_authority=authority)

    assert settings.outlook_configured is True
    assert settings.outlook_authority_checked == authority.rstrip("/")


@pytest.mark.parametrize(
    "authority",
    [
        "http://login.microsoftonline.com/common",  # not https
        "https://evil.example/common",
        "https://login.microsoftonline.com.evil.example/common",
        "https://login.microsoftonline.com@evil.example/common",
        "https://user:pw@login.microsoftonline.com/common",  # pragma: allowlist secret
        "https://login.microsoftonline.com:8443/common",
        "https://login.microsoftonline.com/",
        "https://login.microsoftonline.com/not-a-tenant",
        "https://login.microsoftonline.com/common/oauth2/v2.0",
        "https://login.microsoftonline.com/common?x=1",
        "login.microsoftonline.com/common",
    ],
)
def test_any_other_authority_is_refused_and_sign_in_stays_off(authority: str) -> None:
    settings = make(outlook_client_id=CLIENT_ID, outlook_authority=authority)

    assert settings.outlook_authority_checked is None
    assert settings.outlook_configured is False


@pytest.mark.parametrize(
    ("uri", "port"),
    [
        (REDIRECT, 8765),
        (f"http://127.0.0.1:1{OUTLOOK_CALLBACK_PATH}", 1),
    ],
)
def test_a_loopback_redirect_on_the_registered_path_is_accepted(uri: str, port: int) -> None:
    settings = make(outlook_client_id=CLIENT_ID, outlook_redirect_uri=uri)

    assert settings.outlook_configured is True
    assert settings.outlook_redirect_uri_checked == uri
    assert settings.outlook_callback_port == port


@pytest.mark.parametrize(
    "uri",
    [
        f"https://127.0.0.1:8765{OUTLOOK_CALLBACK_PATH}",  # not plain http
        f"http://example.com:8765{OUTLOOK_CALLBACK_PATH}",  # not this machine
        f"http://0.0.0.0:8765{OUTLOOK_CALLBACK_PATH}",
        # The listener binds IPv4 127.0.0.1 only; a browser may resolve `localhost` to ::1 first.
        f"http://localhost:9000{OUTLOOK_CALLBACK_PATH}",
        f"http://[::1]:8765{OUTLOOK_CALLBACK_PATH}",  # Microsoft does not support ::1
        f"http://127.0.0.1{OUTLOOK_CALLBACK_PATH}",  # no port: nothing to listen on
        "http://127.0.0.1:8765/callback",  # wrong path: Microsoft matches the path exactly
        "http://127.0.0.1:8765/",
        f"http://127.0.0.1:8765{OUTLOOK_CALLBACK_PATH}/",
        f"http://127.0.0.1:8765{OUTLOOK_CALLBACK_PATH}?x=1",  # no query allowed in a redirect URI
        f"http://127.0.0.1:8765{OUTLOOK_CALLBACK_PATH}#frag",
        f"http://user@127.0.0.1:8765{OUTLOOK_CALLBACK_PATH}",
        f"http://127.0.0.1:99999{OUTLOOK_CALLBACK_PATH}",  # not a port
        "",
    ],
)
def test_any_other_redirect_is_refused_and_sign_in_stays_off(uri: str) -> None:
    settings = make(outlook_client_id=CLIENT_ID, outlook_redirect_uri=uri)

    assert settings.outlook_redirect_uri_checked is None
    assert settings.outlook_callback_port is None
    assert settings.outlook_configured is False


def test_the_env_template_leaves_the_outlook_settings_blank() -> None:
    template = Path(".env.example").read_text(encoding="utf-8")

    for key in (
        "OUTLOOK_CLIENT_ID",
        "OUTLOOK_AUTHORITY",
        "OUTLOOK_REDIRECT_URI",
        "OUTLOOK_TOKEN_CACHE_DIR",
    ):
        line = next(line for line in template.splitlines() if line.startswith(f"{key}="))
        assert line == f"{key}="  # left blank: the code supplies the defaults


def test_the_demo_calendar_route_is_off_unless_the_owner_turns_it_on() -> None:
    assert make().demo_calendar_enabled is False
    assert make(demo_calendar_enabled="true").demo_calendar_enabled is True
