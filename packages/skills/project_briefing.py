"""project-briefing: a briefing on a repository, built from specialist sub-agents (ADR 0004).

It starts `project-status` and, unless asked not to, `status-note-drafter` as child runs and
puts their results together. It reads nothing itself and proposes nothing itself: the only
effect the whole run can lead to is the status note the drafter proposes, which waits for the
owner's approval and is shown to them only if this run succeeds (ADR 0009). A child that fails
is reported by status; the briefing goes on with what it has.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from packages.skills.manifest import SkillManifest
from packages.skills.project_status import SKILL_ID as STATUS_ID
from packages.skills.project_status import ProjectStatusReport, code_span
from packages.skills.registry import ChildRunFailed, ProposalRef, SkillContext, SkillRegistry
from packages.skills.status_note import SKILL_ID as NOTE_ID
from packages.skills.status_note import StatusNoteDraft
from packages.tools.registry import RiskTier

SKILL_ID = "project-briefing"


class ProjectBriefingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    root: str = Field(min_length=1, max_length=1024)
    include_status_note: bool = True


class ProjectBriefing(BaseModel):
    """Only fields copied from the children's validated outputs, plus child statuses."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    root_name: str | None
    summary: str | None
    summary_source: Literal["model", "template"] | None
    status_child: str  # succeeded, or the child's final status
    note_child: str  # succeeded, skipped, or the child's final status
    note_path: str | None = None
    proposal: ProposalRef | None = None
    proposal_reason: str | None = None


manifest = SkillManifest(
    id=SKILL_ID,
    version="1.1.0",
    description=(
        "Briefing on a repository from the project-status and status-note-drafter sub-agents. "
        "A drafted status note is saved to Obsidian only if you approve it."
    ),
    input_model=ProjectBriefingInput,
    output_model=ProjectBriefing,
    risk_tier=RiskTier.READ,
    approval_required=False,
    timeout_seconds=1500,  # two children of up to 600 s each
    spawns=(STATUS_ID, NOTE_ID),
)


async def run_project_briefing(args: ProjectBriefingInput, ctx: SkillContext) -> ProjectBriefing:
    report: ProjectStatusReport | None = None
    status_child = "succeeded"
    try:
        result = await ctx.spawn(STATUS_ID, {"root": args.root})
        report = ProjectStatusReport.model_validate(result.model_dump())
    except ChildRunFailed as exc:
        status_child = exc.status

    draft: StatusNoteDraft | None = None
    note_child = "skipped"
    if args.include_status_note:
        try:
            result = await ctx.spawn(NOTE_ID, {"root": args.root})
            draft = StatusNoteDraft.model_validate(result.model_dump())
            note_child = "succeeded"
        except ChildRunFailed as exc:
            note_child = exc.status

    return ProjectBriefing(
        root_name=report.root_name if report else (draft.root_name if draft else None),
        summary=report.summary if report else None,
        summary_source=report.summary_source if report else None,
        status_child=status_child,
        note_child=note_child,
        note_path=draft.note_path if draft else None,
        proposal=draft.proposal if draft else None,
        proposal_reason=draft.proposal_reason if draft else None,
    )


def render_markdown(briefing: ProjectBriefing) -> str:
    name = code_span(briefing.root_name) if briefing.root_name else "repository"
    lines = [f"# Project briefing: {name}", ""]
    if briefing.summary is not None:
        lines += [
            f"_Summary source: {briefing.summary_source}_",
            "",
            *[f"> {line}" for line in briefing.summary.splitlines() or [""]],
            "",
        ]
    else:
        lines += [f"_No status report ({code_span(briefing.status_child)})._", ""]
    lines.append("## Status note")
    if briefing.proposal is not None and briefing.note_path is not None:
        lines.append(
            f"A status note, {code_span(briefing.note_path)}, waits for your approval. "
            "Nothing has been written to Obsidian."
        )
    elif briefing.note_child == "skipped":
        lines.append("Not drafted (not asked for).")
    elif briefing.note_child != "succeeded":
        lines.append(f"Not drafted ({code_span(briefing.note_child)}).")
    else:
        lines.append(
            f"Drafted, but not proposed ({code_span(briefing.proposal_reason or 'unknown')})."
        )
    lines.append("")
    return "\n".join(lines)


async def _handle(args: BaseModel, ctx: SkillContext) -> BaseModel:
    if not isinstance(args, ProjectBriefingInput):
        raise TypeError(f"{SKILL_ID} received the wrong input model")
    return await run_project_briefing(args, ctx)


def _render(output: BaseModel) -> str:
    if not isinstance(output, ProjectBriefing):
        raise TypeError(f"{SKILL_ID} rendered the wrong output model")
    return render_markdown(output)


def register(registry: SkillRegistry) -> None:
    registry.register(manifest, _handle, _render)
