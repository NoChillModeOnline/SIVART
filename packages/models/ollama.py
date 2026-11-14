"""Local proposer: the same contract as AnthropicProposer, against an Ollama server on this machine.

Nothing leaves the machine. The reply is untrusted, so it is parsed into a strict shape first and
then handled exactly like the hosted model's: one tool call at most, registered tools only.
"""

from typing import Any

import httpx
import structlog
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from packages.models.proposer import (
    MAX_REQUEST_LENGTH,
    SYSTEM_PROMPT,
    Proposal,
    ProposerError,
    proposal_for,
    wire_names,
)
from packages.tools.registry import ToolRegistry

CHAT_PATH = "/api/chat"
OLLAMA_TIMEOUT_SECONDS = 120.0  # the first call loads the model into memory

log = structlog.get_logger(__name__)


def build_ollama_client(base_url: str) -> httpx.AsyncClient:
    """The one local-model client. Callers pass `Settings.ollama_base_url_checked` (loopback http).

    `trust_env=False`: a system proxy must never see prompts.
    """
    return httpx.AsyncClient(base_url=base_url, timeout=OLLAMA_TIMEOUT_SECONDS, trust_env=False)


class _Function(BaseModel):
    name: str
    arguments: dict[str, Any] | str = Field(default_factory=dict)


class _ToolCall(BaseModel):
    function: _Function


class _Message(BaseModel):
    tool_calls: list[_ToolCall] = []  # pydantic copies defaults per instance


class _ChatResponse(BaseModel):
    message: _Message


_OBJECT = TypeAdapter(dict[str, Any])


def _as_object(arguments: dict[str, Any] | str) -> dict[str, Any] | None:
    """Some local models send arguments as a JSON string; anything but an object is unusable."""
    if isinstance(arguments, dict):
        return arguments
    try:
        decoded = _OBJECT.validate_json(arguments)
    except ValidationError:
        return None
    return decoded


class OllamaProposer:
    def __init__(self, *, client: httpx.AsyncClient, registry: ToolRegistry, model: str) -> None:
        self._client = client
        self._model = model
        self._names = wire_names(registry)
        self._tools: list[dict[str, Any]] = []
        for wire, name in self._names.items():
            spec = registry.get(name)
            if spec is None:  # pragma: no cover - names() only lists registered tools
                continue
            function = {
                "name": wire,
                "description": spec.description,
                "parameters": spec.args_model.model_json_schema(),
            }
            self._tools.append({"type": "function", "function": function})

    async def propose(self, request: str) -> Proposal:
        if len(request) > MAX_REQUEST_LENGTH:
            raise ProposerError("request_too_long")
        payload: dict[str, Any] = {
            "model": self._model,
            "stream": False,
            "think": False,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": request},
            ],
            "tools": self._tools,
        }
        try:
            response = await self._client.post(CHAT_PATH, json=payload)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            log.warning("proposer.upstream_error", error_type=type(exc).__name__)
            raise ProposerError("upstream_error") from None
        try:
            reply = _ChatResponse.model_validate(response.json())
        except (ValueError, ValidationError):  # not JSON, or not the shape Ollama documents
            log.warning("proposer.bad_response")
            raise ProposerError("bad_response") from None
        return self._parse(request, reply)

    def _parse(self, request: str, reply: _ChatResponse) -> Proposal:
        calls = reply.message.tool_calls
        if not calls:
            return Proposal(reason="no_tool_call")
        if len(calls) > 1:
            return Proposal(reason="multiple_tool_calls")
        arguments = _as_object(calls[0].function.arguments)
        if arguments is None:
            return Proposal(reason="invalid_arguments")
        return proposal_for(self._names, request, calls[0].function.name, arguments)
