"""The tool set, defined once: what the gate knows, what a model may propose, what runs.

Each tool pairs its spec with its handler factory, so the gate registry, the proposer registry
and the executor's handlers cannot drift apart. `fake.tasks.create` is a demo adapter and is
never proposable, and neither is `calendar.sync` (an external read the owner API starts).
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncEngine

from packages.integrations.outlook.store import CalendarStore
from packages.integrations.outlook.sync import CALENDAR_SYNC, CalendarSyncHandler, ProviderResolver
from packages.policy.executor import ToolHandler
from packages.tools.fake_tasks import FAKE_TASKS_CREATE, FakeTasksCreateHandler, SqlFakeTaskAdapter
from packages.tools.notes import NOTES_CREATE, NotesCreateHandler
from packages.tools.obsidian import (
    OBSIDIAN_READ,
    OBSIDIAN_SEARCH,
    OBSIDIAN_WRITE,
    ObsidianReadHandler,
    ObsidianSearchHandler,
    ObsidianWriteHandler,
)
from packages.tools.registry import ToolRegistry, ToolSpec


@dataclass(frozen=True)
class ToolDeps:
    database: AsyncEngine
    tasks: SqlFakeTaskAdapter
    vault: Path | None
    calendars: CalendarStore
    calendar_providers: ProviderResolver


@dataclass(frozen=True)
class ToolDef:
    spec: ToolSpec
    proposable: bool
    needs_vault: bool
    make_handler: Callable[[ToolDeps], ToolHandler]


def _vault(deps: ToolDeps) -> Path:
    if deps.vault is None:  # unreachable: needs_vault tools are filtered out first
        raise ValueError("vault_required")
    return deps.vault


TOOL_DEFS: tuple[ToolDef, ...] = (
    ToolDef(NOTES_CREATE, True, False, lambda d: NotesCreateHandler(d.database)),
    ToolDef(FAKE_TASKS_CREATE, False, False, lambda d: FakeTasksCreateHandler(d.tasks)),
    ToolDef(OBSIDIAN_SEARCH, True, True, lambda d: ObsidianSearchHandler(_vault(d))),
    ToolDef(OBSIDIAN_READ, True, True, lambda d: ObsidianReadHandler(_vault(d))),
    ToolDef(OBSIDIAN_WRITE, True, True, lambda d: ObsidianWriteHandler(_vault(d))),
    # An external read: gated, allowlisted in main.py, and never proposable by a model.
    ToolDef(
        CALENDAR_SYNC,
        False,
        False,
        lambda d: CalendarSyncHandler(d.calendars, d.calendar_providers),
    ),
)


def _active(vault: Path | None) -> list[ToolDef]:
    return [d for d in TOOL_DEFS if vault is not None or not d.needs_vault]


def gate_registry(vault: Path | None) -> ToolRegistry:
    """Every tool the gate can authorize."""
    return ToolRegistry([d.spec for d in _active(vault)])


def proposer_registry(vault: Path | None) -> ToolRegistry:
    """Only what a model may propose. Never holds demo adapters."""
    return ToolRegistry([d.spec for d in _active(vault) if d.proposable])


def build_handlers(deps: ToolDeps) -> dict[str, ToolHandler]:
    """One handler per gate tool, keyed by tool name."""
    return {d.spec.name: d.make_handler(deps) for d in _active(deps.vault)}
