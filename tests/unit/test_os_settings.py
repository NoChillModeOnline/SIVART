import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from packages.core.settings import Settings


def make() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


def test_defaults_are_local_only_and_grant_no_repo_access() -> None:
    settings = make()
    assert settings.repo_root_paths == ()
    assert settings.allowed_host_list == ("localhost", "127.0.0.1", "::1")
    assert settings.artifact_root == Path("var/artifacts")
    assert settings.session_ttl_minutes == 480


def test_repo_roots_split_on_the_platform_path_separator(monkeypatch: pytest.MonkeyPatch) -> None:
    first, second = Path("alpha") / "one", Path("beta") / "two"
    monkeypatch.setenv("REPO_ROOTS", f" {first}{os.pathsep}{os.pathsep}{second} {os.pathsep}")
    assert make().repo_root_paths == (first, second)


def test_the_obsidian_vault_is_off_unless_it_names_an_existing_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert make().obsidian_vault_path is None
    monkeypatch.setenv("OBSIDIAN_VAULT", str(tmp_path / "missing"))
    assert make().obsidian_vault_path is None
    monkeypatch.setenv("OBSIDIAN_VAULT", f" {tmp_path} ")
    assert make().obsidian_vault_path == tmp_path


def test_allowed_hosts_are_normalised(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALLOWED_HOSTS", " LocalHost , [::1],127.0.0.1 ,, ")
    assert make().allowed_host_list == ("localhost", "::1", "127.0.0.1")


@pytest.mark.parametrize("minutes", ["1", "5000"])
def test_session_lifetime_is_bounded(monkeypatch: pytest.MonkeyPatch, minutes: str) -> None:
    monkeypatch.setenv("SESSION_TTL_MINUTES", minutes)
    with pytest.raises(ValidationError):
        make()


def test_the_local_model_default_uses_the_ipv4_loopback() -> None:
    assert make().ollama_base_url == "http://127.0.0.1:11434"
