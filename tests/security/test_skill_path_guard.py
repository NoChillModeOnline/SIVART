import os
import subprocess
import sys
from pathlib import Path

import pytest

from packages.skills.paths import PathDeniedError, resolve_within


@pytest.fixture
def roots(tmp_path: Path) -> tuple[Path, Path]:
    approved = tmp_path / "approved"
    outside = tmp_path / "outside"
    approved.mkdir()
    outside.mkdir()
    (approved / "repo").mkdir()
    return approved, outside


def test_allows_a_directory_inside_an_approved_root(roots: tuple[Path, Path]) -> None:
    approved, _ = roots
    assert resolve_within(approved / "repo", [approved]) == (approved / "repo").resolve()


def test_allows_the_root_itself(roots: tuple[Path, Path]) -> None:
    approved, _ = roots
    assert resolve_within(approved, [approved]) == approved.resolve()


def test_denies_a_path_outside_every_root(roots: tuple[Path, Path]) -> None:
    approved, outside = roots
    with pytest.raises(PathDeniedError):
        resolve_within(outside, [approved])


def test_denies_dot_dot_traversal(roots: tuple[Path, Path]) -> None:
    approved, outside = roots
    with pytest.raises(PathDeniedError):
        resolve_within(approved / ".." / outside.name, [approved])


def test_denies_a_sibling_sharing_the_root_name_prefix(tmp_path: Path) -> None:
    approved = tmp_path / "vault"
    sibling = tmp_path / "vault-evil"
    approved.mkdir()
    sibling.mkdir()
    with pytest.raises(PathDeniedError):
        resolve_within(sibling, [approved])


def test_denies_when_no_roots_are_approved(tmp_path: Path) -> None:
    with pytest.raises(PathDeniedError):
        resolve_within(tmp_path, [])


def test_denies_a_missing_path(roots: tuple[Path, Path]) -> None:
    approved, _ = roots
    with pytest.raises(PathDeniedError):
        resolve_within(approved / "nope", [approved])


def test_denies_a_symlink_that_escapes(roots: tuple[Path, Path]) -> None:
    approved, outside = roots
    link = approved / "link"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation needs privileges on this host")
    with pytest.raises(PathDeniedError):
        resolve_within(link, [approved])


def test_denies_a_symlink_even_when_it_points_inside(roots: tuple[Path, Path]) -> None:
    approved, _ = roots
    link = approved / "alias"
    try:
        os.symlink(approved / "repo", link, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation needs privileges on this host")
    with pytest.raises(PathDeniedError):
        resolve_within(link, [approved])


@pytest.mark.skipif(sys.platform != "win32", reason="NTFS junctions are Windows-only")
def test_denies_an_ntfs_junction_that_escapes(roots: tuple[Path, Path]) -> None:
    approved, outside = roots
    junction = approved / "junction"
    made = subprocess.run(  # noqa: S603 - fixed argv, test-only
        ["cmd", "/c", "mklink", "/J", str(junction), str(outside)],  # noqa: S607
        capture_output=True,
        check=False,
    )
    if made.returncode != 0:
        pytest.skip("could not create a junction on this host")
    with pytest.raises(PathDeniedError):
        resolve_within(junction, [approved])


def test_error_message_does_not_echo_the_path(roots: tuple[Path, Path]) -> None:
    approved, outside = roots
    with pytest.raises(PathDeniedError) as caught:
        resolve_within(outside, [approved])
    assert str(outside) not in str(caught.value)
