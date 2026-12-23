"""Erase what SIVART stored for disconnected calendar accounts. The owner runs this.

The app only hides a disconnected account's rows (`sivart_app` has no DELETE, ADR 0006). This
deletes its events, calendar list, fetch history and the connection row (which holds the account
email) in one transaction, through `psql` inside the Postgres container as the owner role, so no
credential passes through this script. Prints counts only. `audit_log` is left alone.

    uv run python -m scripts.calendar_purge           # dry run
    uv run python -m scripts.calendar_purge --apply   # erase (run `make backup` first to undo)
"""

import argparse
import sys
from collections.abc import Sequence

from scripts.db_backup import BackupError, Runner, docker_exec, docker_runner

PSQL_COMMAND = 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -qAt'
_DOOMED = "(SELECT id FROM calendar_connections WHERE status = 'disconnected')"

# Holds the rows so a reconnect cannot land halfway through.
LOCK_SQL = "SELECT 1 FROM calendar_connections WHERE status = 'disconnected' FOR UPDATE"
COUNT_SQL = f"""
SELECT 'connections', count(*) FROM calendar_connections WHERE status = 'disconnected'
UNION ALL SELECT 'events', count(*) FROM calendar_month_events WHERE connection_id IN {_DOOMED}
UNION ALL SELECT 'fetches', count(*) FROM calendar_month_fetches WHERE connection_id IN {_DOOMED}
UNION ALL SELECT 'sources', count(*) FROM calendar_sources WHERE connection_id IN {_DOOMED}
ORDER BY 1
"""  # noqa: S608  # constant text, no input
# Children first: events reference sources; sources and fetches reference connections.
PURGE_SQL = (
    f"DELETE FROM calendar_month_events WHERE connection_id IN {_DOOMED}",  # noqa: S608
    f"DELETE FROM calendar_month_fetches WHERE connection_id IN {_DOOMED}",  # noqa: S608
    f"DELETE FROM calendar_sources WHERE connection_id IN {_DOOMED}",  # noqa: S608
    "DELETE FROM calendar_connections WHERE status = 'disconnected'",
)


def purge(runner: Runner, *, apply: bool) -> dict[str, int]:
    """Count the rows of disconnected accounts and, with `apply`, delete them."""
    deletes = PURGE_SQL if apply else ()
    script = "".join(
        f"{sql.strip()};\n" for sql in ("BEGIN", LOCK_SQL, COUNT_SQL, *deletes, "COMMIT")
    )
    result = runner(docker_exec(PSQL_COMMAND), stdin=script.encode())
    if result.returncode != 0:
        raise BackupError("query_failed")
    pairs = (line.split("|") for line in result.stdout.decode().splitlines() if "|" in line)
    counts = {name: int(number) for name, number in pairs}
    if set(counts) != {"connections", "events", "fetches", "sources"}:
        raise BackupError("unexpected_output")
    return counts


def main(argv: Sequence[str] | None = None, *, runner: Runner = docker_runner) -> int:
    parser = argparse.ArgumentParser(description="Erase disconnected calendar accounts' data.")
    parser.add_argument("--apply", action="store_true", help="delete; without it, count only")
    args = parser.parse_args(argv)
    try:
        counts = purge(runner, apply=args.apply)
    except BackupError as exc:
        print(f"purge failed: {exc}", file=sys.stderr)
        return 1
    summary = " ".join(f"{name}={number}" for name, number in sorted(counts.items()))
    verb = "erased:" if args.apply else "would erase (dry run, add --apply):"
    print(f"{verb} {summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
