from collections.abc import AsyncGenerator
from typing import Any

import httpx
import structlog
from pydantic import BaseModel, ValidationError

from packages.runtime.provider import ProviderError, ProviderEvent, Usage

CHAT_PATH = "/api/chat"
TAGS_PATH = "/api/tags"

log = structlog.get_logger(__name__)


class _Message(BaseModel):
    content: str = ""


class _Chunk(BaseModel):
    message: _Message | None = None
    done: bool = False
    prompt_eval_count: int | None = None
    eval_count: int | None = None


class _Installed(BaseModel):
    name: str


class _Tags(BaseModel):
    models: list[_Installed] = []  # pydantic copies defaults per instance


MAX_DETECTED_MODELS = 50
DETECT_TIMEOUT_SECONDS = 1.5  # a lookup must never stall the screen that asks


async def installed_models(client: httpx.AsyncClient) -> list[str]:
    """Chat models installed on the local server, in the order it lists them. Empty on any failure.

    The names are untrusted text: they are only ever sent back to the same local server as a model
    name. Embedding models cannot chat, so they are skipped.
    """
    try:
        response = await client.get(TAGS_PATH, timeout=DETECT_TIMEOUT_SECONDS)
        response.raise_for_status()
        tags = _Tags.model_validate(response.json())
    except (httpx.HTTPError, ValueError):  # ValidationError is a ValueError
        return []
    names = (m.name for m in tags.models if "embed" not in m.name.lower())
    return list(names)[:MAX_DETECTED_MODELS]


class OllamaProvider:
    """Local inference on this machine. Nothing leaves it, so billed cost is exactly zero."""

    name = "ollama"
    is_model = True

    def __init__(self, *, client: httpx.AsyncClient, model: str) -> None:
        self._client = client
        self.model = model

    async def available(self) -> bool:
        try:
            response = await self._client.get(TAGS_PATH)
            response.raise_for_status()
            tags = _Tags.model_validate(response.json())
        except (httpx.HTTPError, ValueError):  # ValidationError is a ValueError
            return False
        names = {m.name for m in tags.models}
        return self.model in names or f"{self.model}:latest" in names

    async def stream(self, system: str, user: str) -> AsyncGenerator[ProviderEvent]:
        payload: dict[str, Any] = {
            "model": self.model,
            "stream": True,
            "think": False,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        finished = False
        try:
            async with self._client.stream("POST", CHAT_PATH, json=payload) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    chunk = _Chunk.model_validate_json(line)
                    if chunk.message is not None and chunk.message.content:
                        yield ProviderEvent(kind="text", text=chunk.message.content)
                    if chunk.done:
                        finished = True
                        yield ProviderEvent(
                            kind="usage",
                            usage=Usage(
                                input_tokens=chunk.prompt_eval_count,
                                output_tokens=chunk.eval_count,
                                measured=True,
                                billed_usd=0.0,
                            ),
                        )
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
