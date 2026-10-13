import pytest

from packages.core.settings import Settings
from packages.policy.db import APP_ROLE
from scripts import gen_dev_secrets, provision_db_role

APP_PASSWORD = "app-pw-0123456789abcdef"  # pragma: allowlist secret


def url_for(user: str, password: str) -> str:
    return "postgresql+asyncpg://" + user + ":" + password + "@localhost:5432/sivart"


OWNER_URL = url_for("sivart", "owner-pw-0123456789")
APP_URL = url_for("sivart_app", APP_PASSWORD)


def settings_with(monkeypatch: pytest.MonkeyPatch, **env: str) -> Settings:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return Settings(_env_file=None)  # type: ignore[call-arg]


def test_env_generator_and_migrations_agree_on_the_role_name() -> None:
    # gen_dev_secrets.py is import-free, so it carries its own copy of the name.
    assert gen_dev_secrets.APP_DB_USER == APP_ROLE


def test_login_statement_targets_the_fixed_app_role() -> None:
    statement = provision_db_role.login_statement(APP_PASSWORD)

    assert statement == f"ALTER ROLE sivart_app LOGIN PASSWORD '{APP_PASSWORD}'"


@pytest.mark.parametrize(
    "unsafe",
    [
        "",
        "too-short",
        "has'quote-0123456789abcdef",
        "semi;colon-0123456789abcdef",
        "back\\slash-0123456789abcdef",
        "with space 0123456789abcdef",
        "new\nline-0123456789abcdef",
    ],
)
def test_login_statement_rejects_passwords_it_cannot_embed_safely(unsafe: str) -> None:
    with pytest.raises(ValueError, match="password"):
        provision_db_role.login_statement(unsafe)


def test_resolve_returns_owner_url_and_app_password(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = settings_with(monkeypatch, DATABASE_URL=APP_URL, MIGRATION_DATABASE_URL=OWNER_URL)

    assert provision_db_role.resolve(settings) == (OWNER_URL, APP_PASSWORD)


def test_resolve_is_a_no_op_until_the_env_is_upgraded(monkeypatch: pytest.MonkeyPatch) -> None:
    legacy = settings_with(monkeypatch, DATABASE_URL=OWNER_URL)

    with pytest.raises(provision_db_role.NotConfiguredError, match="MIGRATION_DATABASE_URL"):
        provision_db_role.resolve(legacy)


def test_resolve_refuses_when_the_app_url_is_not_the_app_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = settings_with(monkeypatch, DATABASE_URL=OWNER_URL, MIGRATION_DATABASE_URL=OWNER_URL)

    with pytest.raises(provision_db_role.NotConfiguredError, match="sivart_app"):
        provision_db_role.resolve(settings)


def test_main_reports_not_configured_without_failing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = settings_with(monkeypatch, DATABASE_URL=OWNER_URL)

    assert provision_db_role.main(legacy) == 0

    output = capsys.readouterr().out
    assert "skipped" in output
    assert "owner-pw" not in output


def test_strict_mode_treats_not_configured_as_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    legacy = settings_with(monkeypatch, DATABASE_URL=OWNER_URL)

    assert provision_db_role.main(legacy, strict=True) == 1
