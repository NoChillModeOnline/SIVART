"""Sign-in app credentials the owner pastes into Integrations instead of editing `.env` (ADR 0008).

An Outlook credential is one Entra application id plus an optional tenant; a Google credential is
a Desktop client id and its secret. Each value is checked before it is kept and checked again
when read back. They are kept
through the same encrypted per-user store as the calendar tokens (`msal-extensions`: DPAPI,
Keychain or libsecret), outside the repo and every approved root. Where the platform offers none
they stay in memory only, so a restart means entering them again; there is no plaintext fallback.
Nothing here logs or returns a value, and a secret is a `SecretStr` from the moment it is accepted.
"""

import re
from typing import Literal

from pydantic import SecretStr

from packages.calendar.auth.tokens import RefreshTokenVault, TokenCacheStatus
from packages.core.settings import entra_client_id, entra_tenant

OUTLOOK_ID = "outlook.client_id"
OUTLOOK_TENANT = "outlook.tenant"
GOOGLE_ID = "google.client_id"
GOOGLE_SECRET = "google.client_secret"  # noqa: S105  # pragma: allowlist secret  (a key name)

_GOOGLE_CLIENT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,150}\.apps\.googleusercontent\.com")
_GOOGLE_CLIENT_SECRET = re.compile(r"[A-Za-z0-9_-]{8,128}")

ClientProvider = Literal["outlook", "google"]


def checked_outlook_id(value: object) -> str | None:
    """The Entra application id (a GUID), trimmed; None if it is anything else."""
    return entra_client_id(value)


def checked_tenant(value: object) -> str | None:
    """A directory (tenant) id or common/organizations/consumers, lowercased; None otherwise."""
    return entra_tenant(value)


def checked_google_id(value: object) -> str | None:
    """A Google OAuth client id (`...apps.googleusercontent.com`), trimmed; None otherwise."""
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped if _GOOGLE_CLIENT_ID.fullmatch(stripped) else None


def checked_google_secret(value: object) -> SecretStr | None:
    """A Google client secret: one plain word of 8 to 128 characters; None otherwise."""
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return SecretStr(stripped) if _GOOGLE_CLIENT_SECRET.fullmatch(stripped) else None


class SavedClients:
    """The credentials the owner saved, kept in a `RefreshTokenVault` (encrypted, else memory)."""

    def __init__(self, vault: RefreshTokenVault) -> None:
        self._vault = vault

    @property
    def status(self) -> TokenCacheStatus:
        return self._vault.status

    def outlook(self) -> str | None:
        return checked_outlook_id(self._vault.get(OUTLOOK_ID))

    def tenant(self) -> str | None:
        return checked_tenant(self._vault.get(OUTLOOK_TENANT))

    def google(self) -> tuple[str, SecretStr] | None:
        client_id = checked_google_id(self._vault.get(GOOGLE_ID))
        secret = checked_google_secret(self._vault.get(GOOGLE_SECRET))
        return None if client_id is None or secret is None else (client_id, secret)

    def save_outlook(self, client_id: str, tenant: str | None = None) -> None:
        """The tenant first, the id last (as for Google); saving without a tenant forgets one."""
        if tenant is None:
            self._vault.remove(OUTLOOK_TENANT)
        else:
            self._vault.put(OUTLOOK_TENANT, tenant)
        self._vault.put(OUTLOOK_ID, client_id)

    def save_google(self, client_id: str, secret: str) -> None:
        self._vault.put(GOOGLE_SECRET, secret)  # the id last: half a pair never counts
        self._vault.put(GOOGLE_ID, client_id)

    def clear(self, provider: ClientProvider) -> None:
        if provider == "outlook":
            self._vault.remove(OUTLOOK_ID)
            self._vault.remove(OUTLOOK_TENANT)
        else:
            self._vault.remove(GOOGLE_ID)
            self._vault.remove(GOOGLE_SECRET)
