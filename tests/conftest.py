import pytest
from pydantic import BaseModel, ConfigDict

from packages.core.settings import Settings
from packages.tools.registry import RiskTier, ToolRegistry, ToolSpec


class SearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str


class NoteArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    body: str = ""


class EmailArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to: str
    subject: str
    token: str | None = None


@pytest.fixture
def registry() -> ToolRegistry:
    return ToolRegistry(
        [
            ToolSpec(
                name="search.notes",
                description="Search notes",
                risk_tier=RiskTier.READ,
                args_model=SearchArgs,
            ),
            ToolSpec(
                name="notes.create",
                description="Create a note",
                risk_tier=RiskTier.WRITE_INTERNAL,
                args_model=NoteArgs,
            ),
            ToolSpec(
                name="email.send",
                description="Send an email",
                risk_tier=RiskTier.EXTERNAL_EFFECT,
                args_model=EmailArgs,
            ),
        ]
    )


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests hermetic: no setting leaks in from the shell."""
    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)
