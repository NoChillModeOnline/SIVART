"""scripts/calendar_purge.py: counts only, deletes only with --apply, never half-reports."""

from collections.abc import Sequence
from pathlib import Path

import pytest

from scripts import calendar_purge
from scripts.db_backup import Result

COUNTS = b"1\nconnections|1\nevents|4\nfetches|7\nsources|3\n"


class FakeRunner:
    def __init__(self, returncode: int = 0, stdout: bytes = COUNTS) -> None:
        self.returncode, self.stdout = returncode, stdout
        self.scripts: list[str] = []

    def __call__(
        self, args: Sequence[str], *, stdin: bytes | Path | None = None, stdout: Path | None = None
    ) -> Result:
        assert isinstance(stdin, bytes)
        assert "ON_ERROR_STOP=1" in args[-1]
        self.scripts.append(stdin.decode())
        return Result(self.returncode, self.stdout)


def test_a_dry_run_deletes_nothing_and_prints_counts_only(
    capsys: pytest.CaptureFixture[str],
) -> None:
    runner = FakeRunner()

    assert calendar_purge.main([], runner=runner) == 0

    (script,) = runner.scripts
    assert "DELETE" not in script
    out = capsys.readouterr().out
    assert "would erase" in out
    assert "connections=1 events=4 fetches=7 sources=3" in out


def test_apply_deletes_in_one_transaction(capsys: pytest.CaptureFixture[str]) -> None:
    runner = FakeRunner()

    assert calendar_purge.main(["--apply"], runner=runner) == 0

    (script,) = runner.scripts
    assert script.startswith("BEGIN;")
    assert script.rstrip().endswith("COMMIT;")
    assert script.count("DELETE FROM") == 4
    assert script.index("FOR UPDATE") < script.index("DELETE FROM")
    assert "audit_log" not in script
    assert "erased:" in capsys.readouterr().out


@pytest.mark.parametrize("argv", [[], ["--apply"]])
def test_a_failed_command_reports_a_reason_code_and_no_counts(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert calendar_purge.main(argv, runner=FakeRunner(returncode=3)) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip() == "purge failed: query_failed"


def test_unexpected_output_is_a_failure_not_a_success(capsys: pytest.CaptureFixture[str]) -> None:
    assert calendar_purge.main(["--apply"], runner=FakeRunner(stdout=b"")) == 1
    assert "unexpected_output" in capsys.readouterr().err
