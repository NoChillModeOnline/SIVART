import stat
from pathlib import Path

import pytest

from scripts import gen_dev_secrets

TEMPLATE = "APP_NAME=sivart\nPOSTGRES_PASSWORD=\nDATABASE_URL=\nOPENAI_API_KEY=\n"


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    template = tmp_path / ".env.example"
    template.write_text(TEMPLATE)
    monkeypatch.setattr(gen_dev_secrets, "ROOT", tmp_path)
    monkeypatch.setattr(gen_dev_secrets, "TARGET", tmp_path / ".env")
    monkeypatch.setattr(gen_dev_secrets, "TEMPLATES", (template,))
    return tmp_path


def test_creates_env_with_owner_only_permissions(workspace: Path) -> None:
    assert gen_dev_secrets.main() == 0

    mode = stat.S_IMODE((workspace / ".env").stat().st_mode)
    assert mode == 0o600


def test_fills_generated_values_and_leaves_external_credentials_blank(workspace: Path) -> None:
    gen_dev_secrets.main()

    lines = dict(line.split("=", 1) for line in (workspace / ".env").read_text().splitlines())
    assert len(lines["POSTGRES_PASSWORD"]) >= 32
    assert lines["POSTGRES_PASSWORD"] in lines["DATABASE_URL"]
    assert lines["OPENAI_API_KEY"] == ""


def test_never_overwrites_an_existing_env(workspace: Path) -> None:
    existing = workspace / ".env"
    existing.write_text("KEEP=me\n")

    assert gen_dev_secrets.main() == 0

    assert existing.read_text() == "KEEP=me\n"


def test_refuses_to_write_through_a_dangling_symlink(workspace: Path) -> None:
    victim = workspace / "created-by-attacker.txt"
    (workspace / ".env").symlink_to(victim)

    assert gen_dev_secrets.main() == 0

    assert not victim.exists()


def test_refuses_to_write_through_a_symlink(workspace: Path) -> None:
    victim = workspace / "victim.txt"
    victim.write_text("original")
    (workspace / ".env").symlink_to(victim)

    assert gen_dev_secrets.main() == 0

    assert victim.read_text() == "original"
