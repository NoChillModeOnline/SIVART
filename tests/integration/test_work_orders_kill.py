"""A real hard kill between the note write and the receipt, then reconcile by read-back.

The other crash tests simulate a crash by raising. Here a child process runs the real app, writes
the note through the real handler, and is killed (SIGKILL on POSIX, TerminateProcess on Windows)
before the receipt exists. A fresh API then settles the order: one file, never written twice.
"""

import os
import subprocess
import sys
import time
from collections.abc import AsyncIterator
from datetime import timedelta
from functools import partial
from pathlib import Path

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from apps.api.main import create_app
from packages.core.settings import Settings
from packages.orchestrator.service import OrchestratorService

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
WAIT_SECONDS = 90.0


@pytest.fixture
async def owner_engine(migrated_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(migrated_database_url)
    yield engine
    await engine.dispose()


def wait_for_file(path: Path, child: subprocess.Popen[bytes], log: Path) -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        if path.exists():
            return
        if child.poll() is not None:
            pytest.fail(f"the child exited early ({child.returncode}): {log.read_text()[-600:]}")
        time.sleep(0.1)
    child.kill()
    pytest.fail(f"the child never wrote {path.name}: {log.read_text()[-600:]}")


def start_child(url: str, vault: Path, marker: Path, log: Path) -> subprocess.Popen[bytes]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE", "LOCALAPPDATA")
    }
    env["PYTHONPATH"] = str(ROOT)
    with log.open("wb") as sink:
        return subprocess.Popen(  # noqa: S603
            [sys.executable, "-m", "tests.kill_child", url, str(vault), str(marker)],
            cwd=ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=sink,
            stderr=sink,
        )


async def scalar(engine: AsyncEngine, sql: str, **params: str) -> str | int | None:
    async with engine.connect() as connection:
        value = (await connection.execute(text(sql), params)).scalar_one_or_none()
    return value if value is None or isinstance(value, (str, int)) else str(value)


async def test_a_hard_killed_process_leaves_one_note_that_reconcile_completes(
    migrated_database_url: str,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vault = tmp_path / "vault"
    (vault / "Inbox").mkdir(parents=True)
    marker, log = tmp_path / "written.marker", tmp_path / "child.log"

    child = start_child(migrated_database_url, vault, marker, log)
    try:
        wait_for_file(
            marker, child, log
        )  # the note is on disk; the child is stuck before the receipt
        child.kill()
        child.wait(timeout=30)
    finally:
        if child.poll() is None:
            child.kill()
    order_id = (tmp_path / "written.marker.order").read_text().strip()

    notes = sorted((vault / "Inbox").glob("*.md"))
    assert len(notes) == 1
    assert not list((vault / "Inbox").glob(".sivart-*.tmp"))
    assert (
        await scalar(owner_engine, "SELECT status FROM work_orders WHERE id = :i", i=order_id)
        == "running"
    )
    assert (
        await scalar(
            owner_engine, "SELECT count(*) FROM receipts WHERE work_order_id = :i", i=order_id
        )
        == 0
    )

    # Ten minutes "pass": the lease is what stops reconcile reading back too early. (The database
    # trigger refuses any update to a running order, so time cannot be moved in the table.)
    monkeypatch.setattr(
        "apps.api.main.OrchestratorService",
        partial(OrchestratorService, running_lease=timedelta(0)),
    )

    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=migrated_database_url,
        owner_api_token=TOKEN,
        owner_id="travis",
        encryption_master_key=Fernet.generate_key().decode(),
        obsidian_vault=str(vault),
    )
    app = create_app(settings, checks=[])
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            settled = await client.post(f"/workorders/{order_id}/reconcile", headers=AUTH)
            again = await client.post(f"/workorders/{order_id}/execute", headers=AUTH)
            fetched = await client.get(f"/workorders/{order_id}", headers=AUTH)

    assert settled.status_code == 200
    assert settled.json()["status"] == "completed"
    assert again.status_code == 409  # nothing to run again
    assert fetched.json()["receipt"]["source"] == "reconciled"
    assert fetched.json()["verification"]["status"] == "passed"
    assert sorted((vault / "Inbox").glob("*.md")) == notes  # still exactly the one note
