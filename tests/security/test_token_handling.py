"""Where calendar tokens live, what protects them, and proof that no secret leaks (ADR 0007).

The cache holds refresh tokens: anyone who can read it as the owner can read the owner's calendar.
Nothing here needs Microsoft, a keyring or a display.
"""

import base64
import io
import json
import logging
import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path, PureWindowsPath
from typing import Any, cast
from uuid import uuid4

import pytest
import structlog
from msal_extensions.persistence import BasePersistence  # pyright: ignore[reportMissingTypeStubs]

from packages.calendar.auth.microsoft import MicrosoftSignIn, MsalTokenSource
from packages.calendar.auth.microsoft import MsalTokenCache as TokenCache
from packages.calendar.auth.signins import PendingSignIns, SignInAttempts, SignInRequest
from packages.calendar.auth.tokens import (
    RefreshTokenVault,
    TokenCacheLocationError,
    default_cache_dir,
    forbidden_roots,
    open_persistence,
    resolve_cache_dir,
)
from packages.calendar.memory import InMemoryCalendarStore
from packages.core.settings import OUTLOOK_CALLBACK_PATH, Settings
from packages.observability.logging import configure_logging
from tests.skips import make_symlink

MARKER = "PLAINTEXT-TOKEN-MARKER-9f3a"  # pragma: allowlist secret
HOME = Path("/home/owner")


def add_token(cache: TokenCache, secret: str = MARKER) -> None:
    cast("Any", cache.msal_cache).add(token_event(secret))


def serialized(cache: TokenCache) -> str:
    return str(cast("Any", cache.msal_cache).serialize())


def token_event(secret: str = MARKER) -> dict[str, Any]:
    uid, utid = "uid-1", "tenant-1"
    client_info = base64.urlsafe_b64encode(json.dumps({"uid": uid, "utid": utid}).encode()).decode()
    return {
        "client_id": "client-1",
        "scope": ["Calendars.ReadBasic"],
        "token_endpoint": "https://login.test/token",
        "response": {
            "access_token": secret,
            "refresh_token": secret + "-refresh",
            "expires_in": 3600,
            "token_type": "Bearer",
            "client_info": client_info.rstrip("="),
        },
        "data": {},
    }


class FakePersistence(BasePersistence):  # pyright: ignore[reportUntypedBaseClass]
    """An in-memory stand-in for DPAPI or Keychain persistence: it stores whatever it is given."""

    def __init__(self, location: str) -> None:
        self._location = location
        self.saved: list[str] = []

    def save(self, content: str) -> None:
        self.saved.append(content)

    def load(self) -> str:
        return self.saved[-1] if self.saved else ""

    def time_last_modified(self) -> float:
        return float(len(self.saved))

    def get_location(self) -> str:
        return self._location


def unavailable(location: str) -> BasePersistence:
    raise RuntimeError("libsecret did not perform properly: headless mode is not supported")


# --- where the cache may live ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("platform", "env", "expected"),
    [
        (
            "win32",
            {"LOCALAPPDATA": "C:/Users/o/AppData/Local"},
            Path("C:/Users/o/AppData/Local/sivart"),
        ),
        ("win32", {}, HOME / "AppData" / "Local" / "sivart"),
        ("darwin", {}, HOME / "Library" / "Application Support" / "sivart"),
        ("linux", {"XDG_STATE_HOME": "/home/owner/state"}, Path("/home/owner/state/sivart")),
        ("linux", {}, HOME / ".local" / "state" / "sivart"),
        ("linux", {"XDG_STATE_HOME": "relative/dir"}, HOME / ".local" / "state" / "sivart"),
        ("freebsd", {}, HOME / ".local" / "state" / "sivart"),
    ],
)
def test_the_default_folder_is_per_user_on_each_platform(
    platform: str, env: Mapping[str, str], expected: Path
) -> None:
    assert default_cache_dir(platform, env, HOME) == expected


def test_an_xdg_state_home_is_read_as_a_posix_path_whatever_the_host_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # On a Windows host `Path("/home/owner/state").is_absolute()` is False (no drive letter), which
    # made the linux branch ignore XDG_STATE_HOME there. The value is a POSIX path whichever machine
    # runs this, so its absoluteness must not depend on the host. PureWindowsPath stands in for it.
    monkeypatch.setattr("packages.calendar.auth.tokens.Path", PureWindowsPath)

    chosen = default_cache_dir("linux", {"XDG_STATE_HOME": "/home/owner/state"}, HOME)

    assert chosen == PureWindowsPath("/home/owner/state/sivart")
    relative = default_cache_dir("linux", {"XDG_STATE_HOME": "relative/dir"}, HOME)
    assert relative == HOME / ".local" / "state" / "sivart"  # still refused: not absolute


def test_a_configured_folder_outside_every_protected_root_is_accepted(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    elsewhere = tmp_path / "private" / "cache"
    repo.mkdir()

    chosen = resolve_cache_dir(
        str(elsewhere), platform="linux", env={}, home=HOME, forbidden=[repo]
    )

    assert chosen == elsewhere.resolve()


@pytest.mark.parametrize("inside", ["", "sub", "a/b/c"])
def test_a_cache_folder_inside_the_repo_or_an_approved_root_is_refused(
    tmp_path: Path, inside: str
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    target = repo / inside if inside else repo

    with pytest.raises(TokenCacheLocationError) as raised:
        resolve_cache_dir(str(target), platform="linux", env={}, home=HOME, forbidden=[repo])

    assert str(repo) not in str(raised.value)  # the message never carries a path
    assert str(raised.value) == "token cache location is not allowed"


def test_a_symlink_into_the_repo_is_resolved_and_refused(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "inner").mkdir(parents=True)
    link = tmp_path / "innocent-looking"
    make_symlink(link, repo / "inner", directory=True)  # fails in CI if the host cannot link

    with pytest.raises(TokenCacheLocationError):
        resolve_cache_dir(str(link), platform="linux", env={}, home=HOME, forbidden=[repo])


def test_a_dotdot_path_that_climbs_back_into_the_repo_is_refused(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    sneaky = tmp_path / "elsewhere" / ".." / "repo" / "cache"

    with pytest.raises(TokenCacheLocationError):
        resolve_cache_dir(str(sneaky), platform="linux", env={}, home=HOME, forbidden=[repo])


def test_a_relative_folder_is_resolved_against_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)

    with pytest.raises(TokenCacheLocationError):  # the working directory is itself protected
        resolve_cache_dir(
            "cache", platform="linux", env={}, home=HOME, forbidden=forbidden_roots(_settings())
        )


def test_the_default_folder_is_checked_too_so_a_home_inside_the_repo_is_refused(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    fake_home = repo / "home"
    fake_home.mkdir(parents=True)

    with pytest.raises(TokenCacheLocationError):
        resolve_cache_dir("", platform="linux", env={}, home=fake_home, forbidden=[repo])


def _settings(**values: str) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def test_the_protected_roots_cover_the_repo_the_working_directory_and_every_configured_folder(
    tmp_path: Path,
) -> None:
    roots = forbidden_roots(
        _settings(
            repo_roots=os.pathsep.join([str(tmp_path / "r1"), str(tmp_path / "r2")]),
            artifact_root=str(tmp_path / "artifacts"),
            web_dist=str(tmp_path / "dist"),
        )
    )

    resolved = {root.resolve() for root in roots}
    repo = Path(__file__).resolve().parents[2]
    assert repo in resolved
    assert Path.cwd().resolve() in resolved
    for name in ("r1", "r2", "artifacts", "dist"):
        assert (tmp_path / name).resolve() in resolved


def test_an_obsidian_vault_is_protected_too(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()

    roots = forbidden_roots(_settings(obsidian_vault=str(vault)))

    assert vault.resolve() in {root.resolve() for root in roots}
    with pytest.raises(TokenCacheLocationError):
        resolve_cache_dir(
            str(vault / "cache"), platform="linux", env={}, home=HOME, forbidden=roots
        )


def test_the_real_default_folder_on_this_machine_is_outside_the_repo() -> None:
    chosen = resolve_cache_dir(
        "",
        platform=sys.platform,
        env=os.environ,
        home=Path.home(),
        forbidden=forbidden_roots(_settings()),
    )

    repo = Path(__file__).resolve().parents[2]
    assert not chosen.is_relative_to(repo)


# --- what protects it -----------------------------------------------------------------------------


def test_with_no_encryption_the_cache_stays_in_memory_and_nothing_is_written(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "sivart"

    cache = TokenCache.build(folder, persistence_factory=unavailable)
    add_token(cache)

    assert cache.status.persisted is False
    assert cache.status.reason == "encryption_unavailable"
    assert not folder.exists()  # not even the folder: nothing is persisted without protection
    assert MARKER in serialized(cache)  # still usable for this run, in memory only


def test_with_encryption_the_cache_writes_through_the_protected_store_and_nowhere_else(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "sivart"
    created: list[FakePersistence] = []

    def factory(location: str) -> BasePersistence:
        persistence = FakePersistence(location)
        created.append(persistence)
        return persistence

    cache = TokenCache.build(folder, persistence_factory=factory)
    add_token(cache)

    assert cache.status.persisted is True
    assert cache.status.reason == "encrypted"
    (persistence,) = created
    assert Path(persistence.get_location()).parent == folder  # the file lives in the chosen folder
    assert any(MARKER in saved for saved in persistence.saved)  # handed to the protection layer
    assert [
        p for p in folder.rglob("*") if p.is_file() and MARKER in p.read_text("utf-8", "ignore")
    ] == []


@pytest.mark.skipif(
    sys.platform == "win32", reason="NTFS ignores POSIX modes; the user profile ACL applies"
)
def test_the_cache_folder_is_private_to_the_owner(tmp_path: Path) -> None:
    folder = tmp_path / "sivart"

    TokenCache.build(folder, persistence_factory=lambda location: FakePersistence(location))

    assert folder.stat().st_mode & 0o777 == 0o700


@pytest.mark.skipif(sys.platform != "win32", reason="Windows ACL inheritance")
def test_on_windows_the_token_folder_inherits_the_profile_permissions(tmp_path: Path) -> None:
    # A mode of 0o700 gives the folder its own ACL with no entry for the user, so a token file
    # saved by an elevated process could not be read by the normal API.
    folder = tmp_path / "sivart"

    open_persistence(folder, "tokens", lambda location: FakePersistence(location))

    listed = subprocess.run(  # noqa: S603  # fixed argv, our own temp folder
        [str(Path(os.environ["SYSTEMROOT"]) / "System32" / "icacls.exe"), str(folder)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "(I)" in listed


def test_an_unreadable_token_store_is_logged_by_type_only() -> None:
    class Unreadable(FakePersistence):
        def load(self) -> str:
            raise PermissionError("C:/secret/path")

    vault = RefreshTokenVault(Unreadable("tokens"))

    with structlog.testing.capture_logs() as logs, pytest.raises(PermissionError):
        vault.get("anything")

    assert logs == [
        {
            "event": "calendar.token_store_unreadable",
            "log_level": "warning",
            "error_type": "PermissionError",
        }
    ]


def test_the_real_platform_store_never_leaves_a_plaintext_token_on_disk(tmp_path: Path) -> None:
    # On the owner's Windows machine this is DPAPI; on headless Linux (and CI) it is memory-only;
    # on a Linux desktop it is libsecret. In every case the folder must never hold the token.
    folder = tmp_path / "sivart"

    cache = TokenCache.build(folder)
    add_token(cache)

    files: list[Path] = list(folder.rglob("*")) if folder.exists() else []
    leaked = [p for p in files if p.is_file() and MARKER.encode() in p.read_bytes()]
    assert leaked == []
    assert cache.status.persisted in (True, False)  # reported honestly either way


def test_an_in_memory_cache_is_reported_as_not_persisted() -> None:
    cache = TokenCache.in_memory()

    assert (cache.status.persisted, cache.status.reason) == (False, "memory_only")


# --- nothing secret leaks -------------------------------------------------------------------------


class _Msal:
    """Just enough of MSAL for a sign-in, with tokens whose text we can search for."""

    def initiate_auth_code_flow(
        self,
        scopes: list[str],
        redirect_uri: str | None = None,
        state: str | None = None,
        prompt: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        return {
            "state": "state-xyz",
            "code_verifier": "VERIFIER-SECRET-77",
            "auth_uri": "https://login.test/a?state=state-xyz&code_challenge=abc",
        }

    def acquire_token_by_auth_code_flow(
        self,
        auth_code_flow: dict[str, Any],
        auth_response: dict[str, Any],
        scopes: list[str] | None = None,
    ) -> dict[str, Any]:
        return {
            "access_token": "ACCESS-SECRET-88",
            "id_token_claims": {"tid": "t-1"},
            "client_info": base64.urlsafe_b64encode(b'{"uid":"u","utid":"t-1"}').decode(),
        }

    def get_accounts(self, username: str | None = None) -> list[dict[str, Any]]:
        return [{"home_account_id": "u.t-1"}]

    def acquire_token_silent_with_error(
        self, scopes: list[str], account: dict[str, Any] | None = None, **kwargs: Any
    ) -> dict[str, Any]:
        return {"access_token": "ACCESS-SECRET-88"}

    def remove_account(self, account: dict[str, Any]) -> None:
        return None


async def test_a_full_sign_in_and_token_use_leaves_no_secret_in_logs_or_reprs(
    capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    from datetime import UTC, datetime

    buffer = io.StringIO()
    configure_logging(stream=buffer)
    caplog.set_level(logging.DEBUG)
    store = InMemoryCalendarStore()
    clock = lambda: datetime(2026, 11, 16, tzinfo=UTC)  # noqa: E731
    pending = PendingSignIns(clock)
    attempts = SignInAttempts(clock)
    client = _Msal()
    signin = MicrosoftSignIn(
        client=client,
        store=store,
        pending=pending,
        attempts=attempts,
        redirect_uri=f"http://127.0.0.1:8765{OUTLOOK_CALLBACK_PATH}",
        clock=clock,
    )
    tokens = MsalTokenSource(client, store)

    started = await signin.start(SignInRequest(label="Work", kind="work"))
    outcome = await signin.complete({"code": "AUTHCODE-SECRET-55", "state": "state-xyz"})
    assert outcome.connection_id is not None
    token = await tokens.access_token(outcome.connection_id)
    await signin.disconnect(outcome.connection_id)

    assert token == "ACCESS-SECRET-88"  # pragma: allowlist secret
    structlog.get_logger().info("done", outcome=repr(outcome), started=repr(started))
    everything = " ".join(
        [
            buffer.getvalue(),
            capsys.readouterr().out,
            capsys.readouterr().err,
            caplog.text,
            repr(started),
            repr(outcome),
            repr(signin),
            repr(tokens),
            repr(pending),
            repr(attempts),
            repr(attempts.recent()),
        ]
    )
    for secret in ("VERIFIER-SECRET-77", "ACCESS-SECRET-88", "AUTHCODE-SECRET-55", "state-xyz"):
        assert secret not in everything


def test_the_module_errors_carry_a_fixed_text_and_never_a_path_or_token() -> None:
    import packages.calendar.auth.tokens as auth

    for name in ("TokenCacheLocationError",):
        error = getattr(auth, name)()
        assert str(error) == "token cache location is not allowed"
    assert str(uuid4()) not in str(auth.TokenCacheLocationError())


def test_google_refresh_tokens_go_only_through_the_encrypted_store(tmp_path: Path) -> None:
    stored: list[FakePersistence] = []

    def factory(location: str) -> BasePersistence:
        stored.append(FakePersistence(location))
        return stored[-1]

    vault = RefreshTokenVault(open_persistence(tmp_path / "tokens", "google.tokens", factory))
    vault.put("conn-1", MARKER)

    assert vault.status.persisted
    assert vault.get("conn-1") == MARKER
    assert stored[0].saved  # written through the protected store
    assert not any(
        MARKER in p.read_text(errors="ignore") for p in tmp_path.rglob("*") if p.is_file()
    )
    vault.remove("conn-1")
    assert vault.get("conn-1") is None


def test_without_encryption_google_tokens_stay_in_memory_and_nothing_is_written(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "tokens"
    vault = RefreshTokenVault(open_persistence(folder, "google.tokens", unavailable))

    vault.put("conn-1", MARKER)

    assert vault.get("conn-1") == MARKER
    assert vault.status.reason == "memory_only"
    assert not folder.exists()
