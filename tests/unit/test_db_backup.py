"""scripts/db_backup.py: dumps go outside the repo, never carry a credential, never half-exist."""

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest

from scripts import db_backup
from scripts.db_backup import BackupError, Result

NOW = datetime(2026, 12, 20, 22, 30, 5, tzinfo=UTC)
ROOT = db_backup.ROOT


class FakeRunner:
    """Stands in for `docker compose exec`: records the command and writes canned dump bytes."""

    def __init__(self, dump: bytes = b"PGDMP-bytes", returncode: int = 0) -> None:
        self.dump, self.returncode = dump, returncode
        self.calls: list[Sequence[str]] = []

    def __call__(
        self, args: Sequence[str], *, stdin: bytes | Path | None = None, stdout: Path | None = None
    ) -> Result:
        self.calls.append(list(args))
        if stdout is not None:
            stdout.write_bytes(self.dump)
        return Result(self.returncode, b"")


def test_the_default_folder_is_in_the_user_profile_on_each_platform() -> None:
    windows = db_backup.default_backup_dir({"LOCALAPPDATA": "C:/Users/t/AppData/Local"}, "win32")
    assert windows == Path("C:/Users/t/AppData/Local") / "SIVART" / "backups"
    xdg = db_backup.default_backup_dir({"XDG_STATE_HOME": "/s"}, "linux")
    assert xdg == Path("/s") / "sivart" / "backups"
    home = db_backup.default_backup_dir({}, "linux", home=Path("/h"))
    assert home == Path("/h") / ".local" / "state" / "sivart" / "backups"


@pytest.mark.parametrize("inside", [ROOT, ROOT / "var" / "backups", ROOT / "var" / ".." / "x"])
def test_a_folder_inside_the_repo_is_refused(inside: Path) -> None:
    with pytest.raises(BackupError, match=r"^destination_inside_protected_folder$"):
        db_backup.check_destination(inside, [ROOT])


def test_a_folder_inside_an_approved_root_is_refused(tmp_path: Path) -> None:
    approved = tmp_path / "notes"
    with pytest.raises(BackupError, match=r"^destination_inside_protected_folder$"):
        db_backup.check_destination(approved / "dumps", [ROOT, approved])


def test_a_folder_outside_everything_is_accepted(tmp_path: Path) -> None:
    db_backup.check_destination(tmp_path / "backups", [ROOT, tmp_path / "notes"])


def test_a_backup_runs_pg_dump_inside_the_container_and_names_the_file_by_time(
    tmp_path: Path,
) -> None:
    runner = FakeRunner()

    path = db_backup.backup(runner, tmp_path / "out", forbidden=[ROOT], now=NOW)

    assert path == tmp_path / "out" / "sivart-20261220T223005Z.dump"
    assert path.read_bytes() == b"PGDMP-bytes"
    (call,) = runner.calls
    assert call[:6] == [call[0], "compose", "exec", "-T", "postgres", "sh"]
    command = call[-1]
    assert "pg_dump" in command
    assert "-Fc" in command
    assert '"$POSTGRES_USER"' in command  # read inside the container, not passed from here
    assert '"$POSTGRES_DB"' in command
    assert "PASSWORD" not in " ".join(call)


def test_a_failed_dump_leaves_no_file_behind(tmp_path: Path) -> None:
    with pytest.raises(BackupError, match=r"^dump_failed$"):
        db_backup.backup(FakeRunner(returncode=1), tmp_path, forbidden=[ROOT], now=NOW)
    assert list(tmp_path.iterdir()) == []


def test_an_empty_dump_is_an_error_and_is_removed(tmp_path: Path) -> None:
    with pytest.raises(BackupError, match=r"^dump_empty$"):
        db_backup.backup(FakeRunner(dump=b""), tmp_path, forbidden=[ROOT], now=NOW)
    assert list(tmp_path.iterdir()) == []


def test_a_backup_into_the_repo_never_starts_the_dump() -> None:
    runner = FakeRunner()
    with pytest.raises(BackupError):
        db_backup.backup(runner, ROOT / "backups", forbidden=[ROOT], now=NOW)
    assert runner.calls == []


def test_main_prints_the_path_and_never_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("POSTGRES_PASSWORD", "hunter2")  # pragma: allowlist secret
    code = db_backup.main(["--out", str(tmp_path)], runner=FakeRunner(), forbidden=[ROOT])

    shown = capsys.readouterr()
    assert code == 0
    assert str(tmp_path) in shown.out
    assert "hunter2" not in shown.out + shown.err


def test_main_reports_a_reason_code_and_exits_nonzero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = db_backup.main(
        ["--out", str(tmp_path)], runner=FakeRunner(returncode=2), forbidden=[ROOT]
    )

    assert code == 1
    assert capsys.readouterr().err.strip() == "backup failed: dump_failed"
