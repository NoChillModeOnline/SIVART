"""status-note-drafter: draft a status note for a repository and propose writing it to Obsidian.

Read-only, like project-status: it reads the repository through `collect_facts`, and a model (when
one is up) writes the summary sentences from those facts as data, with no tools. Code builds the
note and the `obsidian.write` call: the path, the mode and every repository field. The model
supplies only the summary text. The call is proposed, never run: the owner sees it only once the
top-level run succeeds, and nothing is written until they approve it.
"""

import asyncio
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from packages.core.clock import utc_now
from packages.skills.collector import RepoFacts, collect_facts
from packages.skills.manifest import SkillManifest
from packages.skills.paths import resolve_within
from packages.skills.project_status import code_span, summarise
from packages.skills.registry import (
    ProposalRef,
    ProposalUnavailableError,
    SkillContext,
    SkillRegistry,
)
from packages.tools.obsidian import MAX_WRITE_CHARS, OBSIDIAN_WRITE
from packages.tools.registry import RiskTier

SKILL_ID = "status-note-drafter"
CUT_NOTICE = "\n\n_(cut short to fit one note)_\n"
_UNSAFE_NAME = re.compile(r"[^A-Za-z0-9 _-]+")


class StatusNoteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    root: str = Field(min_length=1, max_length=1024)
    # The day the note is for, YYYY-MM-DD. Default: today (UTC). Only names the note.
    note_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class StatusNoteDraft(BaseModel):
    """Everything but `content`'s summary sentences comes from code."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    root_name: str
    note_path: str
    content: str
    summary_source: Literal["model", "template"]
    degraded_reason: str | None = None
    # The proposed obsidian.write, or None with a reason code (e.g. no vault, no encryption key).
    proposal: ProposalRef | None = None
    proposal_reason: str | None = None


manifest = SkillManifest(
    id=SKILL_ID,
    version="1.0.0",
    description=(
        "Draft a status note for a repository and propose saving it to your Obsidian vault. "
        "Nothing is written until you approve it."
    ),
    input_model=StatusNoteInput,
    output_model=StatusNoteDraft,
    risk_tier=RiskTier.READ,
    approval_required=False,
    timeout_seconds=120,
    proposes=(OBSIDIAN_WRITE.name,),
)


def note_path(root_name: str, day: str) -> str:
    """A note at the vault's top level, which always exists, named by repository and day.

    Only letters, digits, spaces, `_` and `-` survive from the folder name, so it can never form
    a hidden file, a subfolder or a traversal.
    """
    safe = _UNSAFE_NAME.sub("-", root_name).strip(" -")[:60] or "repository"
    return f"SIVART status - {safe} - {day}.md"


def build_note(root_name: str, day: str, facts: RepoFacts, summary: str, source: str) -> str:
    """The note in Markdown. Repository text only ever appears inside code spans."""
    lines = [
        f"# Status: {code_span(root_name)} ({day})",
        "",
        # Model text is quoted line by line, so it can never add a heading or a section.
        *[f"> {line}" for line in summary.strip().splitlines() or [""]],
        "",
        "## Repository",
        f"- Branch: {code_span(facts.branch or 'unknown')}",
        f"- Head: {code_span(facts.head[:8]) if facts.head else 'no commits'}",
        f"- Changed files: {facts.changed_count}",
        f"- Untracked files: {facts.untracked_count}",
        "",
        "## Recent commits",
        *[f"- {code_span(c.sha[:8])} {code_span(c.subject)}" for c in facts.recent_commits],
        "",
        "## TODO and FIXME markers",
        *[f"- {code_span(b)}" for b in facts.blockers],
        "",
        f"_Drafted by SIVART ({SKILL_ID}); summary written by: {source}._",
        "",
    ]
    note = "\n".join(lines)
    if len(note) > MAX_WRITE_CHARS:
        note = note[: MAX_WRITE_CHARS - len(CUT_NOTICE)] + CUT_NOTICE
    return note


async def run_status_note(args: StatusNoteInput, ctx: SkillContext) -> StatusNoteDraft:
    root = resolve_within(args.root, ctx.roots)
    facts = await asyncio.to_thread(collect_facts, root, allowed_roots=ctx.roots)
    summary, source, reason = await summarise(facts, ctx)
    day = args.note_date or utc_now().date().isoformat()
    path = note_path(root.name, day)
    content = build_note(root.name, day, facts, summary, source)
    proposal: ProposalRef | None = None
    proposal_reason: str | None = None
    try:
        proposal = await ctx.propose(
            OBSIDIAN_WRITE.name, {"path": path, "content": content, "mode": "create"}
        )
    except ProposalUnavailableError as exc:
        proposal_reason = exc.reason  # the draft is still the result; it just cannot be saved
    return StatusNoteDraft(
        root_name=root.name,
        note_path=path,
        content=content,
        summary_source=source,
        degraded_reason=reason,
        proposal=proposal,
        proposal_reason=proposal_reason,
    )


def _fence_for(text: str) -> str:
    """A code fence longer than any run of backticks in `text`, so the note shows verbatim."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def render_markdown(draft: StatusNoteDraft) -> str:
    fence = _fence_for(draft.content)
    if draft.proposal is not None:
        saved = (
            f"Proposed saving it to Obsidian as {code_span(draft.note_path)}. "
            "It waits for your approval; nothing has been written."
        )
    else:
        saved = f"Not proposed for Obsidian ({draft.proposal_reason or 'unknown'})."
    return "\n".join(
        [
            f"# Status note draft: {code_span(draft.root_name)}",
            "",
            f"_{saved}_",
            "",
            f"{fence}markdown",
            draft.content,
            fence,
            "",
        ]
    )


async def _handle(args: BaseModel, ctx: SkillContext) -> BaseModel:
    if not isinstance(args, StatusNoteInput):
        raise TypeError(f"{SKILL_ID} received the wrong input model")
    return await run_status_note(args, ctx)


def _render(output: BaseModel) -> str:
    if not isinstance(output, StatusNoteDraft):
        raise TypeError(f"{SKILL_ID} rendered the wrong output model")
    return render_markdown(output)


def register(registry: SkillRegistry) -> None:
    registry.register(manifest, _handle, _render)
