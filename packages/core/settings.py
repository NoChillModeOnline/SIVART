import os
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_OWNER_TOKEN_LENGTH = 32
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class MissingSecretError(RuntimeError):
    """A required secret is not configured."""


def loopback_http_url(value: str) -> str | None:
    """The address without a trailing slash if it is plain http to this machine; else None."""
    raw = value.strip()
    try:
        parts = urlsplit(raw)
        ok = (
            parts.scheme == "http"
            and parts.hostname in LOOPBACK_HOSTS
            and parts.username is None
            and parts.port is not None
        )
    except ValueError:
        return None
    return raw.rstrip("/") if ok else None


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

    database_url: SecretStr | None = None  # runtime: the least-privilege application role
    migration_database_url: SecretStr | None = None  # owner role: Alembic and provisioning only

    anthropic_api_key: SecretStr | None = None
    discord_bot_token: SecretStr | None = None
    encryption_master_key: SecretStr | None = None

    # Single owner: the only identity allowed to decide approvals. No token = approval API off.
    owner_id: str = "owner"
    owner_api_token: SecretStr | None = None

    otel_exporter_otlp_endpoint: str | None = None

    ollama_base_url: str = "http://127.0.0.1:11434"
    planner_model: str | None = None
    ollama_model: str | None = None
    # Comma-separated models to try, in order, when ollama_model is not installed. Not secret.
    ollama_fallback_models: str = ""

    # Local speech-to-text (faster-whisper model name, e.g. base.en). Empty = voice input is off.
    # The model must already be on disk; the API never downloads it (scripts/fetch_stt_model.py).
    voice_stt_model: str = ""
    # Local Chatterbox text-to-speech server (OpenAI-compatible), loopback http only. Empty = the
    # Speak button uses the Windows voices instead. The voice is an OpenAI name (alloy, echo, ...)
    # or a voice saved on the server.
    voice_tts_url: str = ""
    voice_tts_voice: str = Field(default="alloy", pattern=r"^[A-Za-z0-9_-]{1,40}$")

    # SIVART OS. Skills may read only under repo_roots (separated like PATH); empty = none.
    repo_roots: str = ""
    # An Obsidian vault folder. Empty = the obsidian.* tools are off. Not a secret.
    obsidian_vault: str = ""
    artifact_root: Path = Path("var/artifacts")
    web_dist: Path = Path("apps/web/dist")  # the built GUI; served only if it exists
    # Hosts a browser session may reach the API as; guards against DNS rebinding.
    allowed_hosts: str = "localhost,127.0.0.1,[::1]"
    session_ttl_minutes: int = Field(default=480, ge=5, le=1440)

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
    def repo_root_paths(self) -> tuple[Path, ...]:
        parts = (part.strip() for part in self.repo_roots.split(os.pathsep))
        return tuple(Path(part) for part in parts if part)

    @property
    def obsidian_vault_path(self) -> Path | None:
        """The vault folder if one is set and exists; otherwise None (the tools stay off)."""
        value = self.obsidian_vault.strip()
        path = Path(value) if value else None
        return path if path is not None and path.is_dir() else None

    @property
    def voice_tts_base_url(self) -> str | None:
        """The speech server address if it is plain http to this machine; otherwise None (off)."""
        return loopback_http_url(self.voice_tts_url)

    @property
    def ollama_base_url_checked(self) -> str | None:
        """The Ollama address if it is plain http to this machine; otherwise None (Ollama off)."""
        return loopback_http_url(self.ollama_base_url)

    @property
    def ollama_fallback_model_list(self) -> tuple[str, ...]:
        names = (name.strip() for name in self.ollama_fallback_models.split(","))
        return tuple(dict.fromkeys(n for n in names if n and n != self.ollama_model))

    @property
    def allowed_host_list(self) -> tuple[str, ...]:
        hosts = (host.strip().strip("[]").lower() for host in self.allowed_hosts.split(","))
        return tuple(host for host in hosts if host)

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
