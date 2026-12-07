"""obsidian.*: search and read notes in the owner's Obsidian vault, and write them with approval.

The vault is a folder of Markdown files on this machine, named by OBSIDIAN_VAULT. Reads go through
``resolve_within`` (no traversal, no symlinks or junctions). Hidden folders (``.obsidian``,
``.git``, ``.trash``) and non-Markdown files are never visible. Writing is an EXTERNAL_EFFECT, so
the policy engine always parks it for the owner's approval. Note text is data from outside the
model's control; it is never treated as instructions. Errors report the exception type, never a
path or content.
"""

import asyncio
import os
import re
from pathlib import Path, PurePosixPath
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from packages.skills.paths import PathDeniedError, resolve_within
from packages.tools.registry import RiskTier, ToolSpec

MAX_READ_CHARS = 50_000
MAX_WRITE_CHARS = 20_000
MAX_QUERY_CHARS = 200
MAX_RESULTS = 20
MAX_FILES_SCANNED = 5_000
MAX_FILE_BYTES = 1_000_000  # larger notes are skipped by search
SNIPPET_CHARS = 160
_KEY = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_DENIED = "path is not a note in the vault"


class ObsidianConflictError(RuntimeError):
    """create found a different note already there. Nothing was changed."""


class ObsidianSearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=MAX_QUERY_CHARS)
    limit: int = Field(default=10, ge=1, le=MAX_RESULTS)


class ObsidianReadArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(
        min_length=1, max_length=300, description="Vault-relative, e.g. Daily/2026-11-03.md"
    )


class ObsidianWriteArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=300, description="Vault-relative .md path")
    content: str = Field(min_length=1, max_length=MAX_WRITE_CHARS)
    mode: Literal["create", "append"] = "create"


OBSIDIAN_SEARCH = ToolSpec(
    name="obsidian.search",
    description="Search the owner's Obsidian notes by file name or text. Read-only.",
    risk_tier=RiskTier.READ,
    args_model=ObsidianSearchArgs,
)
OBSIDIAN_READ = ToolSpec(
    name="obsidian.read",
    description="Read one Obsidian note by its vault-relative path. Read-only.",
    risk_tier=RiskTier.READ,
    args_model=ObsidianReadArgs,
)
OBSIDIAN_WRITE = ToolSpec(
    name="obsidian.write",
    description="Create a new Obsidian note, or append to one. Needs the owner's approval.",
    risk_tier=RiskTier.EXTERNAL_EFFECT,
    args_model=ObsidianWriteArgs,
)


def vault_tools(vault: Path | None) -> tuple[ToolSpec, ...]:
    """The Obsidian tools, or none when no vault is configured."""
    return () if vault is None else (OBSIDIAN_SEARCH, OBSIDIAN_READ, OBSIDIAN_WRITE)


def _hidden(part: str) -> bool:
    return part.startswith(".")


def _note_parts(relative: str) -> tuple[str, ...]:
    """Validate a vault-relative note path; return its parts. Rejects anything else."""
    if "\\" in relative or ":" in relative or relative.startswith("/"):
        raise PathDeniedError(_DENIED)
    parts = PurePosixPath(relative).parts
    if not parts or any(p in ("", ".", "..") or _hidden(p) for p in parts):
        raise PathDeniedError(_DENIED)
    if not parts[-1].lower().endswith(".md"):
        raise PathDeniedError(_DENIED)
    return parts


def _existing_note(vault: Path, relative: str) -> Path:
    parts = _note_parts(relative)
    note = resolve_within(vault.joinpath(*parts), [vault])
    if not note.is_file():
        raise PathDeniedError(_DENIED)
    return note


def _is_link(path: Path) -> bool:
    return path.is_symlink() or os.path.isjunction(path)


def _snippet(text: str, needle: str) -> str:
    index = text.lower().find(needle.lower())
    if index < 0:
        return ""
    start = max(0, index - SNIPPET_CHARS // 4)
    return " ".join(text[start : start + SNIPPET_CHARS].split())


def _search(vault: Path, query: str, limit: int) -> tuple[list[dict[str, str]], bool]:
    """Matches, and whether the file cap cut the scan short (the vault was not fully searched)."""
    needle = query.lower()
    matches: list[dict[str, str]] = []
    scanned = 0
    for folder, dirs, files in os.walk(vault, followlinks=False):
        here = Path(folder)
        dirs[:] = sorted(d for d in dirs if not _hidden(d) and not _is_link(here / d))
        for name in sorted(files):
            if _hidden(name) or not name.lower().endswith(".md") or _is_link(here / name):
                continue
            scanned += 1
            if scanned > MAX_FILES_SCANNED:
                return matches, True
            path = here / name
            relative = path.relative_to(vault).as_posix()
            try:
                if path.stat().st_size > MAX_FILE_BYTES:
                    continue
                text = path.read_text("utf-8", errors="replace")
            except OSError:
                continue
            if needle in name.lower() or needle in text.lower():
                matches.append({"path": relative, "snippet": _snippet(text, query)})
            if len(matches) >= limit:
                return matches, False
    return matches, False


class ObsidianSearchHandler:
    def __init__(self, vault: Path) -> None:
        self._vault = vault

    async def __call__(self, arguments: BaseModel, idempotency_key: str | None) -> dict[str, Any]:
        args = ObsidianSearchArgs.model_validate(arguments.model_dump())
        matches, truncated = await asyncio.to_thread(_search, self._vault, args.query, args.limit)
        return {"matches": matches, "truncated": truncated}


class ObsidianReadHandler:
    def __init__(self, vault: Path) -> None:
        self._vault = vault

    async def __call__(self, arguments: BaseModel, idempotency_key: str | None) -> dict[str, Any]:
        args = ObsidianReadArgs.model_validate(arguments.model_dump())

        def read() -> dict[str, Any]:
            note = _existing_note(self._vault, args.path)
            text = note.read_text("utf-8", errors="replace")
            return {
                "path": note.relative_to(self._vault.resolve()).as_posix(),
                "content": text[:MAX_READ_CHARS],
                "truncated": len(text) > MAX_READ_CHARS,
            }

        return await asyncio.to_thread(read)


class ObsidianWriteHandler:
    """Create a note (never overwriting a different one) or append once per idempotency key."""

    def __init__(self, vault: Path) -> None:
        self._vault = vault

    async def __call__(self, arguments: BaseModel, idempotency_key: str | None) -> dict[str, Any]:
        args = ObsidianWriteArgs.model_validate(arguments.model_dump())
        if idempotency_key is None or not _KEY.fullmatch(idempotency_key):
            raise ValueError("obsidian.write needs a valid idempotency key")
        if args.mode == "create":
            return await asyncio.to_thread(self._create, args)
        return await asyncio.to_thread(self._append, args, idempotency_key)

    def _create(self, args: ObsidianWriteArgs) -> dict[str, Any]:
        parts = _note_parts(args.path)
        folder = resolve_within(self._vault.joinpath(*parts[:-1]), [self._vault])
        if not folder.is_dir():
            raise PathDeniedError(_DENIED)
        target = folder / parts[-1]
        # Written aside, then linked in: link fails if the target exists, so a note appears whole or
        # not at all. A crash mid-write must not leave a cut-short note that blocks every retry.
        scratch = folder / f".sivart-{uuid4().hex}.tmp"
        try:
            with scratch.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(args.content)
            os.link(scratch, target)
        except FileExistsError:
            if _is_link(target) or not target.is_file():
                raise PathDeniedError(_DENIED) from None
            if target.read_text("utf-8") != args.content:
                raise ObsidianConflictError("a different note already exists there") from None
            return {"path": "/".join(parts), "created": False}
        finally:
            scratch.unlink(missing_ok=True)
        return {"path": "/".join(parts), "created": True}

    def _append(self, args: ObsidianWriteArgs, key: str) -> dict[str, Any]:
        note = _existing_note(self._vault, args.path)
        marker = f"<!-- sivart:{key} -->"
        existing = note.read_text("utf-8")
        relative = note.relative_to(self._vault.resolve()).as_posix()
        if marker in existing:
            return {"path": relative, "appended": False}
        lead = "" if existing.endswith("\n") or not existing else "\n"
        with note.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(f"{lead}{marker}\n{args.content}\n")
        return {"path": relative, "appended": True}
