import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_OWNER_TOKEN_LENGTH = 32
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

# Outlook sign-in (docs/adr/0006). Microsoft matches the redirect URI's path exactly (the port is
# ignored for loopback), so this path is registered once in the Entra app and never changed.
OUTLOOK_CALLBACK_PATH = "/integrations/outlook/callback"
_GUID = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")


def entra_client_id(value: object) -> str | None:
    """`value` trimmed, if it is a well-formed GUID (an Entra application id); otherwise None."""
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped if _GUID.fullmatch(stripped) else None


_AUTHORITY_HOST = "login.microsoftonline.com"
_AUTHORITY_TENANTS = frozenset({"common", "organizations", "consumers"})


class MissingSecretError(RuntimeError):
    """A required secret is not configured."""


def loopback_http_url(value: str) -> str | None:
    """The address without a trailing slash if it is plain http to this machine; else None."""
    raw = value.strip(" ")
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


MAX_SHARED_MAILBOXES = 10
# A plain SMTP address. Narrower than the RFC on purpose: it becomes one Graph path segment, so no
# `/ ? # % \ : ;`, quotes, spaces or unicode can get through, and nothing needs escaping.
_MAILBOX = re.compile(r"[A-Za-z0-9._-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63})+")


def outlook_mailbox(value: str) -> str | None:
    """A shared mailbox address, lowercased, if it is a plain SMTP address; otherwise None."""
    raw = value.strip(" ")
    return raw.lower() if len(raw) <= 254 and _MAILBOX.fullmatch(raw) else None


def outlook_authority_url(value: str) -> str | None:
    """The authority without a trailing slash if it is Microsoft's sign-in host with a tenant."""
    raw = value.strip(" ")
    try:
        parts = urlsplit(raw)
        tenant = parts.path.strip("/")
        ok = (
            parts.scheme == "https"
            and parts.hostname == _AUTHORITY_HOST
            and parts.port is None
            and parts.username is None
            and not parts.query
            and not parts.fragment
            and parts.path == f"/{tenant}" + ("/" if parts.path.endswith("/") else "")
            and (tenant in _AUTHORITY_TENANTS or _GUID.fullmatch(tenant) is not None)
        )
    except ValueError:
        return None
    return raw.rstrip("/") if ok else None


OUTLOOK_DEFAULT_AUTHORITY = f"https://{_AUTHORITY_HOST}/common"


def entra_tenant(value: object) -> str | None:
    """A directory (tenant) id or `common`/`organizations`/`consumers`, trimmed and lowercased;
    None for anything else. It becomes one path segment of Microsoft's sign-in address."""
    if not isinstance(value, str):
        return None
    tenant = value.strip().lower()
    return tenant if tenant in _AUTHORITY_TENANTS or _GUID.fullmatch(tenant) else None


def outlook_redirect_url(value: str) -> str | None:
    """The redirect URI if it is loopback http with a port and exactly the callback path."""
    raw = value.strip(" ")
    checked = loopback_http_url(raw)
    if checked is None:
        return None
    parts = urlsplit(checked)
    ok = (
        # 127.0.0.1 only. Not ::1 (Microsoft does not support it), and not `localhost`: the callback
        # listener binds IPv4 127.0.0.1, and a browser may resolve `localhost` to ::1 first.
        parts.hostname == "127.0.0.1"
        and parts.path == OUTLOOK_CALLBACK_PATH
        and not parts.query
        and not parts.fragment
        and raw == checked  # no trailing slash, no stray whitespace
    )
    return checked if ok else None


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

    # Outlook calendar sign-in (docs/adr/0006). The client id of the owner's Entra app registration
    # is not a secret (there is no client secret: this is a public client). Empty = sign-in is off
    # and accounts show as disconnected with setup steps. The cache dir defaults to a per-user
    # folder outside the repo.
    outlook_client_id: str = ""
    outlook_authority: str = "https://login.microsoftonline.com/common"
    outlook_redirect_uri: str = f"http://127.0.0.1:8765{OUTLOOK_CALLBACK_PATH}"
    outlook_token_cache_dir: str = ""
    # Exchange Online shared calendars (ADR 0006). Off unless this lists mailboxes the owner
    # has been granted access to (comma-separated SMTP addresses, work or school accounts only). Any
    # invalid entry, or more than MAX_SHARED_MAILBOXES, turns the feature off rather than guessing.
    outlook_shared_mailboxes: str = ""
    icloud_outlook_store_id: str = ""
    google_calendar_client_id: str = ""
    google_calendar_client_secret: SecretStr | None = None
    # Lets the owner API create labelled demo calendar accounts (fake provider, sample events).
    # Off by default: sample data never appears beside real accounts unless it is switched on.
    demo_calendar_enabled: bool = False
    # Minutes between automatic refreshes of live calendar accounts. 0 = off (the default); a
    # positive value is raised to 5. Refreshes run through the gate and executor like a manual sync.
    calendar_auto_refresh_minutes: int = Field(default=0, ge=0, le=1440)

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
    def outlook_client_id_checked(self) -> str | None:
        """The Entra application id if it is a well-formed GUID; otherwise None (sign-in off)."""
        return entra_client_id(self.outlook_client_id)

    @property
    def outlook_authority_checked(self) -> str | None:
        return outlook_authority_url(self.outlook_authority)

    @property
    def outlook_redirect_uri_checked(self) -> str | None:
        return outlook_redirect_url(self.outlook_redirect_uri)

    @property
    def outlook_callback_port(self) -> int | None:
        """The port the sign-in callback listens on: the redirect URI's port, if it is valid."""
        checked = self.outlook_redirect_uri_checked
        return None if checked is None else urlsplit(checked).port

    @property
    def outlook_shared_mailbox_list(self) -> tuple[str, ...]:
        """The checked shared mailboxes, de-duplicated; empty (feature off) if any entry is bad."""
        parts = [p for p in self.outlook_shared_mailboxes.split(",") if p.strip()]
        checked = [outlook_mailbox(p) for p in parts]
        if len(checked) > MAX_SHARED_MAILBOXES or any(m is None for m in checked):
            return ()
        return tuple(dict.fromkeys(m for m in checked if m is not None))

    @property
    def outlook_configured(self) -> bool:
        """True only when the client id, authority and redirect URI are all valid."""
        return (
            self.outlook_client_id_checked is not None
            and self.outlook_authority_checked is not None
            and self.outlook_redirect_uri_checked is not None
        )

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
