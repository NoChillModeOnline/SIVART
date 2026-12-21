"""Prove a dump restores: load it into a throwaway database, compare with the live one, drop it.

It never restores over the live database. Run it right after a backup: rows written in between show
up as differences (named by table, never row data). The sivart_app role (migration 0002) must exist.

    uv run python -m scripts.db_restore_check [DUMP]   (default: the newest dump)
"""

import argparse
import re
import secrets
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from scripts.db_backup import (
    BackupError,
    Runner,
    default_backup_dir,
    docker_exec,
    docker_runner,
)

REVISION_TABLE = "alembic_version"
_NAME = re.compile(r"sivart_restore_check_[0-9a-f]{12}")
COUNTS_SQL = """
SELECT 'alembic_version', version_num FROM alembic_version
UNION ALL
SELECT table_name::text,
       (xpath('/row/c/text()',
              query_to_xml(format('SELECT count(*) AS c FROM %I.%I', table_schema, table_name),
                           false, true, '')))[1]::text
FROM information_schema.tables
WHERE table_schema = 'public' AND table_type = 'BASE TABLE' AND table_name <> 'alembic_version'
ORDER BY 1;
"""


class RestoreCheckError(RuntimeError):
    """A failed step. The message is a reason code, never command output."""


@dataclass(frozen=True)
class CheckReport:
    ok: bool
    revision: str
    tables: int
    differences: list[str]


def _psql(runner: Runner, database: str, sql: str) -> tuple[int, str]:
    """Run SQL in `database` (a shell-safe expression) and return (exit code, plain output)."""
    command = f'psql -U "$POSTGRES_USER" -d {database} -At -F "|" -v ON_ERROR_STOP=1'
    result = runner(docker_exec(command), stdin=sql.encode())
    return result.returncode, result.stdout.decode(errors="replace")


def _snapshot(runner: Runner, database: str) -> dict[str, str]:
    code, output = _psql(runner, database, COUNTS_SQL)
    if code != 0:
        raise RestoreCheckError("snapshot_failed")
    pairs = (line.split("|", 1) for line in output.splitlines() if "|" in line)
    return dict(pairs)


def check_restore(runner: Runner, dump: Path) -> CheckReport:
    if not dump.is_file():
        raise RestoreCheckError("dump_not_found")
    name = f"sivart_restore_check_{secrets.token_hex(6)}"
    if not _NAME.fullmatch(name):  # the only name ever put into a command or statement
        raise RestoreCheckError("bad_database_name")
    try:
        code, _ = _psql(runner, "postgres", f'CREATE DATABASE "{name}"')
        if code != 0:
            raise RestoreCheckError("create_failed")
        restored = runner(
            docker_exec(f'pg_restore -U "$POSTGRES_USER" -d {name} --no-owner'), stdin=dump
        )
        if restored.returncode != 0:
            raise RestoreCheckError("restore_failed")
        live = _snapshot(runner, '"$POSTGRES_DB"')
        copy = _snapshot(runner, name)
    finally:
        _psql(runner, "postgres", f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    differences = sorted(t for t in live.keys() | copy.keys() if live.get(t) != copy.get(t))
    return CheckReport(
        ok=not differences and REVISION_TABLE in copy,
        revision=copy.get(REVISION_TABLE, ""),
        tables=len([t for t in copy if t != REVISION_TABLE]),
        differences=differences,
    )


def newest_dump(folder: Path) -> Path:
    dumps = sorted(folder.glob("sivart-*.dump"))
    if not dumps:
        raise RestoreCheckError("no_dump_found")
    return dumps[-1]


def main(argv: Sequence[str] | None = None, *, runner: Runner = docker_runner) -> int:
    parser = argparse.ArgumentParser(
        description="Restore a dump into a throwaway database and compare."
    )
    parser.add_argument("dump", type=Path, nargs="?", default=None)
    args = parser.parse_args(argv)
    try:
        report = check_restore(runner, args.dump or newest_dump(default_backup_dir()))
    except (RestoreCheckError, BackupError) as exc:
        print(f"restore check failed: {exc}", file=sys.stderr)
        return 1
    if not report.ok:
        print("restore check mismatch: " + ", ".join(report.differences), file=sys.stderr)
        return 1
    print(f"restore check passed: revision {report.revision}, {report.tables} tables match")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
