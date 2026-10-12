import pytest

from packages.core.settings import Settings


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests hermetic: no setting leaks in from the shell."""
    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)
