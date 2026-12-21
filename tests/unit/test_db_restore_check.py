"""scripts/db_restore_check.py: restore into a throwaway database, compare, always drop it."""

import re
from collections.abc import Sequence
from pathlib import Path

import pytest

from scripts import db_restore_check
from scripts.db_backup import Result
from scripts.db_restore_check import RestoreCheckError

SNAPSHOT = b"alembic_version|0017\naudit_log|12\nwork_orders|3\n"
TEMP_DB = re.compile(r"sivart_restore_check_[0-9a-f]{12}")


class FakeRunner:
    """Scripts `docker compose exec`: the shell command and its stdin decide the answer."""

    def __init__(
        self,
        *,
        source: bytes = SNAPSHOT,
        restored: bytes = SNAPSHOT,
        restore_rc: int = 0,
        create_rc: int = 0,
    ) -> None:
        self.source, self.restored = source, restored
        self.restore_rc, self.create_rc = restore_rc, create_rc
        self.commands: list[str] = []
        self.sql: list[str] = []

    def __call__(
        self, args: Sequence[str], *, stdin: bytes | Path | None = None, stdout: Path | None = None
    ) -> Result:
        command = args[-1]
        self.commands.append(command)
        if isinstance(stdin, bytes):
            self.sql.append(stdin.decode())
        if "pg_restore" in command:
            return Result(self.restore_rc, b"")
        if "CREATE DATABASE" in " ".join(self.sql[-1:]):
            return Result(self.create_rc, b"")
        if "DROP DATABASE" in " ".join(self.sql[-1:]):
            return Result(0, b"")
        if "count(*)" in " ".join(self.sql[-1:]):
            return Result(0, self.source if '"$POSTGRES_DB"' in command else self.restored)
        return Result(0, b"")


def dump(tmp_path: Path) -> Path:
    path = tmp_path / "sivart-x.dump"
    path.write_bytes(b"PGDMP")
    return path


def dropped(runner: FakeRunner) -> list[str]:
    return [s for s in runner.sql if "DROP DATABASE" in s]


def test_a_matching_restore_reports_the_revision_and_tables_and_drops_the_copy(
    tmp_path: Path,
) -> None:
    runner = FakeRunner()

    report = db_restore_check.check_restore(runner, dump(tmp_path))

    assert report.ok
    assert (report.revision, report.tables) == ("0017", 2)
    assert report.differences == []
    (drop,) = dropped(runner)
    assert TEMP_DB.search(drop)


def test_a_count_mismatch_names_the_table_only_and_still_drops_the_copy(tmp_path: Path) -> None:
    runner = FakeRunner(restored=b"alembic_version|0017\naudit_log|11\nwork_orders|3\n")

    report = db_restore_check.check_restore(runner, dump(tmp_path))

    assert not report.ok
    assert report.differences == ["audit_log"]
    assert len(dropped(runner)) == 1


def test_a_different_revision_is_a_mismatch(tmp_path: Path) -> None:
    runner = FakeRunner(restored=b"alembic_version|0016\naudit_log|12\nwork_orders|3\n")

    report = db_restore_check.check_restore(runner, dump(tmp_path))

    assert not report.ok
    assert "alembic_version" in report.differences


def test_a_failed_restore_is_an_error_and_the_copy_is_still_dropped(tmp_path: Path) -> None:
    runner = FakeRunner(restore_rc=1)

    with pytest.raises(RestoreCheckError, match=r"^restore_failed$"):
        db_restore_check.check_restore(runner, dump(tmp_path))

    assert len(dropped(runner)) == 1


def test_a_failed_create_is_an_error_and_nothing_is_restored(tmp_path: Path) -> None:
    runner = FakeRunner(create_rc=1)

    with pytest.raises(RestoreCheckError, match=r"^create_failed$"):
        db_restore_check.check_restore(runner, dump(tmp_path))

    assert not any("pg_restore" in c for c in runner.commands)


def test_a_missing_dump_is_refused_before_anything_runs(tmp_path: Path) -> None:
    runner = FakeRunner()

    with pytest.raises(RestoreCheckError, match=r"^dump_not_found$"):
        db_restore_check.check_restore(runner, tmp_path / "nope.dump")

    assert runner.commands == []


def test_the_live_database_is_never_the_restore_target(tmp_path: Path) -> None:
    runner = FakeRunner()

    db_restore_check.check_restore(runner, dump(tmp_path))

    (restore,) = (c for c in runner.commands if "pg_restore" in c)
    assert "$POSTGRES_DB" not in restore  # only the throwaway name is ever a -d target
    assert "--clean" not in restore


def test_main_exits_zero_on_a_match_and_one_on_a_mismatch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert db_restore_check.main([str(dump(tmp_path))], runner=FakeRunner()) == 0
    assert "restore check passed" in capsys.readouterr().out

    bad = FakeRunner(restored=b"alembic_version|0017\naudit_log|1\nwork_orders|3\n")
    assert db_restore_check.main([str(dump(tmp_path))], runner=bad) == 1
    assert "audit_log" in capsys.readouterr().err
