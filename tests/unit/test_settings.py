from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from packages.core.settings import MissingSecretError, Settings


def make(**env: str) -> Settings:
    return Settings(_env_file=None, **env)  # type: ignore[call-arg]


def test_defaults_when_nothing_is_set() -> None:
    settings = make()

    assert settings.app_env == "development"
    assert settings.app_name == "sivart"
    assert settings.app_timezone == "UTC"
    assert settings.database_url is None
    assert settings.discord_bot_token is None


def test_loads_values_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:hunter2@localhost/db")

    settings = make()

    assert settings.app_env == "test"
    assert isinstance(settings.database_url, SecretStr)
    assert settings.database_url.get_secret_value().endswith("@localhost/db")


def test_blank_values_are_treated_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "")

    assert make().discord_bot_token is None


def test_secrets_never_appear_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENCRYPTION_MASTER_KEY", "hunter2")

    settings = make()

    assert "hunter2" not in repr(settings)
    assert "hunter2" not in str(settings)


def test_rejects_unknown_environment_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "staging-ish")

    with pytest.raises(ValidationError):
        make()


def test_rejects_unknown_timezone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_TIMEZONE", "Mars/Base")

    with pytest.raises(ValidationError):
        make()


def test_otel_is_disabled_without_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    assert make().otel_enabled is False

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317")
    assert make().otel_enabled is True


def test_unrelated_keys_in_env_file_are_ignored(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("POSTGRES_USER=sivart\nAPP_NAME=from-file\n")

    settings = Settings(_env_file=env_file)  # type: ignore[call-arg]

    assert settings.app_name == "from-file"


def test_require_secret_returns_value_when_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "tok-123")

    assert make().require_secret("discord_bot_token") == "tok-123"


def test_require_secret_raises_when_missing() -> None:
    with pytest.raises(MissingSecretError, match="discord_bot_token"):
        make().require_secret("discord_bot_token")


def test_migration_url_falls_back_to_the_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://localhost/app")

    migration_url = make().migration_url

    assert migration_url is not None
    assert migration_url.get_secret_value() == "postgresql+asyncpg://localhost/app"


def test_migration_url_prefers_its_own_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://localhost/app")
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql+asyncpg://localhost/owner")

    migration_url = make().migration_url

    assert migration_url is not None
    assert migration_url.get_secret_value() == "postgresql+asyncpg://localhost/owner"


def test_migration_url_is_none_when_nothing_is_configured() -> None:
    assert make().migration_url is None


def test_owner_defaults_leave_the_approval_api_disabled() -> None:
    settings = make()

    assert settings.owner_id == "owner"
    assert settings.owner_api_token is None


def test_short_owner_tokens_are_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OWNER_API_TOKEN", "too-short")

    with pytest.raises(ValidationError):
        make()


def test_owner_token_is_kept_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    token = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
    monkeypatch.setenv("OWNER_API_TOKEN", token)

    settings = make()

    assert settings.require_secret("owner_api_token") == token
    assert token not in repr(settings)


def test_require_secret_rejects_non_secret_field_names() -> None:
    with pytest.raises(ValueError, match="not_a_field"):
        make().require_secret("not_a_field")
