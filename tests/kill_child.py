"""Child process for `tests/integration/test_work_orders_kill.py`; never imported by the suite.

Runs the real app against a database and a vault, takes an `add note:` order through approval and
execute, and stops dead inside the note handler *after* the file was written and *before* the
receipt exists, so the parent can kill a process that is genuinely mid-effect.

Usage: python -m tests.kill_child DATABASE_URL VAULT MARKER
"""

import asyncio
import sys
import time
from pathlib import Path

import httpx
from cryptography.fernet import Fernet

from apps.api.main import create_app
from packages.core.settings import Settings
from packages.tools import obsidian

TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
SLEEP_SECONDS = 3600  # the parent kills this process long before


def stall_after_the_write(marker: Path) -> None:
    """Wrap the real note creation: write it, tell the parent, then never return."""
    real = obsidian.ObsidianWriteHandler._create  # type: ignore[reportPrivateUsage]

    def create(self: obsidian.ObsidianWriteHandler, args: obsidian.ObsidianWriteArgs) -> object:
        result = real(self, args)
        marker.write_text("written", encoding="utf-8")
        time.sleep(SLEEP_SECONDS)
        return result

    obsidian.ObsidianWriteHandler._create = create  # type: ignore[reportPrivateUsage,method-assign]


async def run(url: str, vault: Path, marker: Path) -> None:
    stall_after_the_write(marker)
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=url,
        owner_api_token=TOKEN,
        owner_id="travis",
        encryption_master_key=Fernet.generate_key().decode(),
        obsidian_vault=str(vault),
    )
    app = create_app(settings, checks=[])
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test", timeout=SLEEP_SECONDS + 60
        ) as c:
            created = (
                await c.post("/signals", headers=AUTH, json={"text": "add note: Hard kill | body"})
            ).json()
            order_file = Path(f"{marker}.order")
            await asyncio.to_thread(order_file.write_text, created["id"], encoding="utf-8")
            await c.post(f"/approvals/{created['approval']['request_id']}/approve", headers=AUTH)
            await c.post(f"/workorders/{created['id']}/execute", headers=AUTH)  # stalls inside


if __name__ == "__main__":
    asyncio.run(run(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])))
