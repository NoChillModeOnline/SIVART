from pathlib import Path
from typing import cast

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from apps.api.toolset import ToolDeps, build_handlers, gate_registry, proposer_registry
from packages.tools.fake_tasks import FAKE_TASKS_CREATE, SqlFakeTaskAdapter
from packages.tools.notes import NOTES_CREATE
from packages.tools.obsidian import OBSIDIAN_WRITE
from packages.tools.registry import RiskTier


@pytest.fixture(params=[None, Path("vault")], ids=["no-vault", "vault"])
def vault(request: pytest.FixtureRequest) -> Path | None:
    return cast("Path | None", request.param)


def test_proposer_tools_are_a_subset_of_gate_tools(vault: Path | None) -> None:
    assert set(proposer_registry(vault).names()) <= set(gate_registry(vault).names())


def test_every_gate_tool_has_a_handler_and_no_extras(vault: Path | None) -> None:
    engine: AsyncEngine = create_async_engine("postgresql+asyncpg://u:p@localhost/db")
    handlers = build_handlers(ToolDeps(engine, SqlFakeTaskAdapter(engine), vault))
    assert sorted(handlers) == gate_registry(vault).names()


def test_registry_contents_match_the_previous_wiring() -> None:
    assert gate_registry(None).names() == sorted([NOTES_CREATE.name, FAKE_TASKS_CREATE.name])
    assert proposer_registry(None).names() == [NOTES_CREATE.name]
    with_vault = gate_registry(Path("v")).names()
    obsidian = ["obsidian.read", "obsidian.search", "obsidian.write"]
    assert with_vault == sorted([NOTES_CREATE.name, FAKE_TASKS_CREATE.name, *obsidian])
    assert proposer_registry(Path("v")).names() == sorted([NOTES_CREATE.name, *obsidian])


def test_demo_adapter_is_gated_but_never_proposable(vault: Path | None) -> None:
    assert FAKE_TASKS_CREATE.name in gate_registry(vault).names()
    assert FAKE_TASKS_CREATE.name not in proposer_registry(vault).names()


def test_obsidian_write_stays_an_external_effect() -> None:
    assert OBSIDIAN_WRITE.risk_tier is RiskTier.EXTERNAL_EFFECT
    assert NOTES_CREATE.risk_tier is RiskTier.WRITE_INTERNAL  # the only allowlisted tool
