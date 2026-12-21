"""A throwaway SIVART stack for browser tests. Your dev data is never touched.

It creates its own database on the Postgres from `.env` (owner role needed, like the integration
tests), a login role that inherits only the app role's privileges, a temp git repo, an API and a
worker. Once everything answers it prints one line, `READY {json}`, then waits until stdin closes
or it is terminated, and removes everything it made.

    uv run python -m scripts.e2e_stack        # started for you by apps/web/e2e/global-setup.ts
"""

import asyncio
import json
import os
import secrets
import shutil
import signal
import socket
import stat
import string
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from types import FrameType
from typing import IO

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from packages.core.settings import Settings

ROOT = Path(__file__).resolve().parent.parent
START_TIMEOUT_SECONDS = 60.0
_ALPHABET = string.ascii_lowercase + string.digits
_GIT = ["git", "-c", "user.name=e2e", "-c", "user.email=e2e@example.invalid"]


def _random(length: int) -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(length))


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def _admin(url: str, statement: str) -> None:
    engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            await connection.execute(text(statement))
    finally:
        await engine.dispose()


def _git(directory: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603 - fixed argv, no shell
        [*_GIT, "-C", str(directory), *args],
        check=True,
        capture_output=True,
        stdin=subprocess.DEVNULL,
    )


def _make_workspace(base: Path) -> tuple[Path, Path, Path]:
    """Returns (approved root, repo inside it, folder outside it)."""
    approved = base / "roots"
    repo = approved / "demo-repo"
    outside = base / "outside"
    repo.mkdir(parents=True)
    outside.mkdir()
    (repo / "README.md").write_text("# Demo\n\nTODO write the real docs\n", encoding="utf-8")
    _git(repo, "init", "-b", "main")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "first commit")
    return approved, repo, outside


def _wait_for_api(base_url: str, children: list[subprocess.Popen[bytes]]) -> None:
    deadline = time.monotonic() + START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if any(child.poll() is not None for child in children):
            raise RuntimeError("the API or worker exited while starting")
        try:
            with urllib.request.urlopen(f"{base_url}/health/live", timeout=2):  # noqa: S310
                return
        except (urllib.error.URLError, OSError):
            time.sleep(0.3)
    raise RuntimeError("the API did not answer in time")


def _force_remove(function: Callable[[str], object], path: str, error: BaseException) -> None:
    """git leaves read-only object files; Windows will not delete them until the flag is cleared."""
    os.chmod(path, stat.S_IWRITE)
    function(path)


def _stop(child: subprocess.Popen[bytes]) -> None:
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            child.kill()


def main() -> int:
    settings = Settings()
    owner_url = settings.migration_url
    if owner_url is None:
        print("e2e needs MIGRATION_DATABASE_URL or DATABASE_URL (the owner role)", file=sys.stderr)
        return 2
    owner = make_url(owner_url.get_secret_value())
    name = f"sivart_e2e_{_random(10)}"
    role = f"{name}_app"
    role_password = _random(32)
    token = _random(48)
    admin_url = owner.set(database="postgres").render_as_string(hide_password=False)
    owner_db_url = owner.set(database=name).render_as_string(hide_password=False)
    app_db_url = owner.set(database=name, username=role, password=role_password).render_as_string(
        hide_password=False
    )

    base = Path(tempfile.mkdtemp(prefix="sivart-e2e-"))
    children: list[subprocess.Popen[bytes]] = []
    created_db = created_role = False
    log: IO[bytes] | None = None
    stop = False

    def request_stop(signum: int, frame: FrameType | None) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, request_stop)
    try:
        approved, repo, outside = _make_workspace(base)
        vault = base / "vault"  # a throwaway Obsidian vault with the folder note orders write to
        (vault / "Inbox").mkdir(parents=True)
        asyncio.run(_admin(admin_url, f'CREATE DATABASE "{name}"'))
        created_db = True
        env = {
            k: v
            for k, v in os.environ.items()
            if k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE")
        }
        # Children run in an empty folder so no `.env` is picked up; everything comes from here.
        workdir = base / "cwd"
        workdir.mkdir()
        child_env = {
            **env,
            "PYTHONPATH": str(ROOT),
            "DATABASE_URL": app_db_url,
            "OWNER_API_TOKEN": token,
            "REPO_ROOTS": str(approved),
            "OBSIDIAN_VAULT": str(vault),
            "ARTIFACT_ROOT": str(base / "artifacts"),
            "WEB_DIST": str(ROOT / "apps" / "web" / "dist"),
            # The throwaway stack may create labelled demo calendar accounts (off everywhere else).
            "DEMO_CALENDAR_ENABLED": "true",
            # Keep the stack hermetic: a real Ollama on the machine must not be auto-detected and
            # slow the runs. Nothing listens on this port, so runs use the no-model fallback.
            "OLLAMA_BASE_URL": "http://127.0.0.1:9",
            # Sign-in app ids saved from Integrations go to this folder and callback port, never to
            # the owner's real per-user token store or to the port a real API listens on.
            "OUTLOOK_TOKEN_CACHE_DIR": str(base / "tokens"),
            "OUTLOOK_REDIRECT_URI": f"http://127.0.0.1:{_free_port()}/integrations/outlook/callback",
        }
        migrate_env = {**env, "PYTHONPATH": str(ROOT), "MIGRATION_DATABASE_URL": owner_db_url}
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=ROOT,
            env=migrate_env,
            check=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
        )
        asyncio.run(
            _admin(
                admin_url,
                f"CREATE ROLE \"{role}\" LOGIN PASSWORD '{role_password}' IN ROLE sivart_app",
            )
        )
        created_role = True

        port = _free_port()
        base_url = f"http://127.0.0.1:{port}"
        log = (base / "stack.log").open("wb")
        api = subprocess.Popen(  # noqa: S603
            [
                sys.executable,
                "-m",
                "uvicorn",
                "apps.api.main:create_app",
                "--factory",
                "--no-proxy-headers",  # the lockout keys on the socket address, not X-Forwarded-For
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=workdir,
            env=child_env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
        )
        worker = subprocess.Popen(
            [sys.executable, "-m", "apps.worker.main", "--serve"],
            cwd=workdir,
            env=child_env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
        )
        children.extend([api, worker])
        _wait_for_api(base_url, children)

        info = {
            "baseUrl": base_url,
            "token": token,
            "repo": str(repo),
            "outside": str(outside),
            "vault": str(vault),
        }
        print("READY " + json.dumps(info), flush=True)
        # Block until the parent closes our stdin (or sends SIGTERM), then clean up below.
        while not stop and sys.stdin.read(1):
            pass
        return 0
    except Exception as exc:  # report the type only; details are in stack.log
        print(f"e2e stack failed: {type(exc).__name__}", file=sys.stderr)
        log_file = base / "stack.log"
        if log_file.exists():
            print(log_file.read_text(errors="replace")[-2000:], file=sys.stderr)
        return 1
    finally:
        for child in children:
            _stop(child)
        if created_db:
            asyncio.run(_admin(admin_url, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        if created_role:
            asyncio.run(_admin(admin_url, f'DROP ROLE IF EXISTS "{role}"'))
        if log is not None:
            log.close()  # Windows cannot delete a folder holding an open file
        shutil.rmtree(base, onexc=_force_remove)


if __name__ == "__main__":
    raise SystemExit(main())
