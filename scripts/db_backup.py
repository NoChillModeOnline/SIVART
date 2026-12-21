"""Dump the SIVART database to a file outside the repo. Standard library only.

Postgres runs only in Docker, so the dump is taken inside the container (`pg_dump -Fc`) with the
container's own `POSTGRES_USER` and `POSTGRES_DB`: no credential passes through this script.
The dump holds calendar text and sealed arguments, so a folder inside the repo or an approved
root is refused.

    uv run python -m scripts.db_backup [--out FOLDER]
"""

import argparse
import os
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

ROOT = Path(__file__).resolve().parent.parent
DUMP_COMMAND = 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc'


class BackupError(RuntimeError):
    """A failed backup step. The message is a reason code, never command output."""


@dataclass(frozen=True)
class Result:
    returncode: int
    stdout: bytes


class Runner(Protocol):
    """Runs one command in the Postgres container. Fakes stand in for it in tests."""

    def __call__(
        self, args: Sequence[str], *, stdin: bytes | Path | None = None, stdout: Path | None = None
    ) -> Result: ...


def docker_exec(shell_command: str) -> list[str]:
    """The `docker compose exec` argv that runs `shell_command` inside the postgres container."""
    docker = shutil.which("docker")
    if docker is None:
        raise BackupError("docker_not_found")
    return [docker, "compose", "exec", "-T", "postgres", "sh", "-c", shell_command]


def docker_runner(
    args: Sequence[str], *, stdin: bytes | Path | None = None, stdout: Path | None = None
) -> Result:
    """Run `args` from the repo root (where compose.yaml lives); stream files, capture otherwise."""
    source = stdin.open("rb") if isinstance(stdin, Path) else None
    sink = stdout.open("wb") if stdout is not None else None
    try:
        done = subprocess.run(  # noqa: S603  # fixed argv, no shell on the host
            list(args),
            cwd=ROOT,
            input=stdin if isinstance(stdin, bytes) else None,
            stdin=source,
            stdout=sink if sink is not None else subprocess.PIPE,
            stderr=subprocess.DEVNULL,  # error text can carry names and paths; reason codes only
            check=False,
        )
    finally:
        for handle in (source, sink):
            if handle is not None:
                handle.close()
    return Result(done.returncode, done.stdout or b"")


def default_backup_dir(
    env: Mapping[str, str] | None = None, platform: str | None = None, *, home: Path | None = None
) -> Path:
    """A per-user folder outside the repo: LOCALAPPDATA on Windows, the XDG state dir elsewhere."""
    env = os.environ if env is None else env
    if (platform or sys.platform) == "win32":
        return Path(env.get("LOCALAPPDATA", str((home or Path.home()) / "AppData" / "Local"))) / (
            "SIVART/backups"
        )
    state = env.get("XDG_STATE_HOME") or str((home or Path.home()) / ".local" / "state")
    return Path(state) / "sivart" / "backups"


def check_destination(folder: Path, forbidden: Sequence[Path]) -> None:
    """Refuse a folder inside the repo or an approved root (a dump must not be indexed)."""
    target = folder.resolve()
    for protected in forbidden:
        if target.is_relative_to(protected.resolve()):
            raise BackupError("destination_inside_protected_folder")


def backup(runner: Runner, folder: Path, *, forbidden: Sequence[Path], now: datetime) -> Path:
    """Write one timestamped dump into `folder` and return its path. No partial file is kept."""
    check_destination(folder, forbidden)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"sivart-{now.astimezone(UTC):%Y%m%dT%H%M%SZ}.dump"
    result = runner(docker_exec(DUMP_COMMAND), stdout=path)
    if result.returncode != 0:
        path.unlink(missing_ok=True)
        raise BackupError("dump_failed")
    if not path.exists() or path.stat().st_size == 0:
        path.unlink(missing_ok=True)
        raise BackupError("dump_empty")
    with suppress(OSError):
        path.chmod(0o600)  # owner-only where the platform honours it; NTFS uses the profile ACL
    return path


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: Runner = docker_runner,
    forbidden: Sequence[Path] | None = None,
) -> int:
    parser = argparse.ArgumentParser(description="Back up the SIVART database to a dump file.")
    parser.add_argument("--out", type=Path, default=None, help="folder for the dump")
    args = parser.parse_args(argv)
    if forbidden is None:
        from packages.core.settings import get_settings  # reads .env; only the approved roots

        forbidden = [ROOT, *get_settings().repo_root_paths]
    try:
        path = backup(
            runner,
            args.out or default_backup_dir(),
            forbidden=forbidden,
            now=datetime.now(UTC),
        )
    except BackupError as exc:
        print(f"backup failed: {exc}", file=sys.stderr)
        return 1
    print(f"backup written: {path} ({path.stat().st_size / 1024:.0f} KiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
