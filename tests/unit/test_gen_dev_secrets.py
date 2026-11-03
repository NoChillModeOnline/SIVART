import stat
import sys
from pathlib import Path

import pytest

from scripts import gen_dev_secrets

TEMPLATE = (
    "APP_NAME=sivart\n"
    "POSTGRES_PASSWORD=\n"
    "DATABASE_URL=\n"
    "MIGRATION_DATABASE_URL=\n"
    "APP_DB_PASSWORD=\n"
    "OPENAI_API_KEY=\n"
)
OWNER_PASSWORD = "owner-pw-0123456789abcdef"  # pragma: allowlist secret
OWNER_URL = "postgresql+asyncpg://" + "sivart:" + OWNER_PASSWORD + "@localhost:5432/sivart"
LEGACY_ENV = (
    "APP_NAME=sivart\n"
    f"POSTGRES_PASSWORD={OWNER_PASSWORD}\n"
    f"DATABASE_URL={OWNER_URL}\n"
    "OPENAI_API_KEY=keep-me\n"
)


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    template = tmp_path / ".env.example"
    template.write_text(TEMPLATE)
    monkeypatch.setattr(gen_dev_secrets, "ROOT", tmp_path)
    monkeypatch.setattr(gen_dev_secrets, "TARGET", tmp_path / ".env")
    monkeypatch.setattr(gen_dev_secrets, "TEMPLATES", (template,))
    return tmp_path


def read_env(path: Path) -> dict[str, str]:
    pairs = (line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)
    return {key: value for key, value in pairs if not key.startswith("#")}


def mode_of(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def assert_owner_only(path: Path) -> None:
    # Windows reports 0o666 for every file: access there is governed by ACLs, not POSIX modes.
    if sys.platform != "win32":
        assert mode_of(path) == 0o600


def test_creates_env_with_owner_only_permissions(workspace: Path) -> None:
    assert gen_dev_secrets.main([]) == 0

    assert_owner_only(workspace / ".env")


def test_fills_generated_values_and_leaves_external_credentials_blank(workspace: Path) -> None:
    gen_dev_secrets.main([])

    env = read_env(workspace / ".env")
    assert len(env["POSTGRES_PASSWORD"]) >= 32
    assert env["OPENAI_API_KEY"] == ""


def test_app_and_owner_get_separate_credentials(workspace: Path) -> None:
    gen_dev_secrets.main([])

    env = read_env(workspace / ".env")
    assert env["POSTGRES_PASSWORD"] in env["MIGRATION_DATABASE_URL"]
    assert env["DATABASE_URL"].startswith("postgresql+asyncpg://sivart_app:")
    assert env["APP_DB_PASSWORD"] in env["DATABASE_URL"]
    assert env["APP_DB_PASSWORD"] != env["POSTGRES_PASSWORD"]
    assert env["POSTGRES_PASSWORD"] not in env["DATABASE_URL"]


def test_generated_keys_missing_from_the_template_are_appended(workspace: Path) -> None:
    (workspace / ".env.example").write_text("APP_NAME=sivart\nDATABASE_URL=\n")

    gen_dev_secrets.main([])

    env = read_env(workspace / ".env")
    assert env["MIGRATION_DATABASE_URL"]
    assert env["APP_DB_PASSWORD"]


def test_never_overwrites_an_existing_env(workspace: Path) -> None:
    existing = workspace / ".env"
    existing.write_text("KEEP=me\n")

    assert gen_dev_secrets.main([]) == 0

    assert existing.read_text() == "KEEP=me\n"


def test_refuses_to_write_through_a_dangling_symlink(workspace: Path) -> None:
    victim = workspace / "created-by-attacker.txt"
    (workspace / ".env").symlink_to(victim)

    assert gen_dev_secrets.main([]) == 0

    assert not victim.exists()


def test_refuses_to_write_through_a_symlink(workspace: Path) -> None:
    victim = workspace / "victim.txt"
    victim.write_text("original")
    (workspace / ".env").symlink_to(victim)

    assert gen_dev_secrets.main([]) == 0

    assert victim.read_text() == "original"


def test_upgrade_moves_the_owner_url_and_switches_the_app_to_its_own_role(
    workspace: Path,
) -> None:
    target = workspace / ".env"
    target.write_text(LEGACY_ENV)
    target.chmod(0o600)

    assert gen_dev_secrets.main(["--upgrade"]) == 0

    env = read_env(target)
    assert env["MIGRATION_DATABASE_URL"] == OWNER_URL
    assert env["DATABASE_URL"].startswith("postgresql+asyncpg://sivart_app:")
    assert env["DATABASE_URL"].endswith("@localhost:5432/sivart")
    assert env["APP_DB_PASSWORD"] in env["DATABASE_URL"]
    assert OWNER_PASSWORD not in env["DATABASE_URL"]
    assert env["POSTGRES_PASSWORD"] == OWNER_PASSWORD
    assert env["OPENAI_API_KEY"] == "keep-me"  # pragma: allowlist secret
    assert_owner_only(target)


def test_upgrade_is_idempotent(workspace: Path) -> None:
    target = workspace / ".env"
    target.write_text(LEGACY_ENV)
    gen_dev_secrets.main(["--upgrade"])
    first = target.read_text()

    assert gen_dev_secrets.main(["--upgrade"]) == 0

    assert target.read_text() == first


def test_upgrade_needs_an_existing_env(workspace: Path) -> None:
    assert gen_dev_secrets.main(["--upgrade"]) == 1
    assert not (workspace / ".env").exists()


def test_upgrade_needs_a_database_url_to_start_from(workspace: Path) -> None:
    target = workspace / ".env"
    target.write_text("APP_NAME=sivart\nDATABASE_URL=\n")

    assert gen_dev_secrets.main(["--upgrade"]) == 1

    assert target.read_text() == "APP_NAME=sivart\nDATABASE_URL=\n"


def test_upgrade_refuses_a_symlinked_env(workspace: Path) -> None:
    victim = workspace / "victim.txt"
    victim.write_text(LEGACY_ENV)
    (workspace / ".env").symlink_to(victim)

    assert gen_dev_secrets.main(["--upgrade"]) == 1

    assert victim.read_text() == LEGACY_ENV


def test_new_env_gets_an_owner_api_token(workspace: Path) -> None:
    gen_dev_secrets.main([])

    assert len(read_env(workspace / ".env")["OWNER_API_TOKEN"]) >= 32


def test_upgrade_adds_an_owner_api_token_without_touching_the_database_urls(
    workspace: Path,
) -> None:
    target = workspace / ".env"
    target.write_text(LEGACY_ENV)
    gen_dev_secrets.main(["--upgrade"])
    lines = target.read_text().splitlines()
    target.write_text("\n".join(x for x in lines if not x.startswith("OWNER_API_TOKEN=")) + "\n")
    before = read_env(target)
    assert "OWNER_API_TOKEN" not in before

    assert gen_dev_secrets.main(["--upgrade"]) == 0

    after = read_env(target)
    assert len(after["OWNER_API_TOKEN"]) >= 32
    assert after["DATABASE_URL"] == before["DATABASE_URL"]
    assert after["MIGRATION_DATABASE_URL"] == before["MIGRATION_DATABASE_URL"]
    assert_owner_only(target)


def test_generated_urls_use_the_ipv4_loopback_not_localhost(workspace: Path) -> None:
    # On Windows a refused ::1 connect takes about 2 seconds, so "localhost" slows every connection.
    gen_dev_secrets.main([])

    env = read_env(workspace / ".env")
    assert "@127.0.0.1:5432/" in env["DATABASE_URL"]
    assert "@127.0.0.1:5432/" in env["MIGRATION_DATABASE_URL"]
    assert env["REDIS_URL"] == "redis://127.0.0.1:6379/0"
