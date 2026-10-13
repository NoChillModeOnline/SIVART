import pytest
from pydantic import ValidationError

from packages.tools.notes import NOTES_CREATE, NoteCreateArgs
from packages.tools.registry import RiskTier


def test_notes_create_is_an_internal_write_that_needs_a_key() -> None:
    assert NOTES_CREATE.name == "notes.create"
    assert NOTES_CREATE.risk_tier is RiskTier.WRITE_INTERNAL
    assert NOTES_CREATE.requires_idempotency_key is True
    assert NOTES_CREATE.args_model is NoteCreateArgs


def test_body_is_optional() -> None:
    assert NoteCreateArgs(title="t").body == ""


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"title": ""},
        {"title": "x" * 201},
        {"title": "t", "body": "x" * 10_001},
        {"title": "t", "unexpected": "field"},
        {"title": 7},
    ],
)
def test_invalid_arguments_are_rejected(arguments: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        NoteCreateArgs.model_validate(arguments)
