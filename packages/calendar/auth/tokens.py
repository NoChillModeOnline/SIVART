"""Where calendar tokens live: one per-user folder outside the repo, encrypted by the platform.

Microsoft's MSAL cache and Google's refresh tokens are both kept through `msal-extensions` (Windows
DPAPI, macOS Keychain, Linux libsecret). Where none is available they stay in memory only, so a
restart means signing in again; there is no plaintext fallback. Nothing here logs a path or token.
"""

import contextlib
import json
import os
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal, cast

import msal_extensions  # pyright: ignore[reportMissingTypeStubs]
import structlog
from msal_extensions.persistence import (  # pyright: ignore[reportMissingTypeStubs]
    BasePersistence,
    PersistenceNotFound,
)
from pydantic import TypeAdapter

from packages.core.settings import Settings

CacheReason = Literal["encrypted", "encryption_unavailable", "memory_only"]
_TOKENS = TypeAdapter(dict[str, str])
log = structlog.get_logger(__name__)


class TokenCacheLocationError(Exception):
    """The token folder is somewhere it must not be. The text never carries a path."""

    def __init__(self) -> None:
        super().__init__("token cache location is not allowed")


@dataclass(frozen=True)
class TokenCacheStatus:
    persisted: bool
    reason: CacheReason


def default_cache_dir(platform: str, env: Mapping[str, str], home: Path) -> Path:
    """The per-user folder on each platform. Derived by hand: no extra dependency."""
    if platform == "win32":
        base = env.get("LOCALAPPDATA")
        return (Path(base) if base else home / "AppData" / "Local") / "sivart"
    if platform == "darwin":
        return home / "Library" / "Application Support" / "sivart"
    xdg = env.get("XDG_STATE_HOME")
    # XDG_STATE_HOME is a POSIX path whichever machine evaluates it.
    if xdg and PurePosixPath(xdg).is_absolute():
        return Path(xdg) / "sivart"
    return home / ".local" / "state" / "sivart"


def forbidden_roots(settings: Settings) -> tuple[Path, ...]:
    """Folders tokens must never be inside: the repo, the working directory, and every folder the
    application reads from or writes to."""
    repo = Path(__file__).resolve().parents[3]
    roots = [repo, Path.cwd(), *settings.repo_root_paths, settings.artifact_root, settings.web_dist]
    vault = settings.obsidian_vault_path
    if vault is not None:
        roots.append(vault)
    return tuple(roots)


def resolve_cache_dir(
    configured: str,
    *,
    platform: str,
    env: Mapping[str, str],
    home: Path,
    forbidden: Sequence[Path],
) -> Path:
    """The token folder, or TokenCacheLocationError if it is inside a forbidden root. Symlinks and
    `..` are resolved first, so a path cannot hide a location inside the repo."""
    raw = configured.strip()
    candidate = Path(raw) if raw else default_cache_dir(platform, env, home)
    resolved = candidate.resolve()
    for root in forbidden:
        protected = Path(root).resolve()
        if resolved == protected or resolved.is_relative_to(protected):
            raise TokenCacheLocationError
    return resolved


def platform_persistence(location: str) -> BasePersistence:
    """The platform's encrypted store; raises where there is none."""
    built = msal_extensions.build_encrypted_persistence(location)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    return cast("BasePersistence", built)


def open_persistence(
    directory: Path, filename: str, factory: Callable[[str], BasePersistence]
) -> BasePersistence | None:
    """An encrypted persistence in `directory`, or None where encryption is unavailable (in which
    case nothing is written, not even the folder)."""
    existed = directory.exists()
    try:
        if os.name == "posix":
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            directory.chmod(0o700)
        else:
            # No mode on Windows: 0o700 replaces the profile ACL with one that leaves the user out,
            # so a file saved by an elevated process could not be read by the normal one.
            directory.mkdir(parents=True, exist_ok=True)
        return factory(str(directory / filename))
    except Exception:
        if not existed:
            with contextlib.suppress(OSError):
                directory.rmdir()
        return None


class RefreshTokenVault:
    """Refresh tokens by connection id, encrypted on disk when the platform allows, else in memory.

    Used for Google. Thread-safe; values are never logged, returned to a route or stored in the DB.
    """

    def __init__(self, persistence: BasePersistence | None) -> None:
        self._persistence = persistence
        self._memory: dict[str, str] = {}
        self._lock = threading.Lock()

    @property
    def status(self) -> TokenCacheStatus:
        if self._persistence is None:
            return TokenCacheStatus(persisted=False, reason="memory_only")
        return TokenCacheStatus(persisted=True, reason="encrypted")

    def _load(self) -> dict[str, str]:
        if self._persistence is None:
            return dict(self._memory)
        try:
            raw = self._persistence.load()
        except (FileNotFoundError, PersistenceNotFound):
            return {}
        except Exception as exc:  # the type only: the text can carry a path
            log.warning("calendar.token_store_unreadable", error_type=type(exc).__name__)
            raise
        return _TOKENS.validate_json(raw) if raw else {}

    def _save(self, tokens: dict[str, str]) -> None:
        if self._persistence is None:
            self._memory = tokens
        else:
            self._persistence.save(json.dumps(tokens))

    def get(self, key: str) -> str | None:
        with self._lock:
            return self._load().get(key)

    def put(self, key: str, token: str) -> None:
        with self._lock:
            tokens = self._load()
            tokens[key] = token
            self._save(tokens)

    def remove(self, key: str) -> None:
        with self._lock:
            tokens = self._load()
            if tokens.pop(key, None) is not None:
                self._save(tokens)
