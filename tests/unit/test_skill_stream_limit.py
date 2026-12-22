"""A model that never stops talking must not write unlimited, undeletable event rows."""

import subprocess
from pathlib import Path

import pytest

from packages.runtime.provider import Usage
from packages.skills.project_status import ProjectStatusInput, run_project_status
from packages.skills.registry import SkillContext
from tests.fakes import FakeProvider

_GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    for args in (["init", "-b", "main"], ["commit", "--allow-empty", "-m", "first commit"]):
        subprocess.run([*_GIT, "-C", str(root), *args], check=True, capture_output=True)  # noqa: S603
    return root


async def test_a_runaway_reply_is_cut_off_at_the_limit_and_the_stream_is_closed(
    repo: Path,
) -> None:
    seen: list[str] = []
    recorded: list[Usage] = []

    async def on_text(chunk: str) -> None:
        seen.append(chunk)

    provider = FakeProvider(["x" * 500] * 40)
    ctx = SkillContext(
        roots=(repo,), provider=provider, on_text=on_text, record_usage=recorded.append
    )

    report = await run_project_status(ProjectStatusInput(root=str(repo)), ctx)

    # Not 20000 per stage: events are permanent rows. 1500 per note stage, 1200 for the summary.
    assert sum(len(chunk) for chunk in seen) == 1500 + 1500 + 1200 + 1500
    assert len(seen) == 3 * 4
    assert len(report.summary) == 1200
    assert report.summary_source == "model"
    assert provider.closed is True
    assert recorded == [Usage(measured=False)] * 4  # each reply was cut, so no usage arrived
