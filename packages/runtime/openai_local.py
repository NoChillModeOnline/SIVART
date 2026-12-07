"""Local inference over the OpenAI chat format (LM Studio, llama.cpp server, Jan) on this machine.

Nothing leaves the machine, so billed cost is exactly zero. Errors are reason codes only: never the
server's text, the prompt or the reply.
"""

from collections.abc import AsyncGenerator
from typing import Any

import httpx
import structlog
from pydantic import BaseModel, ValidationError

from packages.runtime.provider import ProviderError, ProviderEvent, Usage

CHAT_PATH = "/v1/chat/completions"
MODELS_PATH = "/v1/models"
DONE = "[DONE]"

log = structlog.get_logger(__name__)


class _Delta(BaseModel):
    content: str | None = None


class _Choice(BaseModel):
    delta: _Delta = _Delta()


class _Usage(BaseModel):
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class _Chunk(BaseModel):
    choices: list[_Choice] = []
    usage: _Usage | None = None


class OpenAICompatProvider:
    name = "openai-compatible"
    is_model = True

    def __init__(self, *, client: httpx.AsyncClient, model: str) -> None:
        self._client = client
        self.model = model

    async def stream(self, system: str, user: str) -> AsyncGenerator[ProviderEvent]:
        payload: dict[str, Any] = {
            "model": self.model,
            "stream": True,
            "stream_options": {"include_usage": True},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        usage: _Usage | None = None
        finished = False
        try:
            async with self._client.stream("POST", CHAT_PATH, json=payload) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line.removeprefix("data:").strip()
                    if data == DONE:
                        finished = True
                        break
                    chunk = _Chunk.model_validate_json(data)
                    usage = chunk.usage or usage
                    for choice in chunk.choices:
                        if choice.delta.content:
                            yield ProviderEvent(kind="text", text=choice.delta.content)
        except httpx.TimeoutException:
            log.warning("provider.timeout", provider=self.name)
            raise ProviderError("timeout") from None
        except httpx.HTTPError as exc:
            log.warning("provider.upstream_error", error_type=type(exc).__name__)
            raise ProviderError("upstream_error") from None
        except ValidationError:
            log.warning("provider.bad_response", provider=self.name)
            raise ProviderError("bad_response") from None
        if not finished:
            raise ProviderError("incomplete_stream")
        yield ProviderEvent(
            kind="usage",
            usage=Usage(
                input_tokens=usage.prompt_tokens if usage else None,
                output_tokens=usage.completion_tokens if usage else None,
                measured=usage is not None,
                billed_usd=0.0,
            ),
        )
