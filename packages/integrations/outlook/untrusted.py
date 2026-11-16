"""Text that came from outside the application: event subjects, locations, names.

It is data to show the owner, never input to a decision. The type is deliberately not a `str`: a
tool argument model, an approval card or a policy rule that expects a `str` refuses it, and
formatting or logging it shows only its length. The one way to read it is `reveal()`, which a
display layer calls.
"""

from typing import Any, NoReturn

from pydantic import GetCoreSchemaHandler
from pydantic_core import core_schema

MAX_UNTRUSTED_LENGTH = 10_000


class UntrustedText:
    __slots__ = ("_text",)

    def __init__(self, text: str) -> None:
        if len(text) > MAX_UNTRUSTED_LENGTH:
            raise ValueError("untrusted text is too long")
        object.__setattr__(self, "_text", text)

    def reveal(self) -> str:
        """The text itself, for display only. Never pass the result to a tool, policy or prompt."""
        text: str = object.__getattribute__(self, "_text")
        return text

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError("UntrustedText is immutable")

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError("UntrustedText is immutable")

    def __repr__(self) -> str:
        return f"UntrustedText(<{len(self.reveal())} characters>)"

    __str__ = __repr__

    def __eq__(self, other: object) -> bool:
        return isinstance(other, UntrustedText) and self.reveal() == other.reveal()

    def __hash__(self) -> int:
        return hash(("UntrustedText", self.reveal()))

    @classmethod
    def __get_pydantic_core_schema__(
        cls, source: type[Any], handler: GetCoreSchemaHandler
    ) -> core_schema.CoreSchema:
        return core_schema.no_info_plain_validator_function(
            _validate,
            serialization=core_schema.plain_serializer_function_ser_schema(
                _reveal, return_schema=core_schema.str_schema(), when_used="json"
            ),
        )


def _validate(value: object) -> UntrustedText:
    if isinstance(value, UntrustedText):
        return value
    if isinstance(value, str):
        return UntrustedText(value)
    raise ValueError("expected text")


def _reveal(value: UntrustedText) -> str:
    """JSON output carries the text, for the owner's own view; python output keeps the wrapper."""
    return value.reveal()
