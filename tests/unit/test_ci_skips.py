"""A test that cannot set itself up must fail in CI, where a skip would look like a pass."""

import os
from pathlib import Path

import pytest

from tests.skips import make_symlink, skip_or_fail_in_ci


def test_locally_an_unavailable_precondition_skips(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CI", raising=False)
    with pytest.raises(pytest.skip.Exception) as raised:
        skip_or_fail_in_ci("no symlinks here")
    assert "no symlinks here" in str(raised.value)


def test_in_ci_the_same_precondition_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CI", "true")
    with pytest.raises(pytest.fail.Exception) as raised:
        skip_or_fail_in_ci("no symlinks here")
    assert "required in CI" in str(raised.value)
    assert "no symlinks here" in str(raised.value)


def test_an_empty_ci_variable_is_not_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CI", "")
    with pytest.raises(pytest.skip.Exception):
        skip_or_fail_in_ci("reason")


def test_make_symlink_creates_a_link_when_the_host_allows_it(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "link"
    make_symlink(link, target, directory=True)
    assert link.is_symlink()
    assert os.path.realpath(link) == os.path.realpath(target)


def test_make_symlink_skips_or_fails_when_the_os_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        raise OSError("privilege not held")

    monkeypatch.setattr(os, "symlink", refuse)
    monkeypatch.delenv("CI", raising=False)
    with pytest.raises(pytest.skip.Exception):
        make_symlink(tmp_path / "link", tmp_path, directory=True)
    monkeypatch.setenv("CI", "true")
    with pytest.raises(pytest.fail.Exception):
        make_symlink(tmp_path / "link", tmp_path, directory=True)
