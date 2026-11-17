"""Shared handling for a precondition a test needs but the host may not offer.

A skip is honest on a developer machine and misleading in CI, where it looks like a pass. So CI
(the `CI` environment variable, set by GitHub Actions) turns the skip into a failure.
"""

import os
from pathlib import Path
from typing import NoReturn

import pytest


def skip_or_fail_in_ci(reason: str) -> NoReturn:
    """Skip locally; fail in CI, where a silent skip would look like a pass."""
    if os.environ.get("CI"):
        pytest.fail(f"required in CI: {reason}")
    pytest.skip(reason)


def make_symlink(link: Path, target: Path, *, directory: bool = False) -> None:
    """Create `link` pointing at `target`, or skip (locally) / fail (in CI) if the OS refuses."""
    try:
        os.symlink(target, link, target_is_directory=directory)
    except OSError:
        skip_or_fail_in_ci("symlink creation needs privileges on this host")
