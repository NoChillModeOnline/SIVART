"""Finding the AI model servers on this machine, and remembering which one the owner picked.

A fixed list of well-known loopback addresses, never a scan. Only Ollama is used without being
asked; the others are listed and used only after the owner picks one (a program on a well-known
port such as 8080 could be anything). The pick is a small file in the per-user folder holding a
runtime and a model name, checked on every use: a runtime outside the fixed list, or a model that
is no longer installed, is ignored.
"""

import asyncio
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Literal
from uuid import uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field

from packages.runtime.ollama import OllamaProvider, installed_models
from packages.runtime.openai_local import MODELS_PATH, OpenAICompatProvider
from packages.runtime.provider import ModelProvider, Stage

Runtime = Literal["ollama", "lmstudio", "llamacpp", "jan"]
# Loopback ports of each program's default server. Detection order is the order shown to the owner.
OPENAI_PORTS: dict[str, int] = {"lmstudio": 1234, "llamacpp": 8080, "jan": 1337}
DETECT_TIMEOUT_SECONDS = 1.5
MAX_MODELS_PER_RUNTIME = 50
MAX_CHOICE_BYTES = 1024
CHOICE_FILE = "model-choice.json"


class LocalModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    runtime: Runtime
    model: str = Field(min_length=1, max_length=200)


class _Entry(BaseModel):
    id: str


class _Models(BaseModel):
    data: list[_Entry] = []


class ChoiceUnavailable(OSError):
    """There is no safe folder to keep the owner's pick in, or it could not be written."""


async def _openai_models(client: httpx.AsyncClient) -> list[str]:
    try:
        response = await client.get(MODELS_PATH, timeout=DETECT_TIMEOUT_SECONDS)
        response.raise_for_status()
        models = _Models.model_validate(response.json())
    except (httpx.HTTPError, ValueError):  # ValidationError is a ValueError
        return []
    names = (m.id for m in models.data if "embed" not in m.id.lower())
    return list(names)[:MAX_MODELS_PER_RUNTIME]


class ModelCatalog:
    """What is installed, the owner's pick, and a provider for any installed model."""

    def __init__(self, clients: Mapping[str, httpx.AsyncClient], choice_file: Path | None) -> None:
        self._clients = dict(clients)
        self._choice_file = choice_file

    def client(self, runtime: str) -> httpx.AsyncClient:
        return self._clients[runtime]

    async def detect(self) -> list[LocalModel]:
        async def one(runtime: Runtime) -> list[LocalModel]:
            client = self._clients.get(runtime)
            if client is None:
                return []
            names = (
                await installed_models(client)
                if runtime == "ollama"
                else await _openai_models(client)
            )
            return [LocalModel(runtime=runtime, model=n) for n in names if 0 < len(n) <= 200]

        order: tuple[Runtime, ...] = ("ollama", "lmstudio", "llamacpp", "jan")
        found = await asyncio.gather(*(one(r) for r in order))
        return [m for group in found for m in group]

    def provider(self, chosen: LocalModel) -> ModelProvider:
        client = self._clients[chosen.runtime]
        if chosen.runtime == "ollama":
            return OllamaProvider(client=client, model=chosen.model)
        return OpenAICompatProvider(client=client, model=chosen.model)

    def _path(self, stage: Stage | None) -> Path | None:
        """The app-wide pick, or one stage's own pick in a sibling file."""
        if self._choice_file is None or stage is None:
            return self._choice_file
        name = f"{self._choice_file.stem}-{stage.lower()}{self._choice_file.suffix}"
        return self._choice_file.with_name(name)

    def read_choice(self, stage: Stage | None = None) -> LocalModel | None:
        path = self._path(stage)
        if path is None:
            return None
        try:
            with path.open("rb") as handle:
                raw = handle.read(MAX_CHOICE_BYTES + 1)
            if len(raw) > MAX_CHOICE_BYTES:
                return None
            return LocalModel.model_validate_json(raw)
        except (OSError, ValueError):  # ValidationError is a ValueError
            return None

    def write_choice(self, chosen: LocalModel, stage: Stage | None = None) -> None:
        path = self._path(stage)
        if path is None:
            raise ChoiceUnavailable("no folder for the choice")
        scratch = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            scratch.write_text(chosen.model_dump_json(), encoding="utf-8")
            os.replace(scratch, path)  # atomic: a reader sees the old or the new file
        except OSError:
            scratch.unlink(missing_ok=True)
            raise ChoiceUnavailable("the choice could not be saved") from None

    def clear_choice(self, stage: Stage | None = None) -> None:
        path = self._path(stage)
        if path is not None:
            path.unlink(missing_ok=True)

    async def aclose(self) -> None:
        for client in self._clients.values():
            await client.aclose()
