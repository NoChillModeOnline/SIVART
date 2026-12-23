"""The four DAG stages: what each records, which model it uses, and what a failure leaves behind."""

import subprocess
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest

from packages.runtime.provider import STAGES, ProviderEvent, Stage
from packages.skills.project_status import (
    SYSTEM_PROMPT,
    ProjectStatusInput,
    run_project_status,
)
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


async def _run(
    repo: Path, providers: dict[Stage, FakeProvider]
) -> tuple[object, list[tuple[Stage, str]]]:
    seen: list[tuple[Stage, str]] = []

    async def on_text(chunk: str) -> None:
        return None

    async def on_stage(stage: Stage, state: str, model: str | None) -> None:
        seen.append((stage, state))

    async def stage_provider(stage: Stage) -> FakeProvider | None:
        return providers.get(stage)

    ctx = SkillContext(
        roots=(repo,),
        provider=FakeProvider(["Main is quiet."]),
        on_text=on_text,
        on_stage=on_stage,
        stage_provider=stage_provider,
    )
    return await run_project_status(ProjectStatusInput(root=str(repo)), ctx), seen


async def test_each_stage_runs_in_order_with_its_own_model(repo: Path) -> None:
    picks: dict[Stage, FakeProvider] = {
        "SCANNER": FakeProvider(["scan notes"]),
        "PLANNER": FakeProvider(["the plan"]),
        "WORKER": FakeProvider(["Main is healthy."]),
        "AUDITOR": FakeProvider(["looks right"]),
    }
    report, seen = await _run(repo, picks)

    assert seen == [
        (stage, state)
        for stage in ("SCANNER", "PLANNER", "WORKER", "AUDITOR")
        for state in ("running", "completed")
    ]
    assert report.summary == "Main is healthy."  # type: ignore[attr-defined]
    assert report.degraded_reason is None  # type: ignore[attr-defined]
    # Each stage sees what the one before it wrote, as data.
    assert "scan notes" in picks["PLANNER"].calls[0].user
    assert "the plan" in picks["WORKER"].calls[0].user
    assert picks["WORKER"].calls[0].system == SYSTEM_PROMPT
    assert "Main is healthy." in picks["AUDITOR"].calls[0].user


@pytest.mark.parametrize("failing", ["SCANNER", "PLANNER", "WORKER"])
async def test_a_failed_stage_stops_the_pipeline_and_uses_the_template(
    repo: Path, failing: Stage
) -> None:
    report, seen = await _run(repo, {failing: FakeProvider([], error="timeout")})

    assert report.summary_source == "template"  # type: ignore[attr-defined]
    assert report.degraded_reason == "timeout"  # type: ignore[attr-defined]
    assert seen[-1] == (failing, "failed")


async def test_a_commit_that_does_not_exist_fails_the_audit(repo: Path) -> None:
    report, seen = await _run(repo, {"WORKER": FakeProvider(["Head is deadbeef1234."])})

    assert report.summary_source == "template"  # type: ignore[attr-defined]
    assert report.degraded_reason == "audit_failed"  # type: ignore[attr-defined]
    assert seen[-1] == ("AUDITOR", "failed")


async def test_a_failed_review_keeps_the_checked_summary_and_says_so(repo: Path) -> None:
    report, seen = await _run(repo, {"AUDITOR": FakeProvider([], error="upstream_error")})

    assert report.summary == "Main is quiet."  # type: ignore[attr-defined]
    assert report.summary_source == "model"  # type: ignore[attr-defined]
    assert report.degraded_reason == "review_unavailable"  # type: ignore[attr-defined]
    assert seen[-1] == ("AUDITOR", "failed")


async def test_without_a_model_every_stage_is_reported_as_not_run(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(FakeProvider, "is_model", False)

    report, seen = await _run(repo, {})

    assert seen == [(stage, "not_run") for stage in STAGES]
    assert report.summary_source == "template"  # type: ignore[attr-defined]


def test_fake_provider_still_matches_the_protocol() -> None:
    stream: AsyncGenerator[ProviderEvent] = FakeProvider([]).stream("s", "u")
    assert stream is not None
