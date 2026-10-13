from functools import lru_cache
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_OWNER_TOKEN_LENGTH = 32


class MissingSecretError(RuntimeError):
    """A required secret is not configured."""


class Settings(BaseSettings):
    """Typed, immutable application settings. Secrets are SecretStr and never repr'd."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",  # .env also carries compose-only keys such as POSTGRES_*
        env_ignore_empty=True,  # `KEY=` means unset
        frozen=True,
    )

    app_env: Literal["development", "test", "production"] = "development"
    app_name: str = "sivart"
    app_timezone: str = "UTC"

    database_url: SecretStr | None = None  # runtime: the least-privilege application role
    migration_database_url: SecretStr | None = None  # owner role: Alembic and provisioning only
    redis_url: SecretStr | None = None

    openai_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    discord_bot_token: SecretStr | None = None
    discord_application_id: str | None = None
    session_signing_key: SecretStr | None = None
    encryption_master_key: SecretStr | None = None

    # Single owner: the only identity allowed to decide approvals. No token = approval API off.
    owner_id: str = "owner"
    owner_api_token: SecretStr | None = None

    otel_exporter_otlp_endpoint: str | None = None

    ollama_base_url: str = "http://localhost:11434"
    planner_model: str | None = None
    ollama_model: str | None = None

    @field_validator("app_timezone")
    @classmethod
    def _timezone_must_exist(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown timezone: {value}") from exc
        return value

    @field_validator("owner_api_token")
    @classmethod
    def _owner_token_must_be_long(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and len(value.get_secret_value()) < MIN_OWNER_TOKEN_LENGTH:
            raise ValueError(f"OWNER_API_TOKEN needs at least {MIN_OWNER_TOKEN_LENGTH} characters")
        return value

    @property
    def migration_url(self) -> SecretStr | None:
        """Owner connection for Alembic; falls back to DATABASE_URL until .env is upgraded."""
        return self.migration_database_url or self.database_url

    @property
    def otel_enabled(self) -> bool:
        return bool(self.otel_exporter_otlp_endpoint)

    def require_secret(self, name: str) -> str:
        """Return a secret's value or raise MissingSecretError (message names the setting only)."""
        if name not in type(self).model_fields:
            raise ValueError(f"unknown setting: {name}")
        value = getattr(self, name)
        if isinstance(value, SecretStr) and value.get_secret_value():
            return value.get_secret_value()
        raise MissingSecretError(f"required secret '{name}' is not set")


@lru_cache
def get_settings() -> Settings:
    return Settings()
