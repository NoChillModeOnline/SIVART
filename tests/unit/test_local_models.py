"""Finding local model servers, remembering the owner's pick, and choosing among them."""

import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import respx

from packages.runtime.local_models import LocalModel, ModelCatalog
from packages.runtime.ollama import OllamaProvider
from packages.runtime.openai_local import OpenAICompatProvider
from packages.runtime.router import select_provider

URLS = {
    "ollama": "http://127.0.0.1:11434",
    "lmstudio": "http://127.0.0.1:1234",
    "llamacpp": "http://127.0.0.1:8080",
    "jan": "http://127.0.0.1:1337",
}


@pytest.fixture
async def catalog(tmp_path: Path) -> AsyncIterator[ModelCatalog]:
    clients = {name: httpx.AsyncClient(base_url=url) for name, url in URLS.items()}
    cat = ModelCatalog(clients, tmp_path / "model-choice.json")
    yield cat
    await cat.aclose()


def _ollama(*names: str) -> None:
    respx.get(f"{URLS['ollama']}/api/tags").mock(
        return_value=httpx.Response(200, json={"models": [{"name": n} for n in names]})
    )


def _openai(runtime: str, *ids: str) -> None:
    respx.get(f"{URLS[runtime]}/v1/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": i} for i in ids]})
    )


def _all_down() -> None:
    respx.get(f"{URLS['ollama']}/api/tags").mock(side_effect=httpx.ConnectError("down"))
    for runtime in ("lmstudio", "llamacpp", "jan"):
        respx.get(f"{URLS[runtime]}/v1/models").mock(side_effect=httpx.ConnectError("down"))


@respx.mock
async def test_detection_lists_every_running_server_in_a_fixed_order(catalog: ModelCatalog) -> None:
    _all_down()
    _openai("jan", "j1")
    _openai("lmstudio", "l1", "text-embedding-nomic-embed")  # embedding models cannot chat
    _ollama("o1", "o2:latest")
    assert await catalog.detect() == [
        LocalModel(runtime="ollama", model="o1"),
        LocalModel(runtime="ollama", model="o2:latest"),
        LocalModel(runtime="lmstudio", model="l1"),
        LocalModel(runtime="jan", model="j1"),
    ]


@respx.mock
@pytest.mark.parametrize(
    "bad",
    [
        httpx.Response(500),
        httpx.Response(200, json={"data": "x"}),
        httpx.Response(200, text="<html>"),
    ],
)
async def test_a_server_that_answers_badly_is_simply_absent(
    catalog: ModelCatalog, bad: httpx.Response
) -> None:
    _all_down()
    respx.get(f"{URLS['llamacpp']}/v1/models").mock(return_value=bad)
    assert await catalog.detect() == []


def test_the_choice_round_trips_and_clears(tmp_path: Path) -> None:
    cat = ModelCatalog({}, tmp_path / "choice.json")
    assert cat.read_choice() is None
    cat.write_choice(LocalModel(runtime="lmstudio", model="m"))
    assert cat.read_choice() == LocalModel(runtime="lmstudio", model="m")
    cat.clear_choice()
    assert cat.read_choice() is None
    cat.clear_choice()  # clearing nothing is fine


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[]",
        json.dumps({"runtime": "evil", "model": "m"}),  # not a known runtime
        json.dumps({"runtime": "jan", "model": "m", "extra": 1}),
        json.dumps({"runtime": "jan", "model": ""}),
        json.dumps({"runtime": "jan", "model": "x" * 500}),
    ],
)
def test_an_unreadable_or_edited_choice_file_means_no_choice(tmp_path: Path, content: str) -> None:
    path = tmp_path / "choice.json"
    path.write_text(content, encoding="utf-8")
    assert ModelCatalog({}, path).read_choice() is None


def test_without_a_folder_nothing_is_saved_and_nothing_is_read() -> None:
    cat = ModelCatalog({}, None)
    assert cat.read_choice() is None
    with pytest.raises(OSError, match="no folder"):
        cat.write_choice(LocalModel(runtime="jan", model="m"))


@respx.mock
async def test_the_owners_pick_is_used_when_that_model_is_still_there(
    catalog: ModelCatalog,
) -> None:
    _all_down()
    _ollama("o1")
    _openai("lmstudio", "l1")
    catalog.write_choice(LocalModel(runtime="lmstudio", model="l1"))
    chosen = await select_provider(
        client=catalog.client("ollama"), ollama_model=None, catalog=catalog
    )
    assert chosen.reason == "local_chosen"
    assert isinstance(chosen.provider, OpenAICompatProvider)


@respx.mock
async def test_a_pick_that_is_no_longer_installed_is_ignored(catalog: ModelCatalog) -> None:
    _all_down()
    _ollama("o1")
    _openai("lmstudio", "other")
    catalog.write_choice(LocalModel(runtime="lmstudio", model="gone"))
    chosen = await select_provider(
        client=catalog.client("ollama"), ollama_model=None, catalog=catalog
    )
    assert chosen.reason == "ollama_detected"
    assert isinstance(chosen.provider, OllamaProvider)


@respx.mock
async def test_the_owners_pick_beats_the_env_model(catalog: ModelCatalog) -> None:
    _all_down()
    _ollama("pinned")
    _openai("lmstudio", "l1")
    catalog.write_choice(LocalModel(runtime="lmstudio", model="l1"))
    chosen = await select_provider(
        client=catalog.client("ollama"), ollama_model="pinned", catalog=catalog
    )
    assert chosen.reason == "local_chosen"
    catalog.clear_choice()
    again = await select_provider(
        client=catalog.client("ollama"), ollama_model="pinned", catalog=catalog
    )
    assert again.reason == "ollama_available"  # automatic goes back to .env


@respx.mock
async def test_other_servers_are_never_used_until_the_owner_picks_one(
    catalog: ModelCatalog,
) -> None:
    _all_down()
    _openai("llamacpp", "whatever-is-on-port-8080")  # could be any program
    respx.get(f"{URLS['llamacpp']}/v1/chat/completions").mock(return_value=httpx.Response(200))
    chosen = await select_provider(
        client=catalog.client("ollama"), ollama_model=None, catalog=catalog
    )
    assert (chosen.provider.is_model, chosen.reason) == (False, "no_model_configured")
