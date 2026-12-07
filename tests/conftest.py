import asyncio
import os
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NoReturn
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from packages.core.settings import Settings
from packages.tools.registry import RiskTier, ToolRegistry, ToolSpec

REPO_ROOT = Path(__file__).resolve().parent.parent


class SearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str


class NoteArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    body: str = ""


class EmailArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to: str
    subject: str
    token: str | None = None


@pytest.fixture
def registry() -> ToolRegistry:
    return ToolRegistry(
        [
            ToolSpec(
                name="search.notes",
                description="Search notes",
                risk_tier=RiskTier.READ,
                args_model=SearchArgs,
            ),
            ToolSpec(
                name="notes.create",
                description="Create a note",
                risk_tier=RiskTier.WRITE_INTERNAL,
                args_model=NoteArgs,
            ),
            ToolSpec(
                name="email.send",
                description="Send an email",
                risk_tier=RiskTier.EXTERNAL_EFFECT,
                args_model=EmailArgs,
            ),
        ]
    )


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests hermetic: no setting leaks in from the shell."""
    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)


def _integration_unavailable(reason: str) -> NoReturn:
    """Skip locally; fail in CI, where a silent skip would look like a pass."""
    if os.environ.get("CI"):
        pytest.fail(f"integration tests are required in CI: {reason}")
    pytest.skip(reason)


@pytest.fixture
def integration_settings() -> Settings:
    loaded = Settings()  # reads the git-ignored .env
    if loaded.database_url is None:
        _integration_unavailable("DATABASE_URL not configured; run `make setup`")
    return loaded


def _run_blocking[**P, T](func: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    """Run func on a fresh thread so asyncio.run() works even if a loop is already running."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(func, *args, **kwargs).result()


async def _run_admin(url: str, statement: str) -> None:
    admin = create_async_engine(url, isolation_level="AUTOCOMMIT")
    try:
        async with admin.connect() as connection:
            await connection.execute(text(statement))
    finally:
        await admin.dispose()


@pytest.fixture(scope="session")
def migrated_database_url() -> Iterator[str]:
    """A throwaway, fully migrated database on the compose Postgres, dropped at session end.

    The audit log is immutable by design, so tests never touch the dev database.
    """
    settings = Settings()  # reads the git-ignored .env
    owner_url = settings.migration_url  # only the owner role may create databases
    if owner_url is None:
        _integration_unavailable("DATABASE_URL not configured; run `make setup`")
    base = make_url(owner_url.get_secret_value())
    name = f"sivart_test_{uuid4().hex[:12]}"
    admin_url = base.set(database="postgres").render_as_string(hide_password=False)
    _run_blocking(asyncio.run, _run_admin(admin_url, f'CREATE DATABASE "{name}"'))
    test_url = base.set(database=name).render_as_string(hide_password=False)
    try:
        config = Config(str(REPO_ROOT / "alembic.ini"))
        config.set_main_option("sqlalchemy.url", test_url.replace("%", "%%"))
        _run_blocking(command.upgrade, config, "head")
        yield test_url
    finally:
        drop = _run_admin(admin_url, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        _run_blocking(asyncio.run, drop)


@pytest.fixture(autouse=True)
def _private_user_folder(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No test reads or writes the real per-user folder, where the owner's model pick is kept."""
    folder = str(tmp_path_factory.mktemp("userdata"))
    monkeypatch.setenv("LOCALAPPDATA", folder)
    monkeypatch.setenv("XDG_STATE_HOME", folder)
