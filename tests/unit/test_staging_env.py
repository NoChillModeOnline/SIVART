from pathlib import Path

import pytest

from scripts import gen_dev_secrets, staging_env

TEMPLATE = (Path(__file__).resolve().parents[2] / ".env.example").read_text(encoding="utf-8")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / ".env.example").write_text(TEMPLATE, encoding="utf-8")
    return tmp_path


def run(root: Path) -> int:
    return staging_env.main([str(root), str(root / "vault"), str(root / "tokens")])


def test_env_keeps_staging_apart_from_the_real_install(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(root) == 0

    values = gen_dev_secrets.parse((root / ".env").read_text(encoding="utf-8"))
    # compose.yaml is named `sivart`: without this, compose run here replaces the real database.
    assert values["COMPOSE_PROJECT_NAME"] == "sivart-staging"
    assert values["POSTGRES_HOST_PORT"] == "5433"
    # A bare `docker compose` and the deploy override must name the same network, not the real one.
    repo = Path(__file__).resolve().parents[2]
    compose = (repo / "compose.yaml").read_text(encoding="utf-8")
    override = (repo / "scripts" / "compose.staging.yaml").read_text(encoding="utf-8")
    assert "name: ${BACKEND_NETWORK:-sivart_backend}" in compose
    assert f"name: {values['BACKEND_NETWORK']}" in override
    assert "@127.0.0.1:5433/" in values["DATABASE_URL"]
    assert "@127.0.0.1:5433/" in values["MIGRATION_DATABASE_URL"]
    assert values["OBSIDIAN_VAULT"] == (root / "vault").as_posix()
    assert values["OUTLOOK_TOKEN_CACHE_DIR"] == (root / "tokens").as_posix()
    assert values["SIVART_API_URL"] == "http://127.0.0.1:8100"
    assert len(values["OWNER_API_TOKEN"]) >= 32
    printed = capsys.readouterr()
    for secret in ("OWNER_API_TOKEN", "POSTGRES_PASSWORD", "ENCRYPTION_MASTER_KEY"):
        assert values[secret] not in printed.out + printed.err


def test_an_existing_env_is_never_overwritten(root: Path) -> None:
    (root / ".env").write_text("KEEP=1\n", encoding="utf-8")

    assert run(root) == 0

    assert (root / ".env").read_text(encoding="utf-8") == "KEEP=1\n"
