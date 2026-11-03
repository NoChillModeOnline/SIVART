import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from scripts import prune_artifacts

NOW = datetime(2026, 6, 1, tzinfo=UTC)


def make_run_dir(root: Path, age_days: float, *, name: str | None = None) -> Path:
    directory = root / (name or str(uuid4()))
    directory.mkdir(parents=True)
    for file in ("report.md", "report.json"):
        path = directory / file
        path.write_text("x", encoding="utf-8")
        stamp = (NOW - timedelta(days=age_days)).timestamp()
        os.utime(path, (stamp, stamp))
    return directory


def test_old_run_folders_are_removed_and_recent_ones_kept(tmp_path: Path) -> None:
    old = make_run_dir(tmp_path, 100)
    recent = make_run_dir(tmp_path, 5)

    pruned = prune_artifacts.prune(tmp_path, older_than=timedelta(days=90), now=NOW, apply=True)

    assert pruned == [old]
    assert not old.exists()
    assert recent.exists()


def test_a_dry_run_lists_but_deletes_nothing(tmp_path: Path) -> None:
    old = make_run_dir(tmp_path, 100)

    pruned = prune_artifacts.prune(tmp_path, older_than=timedelta(days=90), now=NOW, apply=False)

    assert pruned == [old]
    assert old.exists()


def test_a_folder_is_as_old_as_its_newest_file(tmp_path: Path) -> None:
    mixed = make_run_dir(tmp_path, 100)
    fresh = NOW.timestamp()
    os.utime(mixed / "report.json", (fresh, fresh))

    pruned = prune_artifacts.prune(tmp_path, older_than=timedelta(days=90), now=NOW, apply=True)

    assert pruned == []
    assert mixed.exists()


def test_only_uuid_named_folders_are_ever_touched(tmp_path: Path) -> None:
    keep = make_run_dir(tmp_path, 1000, name="not-a-run")
    stray = tmp_path / "notes.txt"
    stray.write_text("keep me", encoding="utf-8")

    pruned = prune_artifacts.prune(tmp_path, older_than=timedelta(days=1), now=NOW, apply=True)

    assert pruned == []
    assert keep.exists()
    assert stray.exists()


def test_a_symlinked_folder_is_not_followed(tmp_path: Path) -> None:
    outside = make_run_dir(tmp_path / "elsewhere", 1000)
    root = tmp_path / "artifacts"
    root.mkdir()
    link = root / str(uuid4())
    try:
        os.symlink(outside, link, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation needs privileges on this host")

    pruned = prune_artifacts.prune(root, older_than=timedelta(days=1), now=NOW, apply=True)

    assert pruned == []
    assert outside.exists()


def test_a_missing_root_is_an_empty_result(tmp_path: Path) -> None:
    missing = tmp_path / "nope"
    assert prune_artifacts.prune(missing, older_than=timedelta(days=1), now=NOW, apply=True) == []


def test_the_command_is_a_dry_run_unless_told_otherwise(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    old = make_run_dir(tmp_path, 400)

    assert prune_artifacts.main(["--root", str(tmp_path), "--days", "30"]) == 0
    assert old.exists()
    assert "dry run" in capsys.readouterr().out

    assert prune_artifacts.main(["--root", str(tmp_path), "--days", "30", "--apply"]) == 0
    assert not old.exists()
    assert "removed 1" in capsys.readouterr().out
