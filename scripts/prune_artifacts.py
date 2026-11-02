"""Delete old run report files. Run history rows stay: the database is append-only by design.

A run's files live in one folder named after its id under ARTIFACT_ROOT. A folder is as old as its
newest file. The GUI shows a pruned report as removed, and the saved hash still proves what it was.

    uv run python -m scripts.prune_artifacts --days 90            # dry run: list only
    uv run python -m scripts.prune_artifacts --days 90 --apply    # delete
"""

import argparse
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

DEFAULT_DAYS = 90


def _is_run_folder(path: Path) -> bool:
    if path.is_symlink() or not path.is_dir():
        return False
    try:
        UUID(path.name)
    except ValueError:
        return False
    return True


def _newest_mtime(folder: Path) -> float:
    stamps = [f.stat().st_mtime for f in folder.rglob("*") if f.is_file() and not f.is_symlink()]
    return max(stamps, default=folder.stat().st_mtime)


def prune(root: Path, *, older_than: timedelta, now: datetime, apply: bool) -> list[Path]:
    """Return the run folders older than the cutoff; delete them only when `apply` is True."""
    if not root.is_dir():
        return []
    cutoff = (now - older_than).timestamp()
    old = [
        folder
        for folder in sorted(root.iterdir())
        if _is_run_folder(folder) and _newest_mtime(folder) < cutoff
    ]
    if apply:
        for folder in old:
            shutil.rmtree(folder)
    return old


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Delete old run report files.")
    parser.add_argument("--root", type=Path, default=None, help="default: ARTIFACT_ROOT")
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS)
    parser.add_argument("--apply", action="store_true", help="delete; without it, list only")
    args = parser.parse_args(argv)
    root = args.root
    if root is None:
        from packages.core.settings import get_settings

        root = get_settings().artifact_root
    pruned = prune(
        root, older_than=timedelta(days=args.days), now=datetime.now(UTC), apply=args.apply
    )
    if args.apply:
        print(f"removed {len(pruned)} run folder(s) older than {args.days} days")
    else:
        print(f"dry run: {len(pruned)} run folder(s) older than {args.days} days (use --apply)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
