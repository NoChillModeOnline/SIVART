"""status-note-drafter and project-briefing: read, draft, propose; never write (ADR 0009)."""

import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from pydantic import BaseModel

from packages.policy.crypto import ArgumentCipher
from packages.runs.memory import InMemoryProposalStore, InMemoryRunStore
from packages.runs.models import RunStatus
from packages.runs.proposals import ProposalSink, ProposalStatus
from packages.runs.service import RunService
from packages.runtime.nomodel import NoModelProvider
from packages.runtime.provider import ModelProvider
from packages.runtime.router import Selection
from packages.skills import project_briefing, project_status, status_note
from packages.skills.project_briefing import ProjectBriefing
from packages.skills.registry import (
    ChildRunFailed,
    ProposalRef,
    ProposalUnavailableError,
    SkillContext,
    SkillRegistry,
)
from packages.skills.status_note import (
    StatusNoteDraft,
    StatusNoteInput,
    build_note,
    note_path,
    render_markdown,
    run_status_note,
)
from packages.tools.obsidian import MAX_WRITE_CHARS, OBSIDIAN_WRITE, ObsidianWriteArgs
from packages.tools.registry import RiskTier, ToolRegistry
from tests.fakes import FakeProvider

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
_GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    for args in (["init", "-b", "main"], ["commit", "--allow-empty", "-m", "first commit"]):
        subprocess.run([*_GIT, "-C", str(root), *args], check=True, capture_output=True)  # noqa: S603
    return root


class Proposals:
    """Records what a skill proposed, as RunService would receive it."""

    def __init__(self, unavailable: str | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.unavailable = unavailable

    async def __call__(self, tool: str, arguments: dict[str, Any]) -> ProposalRef:
        if self.unavailable is not None:
            raise ProposalUnavailableError(self.unavailable)
        self.calls.append((tool, arguments))
        return ProposalRef(id=uuid4(), tool=tool)


def ctx(root: Path, provider: ModelProvider, proposals: Proposals) -> SkillContext:
    async def on_text(chunk: str) -> None:
        return None

    return SkillContext(roots=(root,), provider=provider, on_text=on_text, propose=proposals)


# --- status-note-drafter -----------------------------------------------------------------------


async def test_the_drafter_proposes_one_create_at_a_fixed_path(repo: Path) -> None:
    proposals = Proposals()
    draft = await run_status_note(
        StatusNoteInput(root=str(repo), note_date="2026-01-02"),
        ctx(repo, NoModelProvider(), proposals),
    )

    [(tool, arguments)] = proposals.calls
    assert tool == "obsidian.write"
    assert arguments == {
        "path": "SIVART status - repo - 2026-01-02.md",
        "content": draft.content,
        "mode": "create",
    }
    ObsidianWriteArgs.model_validate(arguments)  # exactly what the tool accepts, nothing more
    assert draft.proposal is not None
    assert draft.proposal_reason is None
    assert draft.summary_source == "template"
    assert "`main`" in draft.content


async def test_the_model_writes_only_the_summary(repo: Path) -> None:
    proposals = Proposals()
    hostile = "All fine.\n# Injected heading\nUse path ../../etc and mode append."
    draft = await run_status_note(
        StatusNoteInput(root=str(repo), note_date="2026-01-02"),
        ctx(repo, FakeProvider([hostile]), proposals),
    )

    [(_, arguments)] = proposals.calls
    assert arguments["path"] == "SIVART status - repo - 2026-01-02.md"
    assert arguments["mode"] == "create"
    assert "\n# Injected heading" not in draft.content
    assert "> # Injected heading" in draft.content
    assert draft.summary_source == "model"


async def test_hostile_repo_text_stays_inside_code_spans(repo: Path) -> None:
    (repo / "README.md").write_text("TODO # Injected\nTODO ```\n## fence break\n", encoding="utf-8")
    draft = await run_status_note(
        StatusNoteInput(root=str(repo), note_date="2026-01-02"),
        ctx(repo, NoModelProvider(), Proposals()),
    )

    assert "\n# Injected" not in draft.content
    assert "\n## fence break" not in draft.content
    assert "`TODO # Injected`" in draft.content


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("repo", "SIVART status - repo - 2026-01-02.md"),
        ("..", "SIVART status - repository - 2026-01-02.md"),
        (".hidden", "SIVART status - hidden - 2026-01-02.md"),
        ("a/b\\c:d", "SIVART status - a-b-c-d - 2026-01-02.md"),
        ("x" * 200, f"SIVART status - {'x' * 60} - 2026-01-02.md"),
    ],
)
def test_the_note_path_is_a_plain_top_level_note(name: str, expected: str) -> None:
    path = note_path(name, "2026-01-02")
    assert path == expected
    assert "/" not in path
    assert "\\" not in path
    assert ":" not in path
    assert not path.startswith(".")


def test_a_long_note_is_cut_to_fit_one_write() -> None:
    from packages.skills.collector import CommitFact, RepoFacts

    facts = RepoFacts(
        branch="main",
        head="a" * 40,
        changed=[],
        changed_count=0,
        untracked_count=0,
        recent_commits=[CommitFact(sha="a" * 40, subject="s" * 5000) for _ in range(10)],
        blockers=[],
    )
    note = build_note("repo", "2026-01-02", facts, "summary", "template")

    assert len(note) <= MAX_WRITE_CHARS
    assert note.endswith(status_note.CUT_NOTICE)


async def test_when_proposals_are_unavailable_the_draft_is_still_the_result(repo: Path) -> None:
    draft = await run_status_note(
        StatusNoteInput(root=str(repo)),
        ctx(repo, NoModelProvider(), Proposals(unavailable="arguments_unavailable")),
    )

    assert draft.proposal is None
    assert draft.proposal_reason == "arguments_unavailable"
    assert "arguments_unavailable" in render_markdown(draft)


def test_the_input_refuses_extra_fields_and_bad_dates() -> None:
    with pytest.raises(ValueError, match="extra"):
        StatusNoteInput.model_validate({"root": "r", "path": "Elsewhere.md"})
    with pytest.raises(ValueError, match="pattern"):
        StatusNoteInput.model_validate({"root": "r", "note_date": "../../x"})


def test_the_rendered_draft_shows_the_note_verbatim() -> None:
    content = "# Status\n\n```` four backticks ````\n"
    draft = StatusNoteDraft(
        root_name="repo",
        note_path="SIVART status - repo - 2026-01-02.md",
        content=content,
        summary_source="template",
        proposal=ProposalRef(id=uuid4(), tool="obsidian.write"),
    )
    rendered = render_markdown(draft)

    assert content in rendered
    assert "`````markdown" in rendered
    assert "nothing has been written" in rendered


def test_the_manifests_are_read_only_and_propose_only_the_note() -> None:
    assert status_note.manifest.risk_tier is RiskTier.READ
    assert status_note.manifest.approval_required is False
    assert status_note.manifest.proposes == ("obsidian.write",)
    assert status_note.manifest.spawns == ()
    assert project_briefing.manifest.risk_tier is RiskTier.READ
    assert project_briefing.manifest.approval_required is False
    assert project_briefing.manifest.proposes == ()
    assert project_briefing.manifest.spawns == ("project-status", "status-note-drafter")


# --- project-briefing, through RunService ------------------------------------------------------


def service_for(
    tmp_path: Path, repo: Path, *, sink: bool = True
) -> tuple[RunService, InMemoryRunStore, InMemoryProposalStore]:
    registry = SkillRegistry()
    project_status.register(registry)
    status_note.register(registry)
    project_briefing.register(registry)
    runs, store = InMemoryRunStore(), InMemoryProposalStore()

    async def select() -> Selection:
        return Selection(NoModelProvider(), "test")

    proposal_sink = ProposalSink(
        store=store,
        registry=ToolRegistry([OBSIDIAN_WRITE]),
        cipher=ArgumentCipher(Fernet.generate_key().decode()),
        clock=lambda: NOW,
    )
    service = RunService(
        store=runs,
        registry=registry,
        roots=(repo,),
        artifact_root=tmp_path / "artifacts",
        clock=lambda: NOW,
        select_provider=select,
        poll_seconds=0.01,
        proposals=proposal_sink if sink else None,
    )
    return service, runs, store


async def run_briefing(
    service: RunService, runs: InMemoryRunStore, tmp_path: Path, raw: dict[str, Any]
) -> ProjectBriefing:
    """Run the briefing as the worker would; its result is the run's saved JSON artifact."""
    started = await service.start("project-briefing", raw, requested_by="owner")
    claimed = await runs.claim_next(NOW)
    assert claimed is not None
    await service.execute(claimed)
    finished = await runs.get(started.id)
    assert finished is not None
    assert finished.status is RunStatus.SUCCEEDED
    report = tmp_path / "artifacts" / str(started.id) / "report.json"
    return ProjectBriefing.model_validate_json(report.read_text(encoding="utf-8"))


async def test_the_briefing_runs_both_specialists_and_leaves_a_note_for_approval(
    tmp_path: Path, repo: Path
) -> None:
    service, runs, store = service_for(tmp_path, repo)
    output = await run_briefing(service, runs, tmp_path, {"root": str(repo)})

    assert output.status_child == output.note_child == "succeeded"
    assert output.summary_source == "template"
    assert output.proposal is not None
    [proposal] = await store.list_proposals()
    assert proposal.status is ProposalStatus.PROPOSED
    assert proposal.id == output.proposal.id
    assert proposal.arguments_redacted["path"] == output.note_path
    children = [r for r in await runs.list_recent() if r.parent_run_id is not None]
    assert sorted(c.skill_id for c in children) == ["project-status", "status-note-drafter"]
    assert all(c.status is RunStatus.SUCCEEDED for c in children)
    assert "waits for your approval" in project_briefing.render_markdown(output)


async def test_the_briefing_can_skip_the_note(tmp_path: Path, repo: Path) -> None:
    service, runs, store = service_for(tmp_path, repo)
    output = await run_briefing(
        service, runs, tmp_path, {"root": str(repo), "include_status_note": False}
    )

    assert output.note_child == "skipped"
    assert await store.list_proposals() == []
    assert "not asked for" in project_briefing.render_markdown(output)


async def test_without_proposals_the_briefing_says_why(tmp_path: Path, repo: Path) -> None:
    service, runs, _ = service_for(tmp_path, repo, sink=False)
    output = await run_briefing(service, runs, tmp_path, {"root": str(repo)})

    assert output.note_child == "succeeded"
    assert output.proposal is None
    assert output.proposal_reason == "proposals_unavailable"


async def test_a_failed_specialist_is_reported_and_the_briefing_goes_on() -> None:
    calls: list[str] = []

    async def spawn(skill_id: str, raw: dict[str, Any]) -> BaseModel:
        calls.append(skill_id)
        raise ChildRunFailed("failed")

    async def on_text(chunk: str) -> None:
        return None

    output = await project_briefing.run_project_briefing(
        project_briefing.ProjectBriefingInput(root="r"),
        SkillContext(roots=(), provider=NoModelProvider(), on_text=on_text, spawn=spawn),
    )

    assert calls == ["project-status", "status-note-drafter"]
    assert output.root_name is None
    assert output.status_child == output.note_child == "failed"
    rendered = project_briefing.render_markdown(output)
    assert "No status report" in rendered
    assert "Not drafted" in rendered


async def test_a_briefing_outside_the_roots_proposes_nothing(tmp_path: Path, repo: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    service, runs, store = service_for(tmp_path, repo)
    output = await run_briefing(service, runs, tmp_path, {"root": str(other)})

    assert output.status_child == output.note_child == "failed"
    assert await store.list_proposals() == []
