import subprocess
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError

from packages.runtime.nomodel import NoModelProvider
from packages.runtime.provider import ModelProvider
from packages.skills.manifest import SkillManifest
from packages.skills.paths import PathDeniedError
from packages.skills.project_status import (
    SYSTEM_PROMPT,
    ProjectStatusInput,
    ProjectStatusReport,
    manifest,
    render_markdown,
    run_project_status,
)
from packages.skills.registry import DuplicateSkillError, SkillContext, SkillRegistry
from packages.tools.registry import RiskTier
from tests.fakes import FakeProvider

_GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Loose(BaseModel):
    pass


def _manifest(**over: object) -> SkillManifest:
    base: dict[str, object] = {
        "id": "demo",
        "version": "1.0.0",
        "description": "d",
        "input_model": _Strict,
        "output_model": _Strict,
        "risk_tier": RiskTier.READ,
        "approval_required": False,
        "timeout_seconds": 30,
    }
    return SkillManifest.model_validate({**base, **over})


def test_manifest_input_must_forbid_extra_fields() -> None:
    with pytest.raises(ValidationError):
        _manifest(input_model=_Loose)


def test_external_effects_always_require_approval() -> None:
    with pytest.raises(ValidationError):
        _manifest(risk_tier=RiskTier.EXTERNAL_EFFECT, approval_required=False)
    assert _manifest(risk_tier=RiskTier.EXTERNAL_EFFECT, approval_required=True)


def test_manifest_hash_is_stable_and_changes_with_any_declared_permission() -> None:
    assert _manifest().manifest_hash == _manifest().manifest_hash
    assert _manifest().manifest_hash != _manifest(version="1.0.1").manifest_hash
    assert _manifest().manifest_hash != _manifest(risk_tier=RiskTier.WRITE_INTERNAL).manifest_hash
    assert _manifest().manifest_hash != _manifest(schedulable=True).manifest_hash


def test_registry_rejects_duplicates_and_unknown_ids() -> None:
    async def handler(args: BaseModel, ctx: SkillContext) -> ProjectStatusReport:
        raise AssertionError

    registry = SkillRegistry()
    registry.register(_manifest(), handler)
    with pytest.raises(DuplicateSkillError):
        registry.register(_manifest(), handler)
    assert registry.get("missing") is None
    assert [s.manifest.id for s in registry.all()] == ["demo"]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    for args in (["init", "-b", "main"], ["commit", "--allow-empty", "-m", "first commit"]):
        subprocess.run([*_GIT, "-C", str(root), *args], check=True, capture_output=True)  # noqa: S603
    return root


def _ctx(root: Path, provider: ModelProvider, sink: list[str] | None = None) -> SkillContext:
    async def on_text(chunk: str) -> None:
        if sink is not None:
            sink.append(chunk)

    return SkillContext(roots=(root,), provider=provider, on_text=on_text)


async def test_project_status_uses_the_model_for_prose_only(repo: Path) -> None:
    seen: list[str] = []
    provider = FakeProvider(["Repo ", "is healthy."])
    report = await run_project_status(
        ProjectStatusInput(root=str(repo)), _ctx(repo, provider, seen)
    )
    assert report.summary == "Repo is healthy."
    assert report.summary_source == "model"
    assert report.facts.branch == "main"
    assert seen == ["Repo ", "is healthy."] * 4  # one reply per stage, all shown as commentary
    assert provider.calls[2].system == SYSTEM_PROMPT
    assert all('"branch": "main"' in call.user for call in provider.calls)


async def test_no_model_falls_back_to_a_deterministic_template(repo: Path) -> None:
    report = await run_project_status(
        ProjectStatusInput(root=str(repo)), _ctx(repo, NoModelProvider())
    )
    assert report.summary_source == "template"
    assert "main" in report.summary
    assert report.degraded_reason is None


async def test_provider_failure_degrades_to_the_template_with_a_reason_code(repo: Path) -> None:
    report = await run_project_status(
        ProjectStatusInput(root=str(repo)), _ctx(repo, FakeProvider([], error="timeout"))
    )
    assert report.summary_source == "template"
    assert report.degraded_reason == "timeout"


async def test_model_summary_is_length_capped(repo: Path) -> None:
    report = await run_project_status(
        ProjectStatusInput(root=str(repo)), _ctx(repo, FakeProvider(["x" * 5000]))
    )
    assert len(report.summary) <= 1200


async def test_a_root_outside_the_approved_roots_is_denied(repo: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(PathDeniedError):
        await run_project_status(ProjectStatusInput(root=str(other)), _ctx(repo, NoModelProvider()))


async def test_hostile_repo_text_cannot_change_structure_or_markup(repo: Path) -> None:
    (repo / "README.md").write_text(
        "TODO # Injected heading\nTODO ```\n## fence break\n", encoding="utf-8"
    )
    report = await run_project_status(
        ProjectStatusInput(root=str(repo)), _ctx(repo, NoModelProvider())
    )
    markdown = render_markdown(report)
    assert "\n# Injected heading" not in markdown
    assert "\n## fence break" not in markdown
    assert "`TODO # Injected heading`" in markdown


def test_the_skill_manifest_is_read_only_and_needs_no_approval() -> None:
    assert manifest.risk_tier is RiskTier.READ
    assert manifest.approval_required is False
    assert manifest.id == "project-status"
