import json
from collections.abc import AsyncIterator

import httpx
import pytest
import respx

from packages.runtime.nomodel import NoModelProvider
from packages.runtime.ollama import OllamaProvider
from packages.runtime.provider import ProviderError, ProviderEvent
from packages.runtime.router import select_provider

BASE = "http://ollama.test"


def _ndjson(*objects: object) -> bytes:
    return ("\n".join(json.dumps(o) for o in objects) + "\n").encode()


async def _collect(stream: AsyncIterator[ProviderEvent]) -> list[ProviderEvent]:
    return [event async for event in stream]


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(base_url=BASE) as http:
        yield http


@respx.mock
async def test_ollama_streams_text_then_measured_usage(client: httpx.AsyncClient) -> None:
    respx.post(f"{BASE}/api/chat").mock(
        return_value=httpx.Response(
            200,
            content=_ndjson(
                {"message": {"content": "Hel"}, "done": False},
                {"message": {"content": "lo"}, "done": False},
                {"done": True, "prompt_eval_count": 11, "eval_count": 3},
            ),
        )
    )
    events = await _collect(OllamaProvider(client=client, model="m").stream("sys", "user"))
    assert [e.text for e in events if e.kind == "text"] == ["Hel", "lo"]
    usage = events[-1]
    assert usage.kind == "usage"
    assert usage.usage is not None
    assert (usage.usage.input_tokens, usage.usage.output_tokens) == (11, 3)
    assert usage.usage.measured is True
    assert usage.usage.billed_usd == 0.0


@respx.mock
async def test_ollama_http_error_is_a_reason_code_without_upstream_text(
    client: httpx.AsyncClient,
) -> None:
    respx.post(f"{BASE}/api/chat").mock(return_value=httpx.Response(500, text="secret internals"))
    with pytest.raises(ProviderError) as caught:
        await _collect(OllamaProvider(client=client, model="m").stream("s", "u"))
    assert caught.value.reason == "upstream_error"
    assert "secret internals" not in str(caught.value)


@respx.mock
async def test_ollama_garbage_line_is_bad_response(client: httpx.AsyncClient) -> None:
    respx.post(f"{BASE}/api/chat").mock(return_value=httpx.Response(200, content=b"not json\n"))
    with pytest.raises(ProviderError) as caught:
        await _collect(OllamaProvider(client=client, model="m").stream("s", "u"))
    assert caught.value.reason == "bad_response"


@respx.mock
async def test_ollama_timeout_is_a_reason_code(client: httpx.AsyncClient) -> None:
    respx.post(f"{BASE}/api/chat").mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(ProviderError) as caught:
        await _collect(OllamaProvider(client=client, model="m").stream("s", "u"))
    assert caught.value.reason == "timeout"


@respx.mock
async def test_ollama_probe_checks_the_model_is_installed(client: httpx.AsyncClient) -> None:
    respx.get(f"{BASE}/api/tags").mock(
        return_value=httpx.Response(200, json={"models": [{"name": "m:latest"}]})
    )
    assert await OllamaProvider(client=client, model="m:latest").available() is True
    assert await OllamaProvider(client=client, model="other").available() is False


@respx.mock
async def test_ollama_probe_is_false_when_the_server_is_down(client: httpx.AsyncClient) -> None:
    respx.get(f"{BASE}/api/tags").mock(side_effect=httpx.ConnectError("down"))
    assert await OllamaProvider(client=client, model="m").available() is False


async def test_nomodel_provider_is_marked_and_yields_nothing() -> None:
    provider = NoModelProvider()
    assert provider.is_model is False
    assert await _collect(provider.stream("s", "u")) == []


@respx.mock
async def test_router_picks_ollama_when_configured_and_installed(client: httpx.AsyncClient) -> None:
    respx.get(f"{BASE}/api/tags").mock(
        return_value=httpx.Response(200, json={"models": [{"name": "m"}]})
    )
    chosen = await select_provider(client=client, ollama_model="m")
    assert chosen.provider.name == "ollama"
    assert chosen.reason == "ollama_available"


@respx.mock
async def test_router_degrades_to_no_model_when_ollama_is_down(client: httpx.AsyncClient) -> None:
    respx.get(f"{BASE}/api/tags").mock(side_effect=httpx.ConnectError("down"))
    chosen = await select_provider(client=client, ollama_model="m")
    assert chosen.provider.is_model is False
    assert chosen.reason == "ollama_unavailable"


@respx.mock
async def test_router_uses_a_fallback_when_the_primary_is_not_installed(
    client: httpx.AsyncClient,
) -> None:
    respx.get(f"{BASE}/api/tags").mock(
        return_value=httpx.Response(200, json={"models": [{"name": "small"}]})
    )
    chosen = await select_provider(client=client, ollama_model="big", fallback_models=("small",))
    assert chosen.provider.name == "ollama"
    assert chosen.reason == "ollama_fallback"


@respx.mock
async def test_router_prefers_the_primary_over_fallbacks(client: httpx.AsyncClient) -> None:
    respx.get(f"{BASE}/api/tags").mock(
        return_value=httpx.Response(200, json={"models": [{"name": "big"}, {"name": "small"}]})
    )
    chosen = await select_provider(client=client, ollama_model="big", fallback_models=("small",))
    assert chosen.reason == "ollama_available"


@respx.mock
async def test_router_with_no_installed_model_degrades_to_no_model(
    client: httpx.AsyncClient,
) -> None:
    respx.get(f"{BASE}/api/tags").mock(return_value=httpx.Response(200, json={"models": []}))
    chosen = await select_provider(client=client, ollama_model="big", fallback_models=("small",))
    assert chosen.provider.is_model is False
    assert chosen.reason == "ollama_unavailable"


def _tags(*names: str) -> None:
    respx.get(f"{BASE}/api/tags").mock(
        return_value=httpx.Response(200, json={"models": [{"name": n} for n in names]})
    )


@respx.mock
async def test_fallbacks_alone_never_enable_a_model(client: httpx.AsyncClient) -> None:
    _tags()  # nothing installed
    chosen = await select_provider(client=client, ollama_model=None, fallback_models=("small",))
    assert chosen.reason == "no_model_configured"


@respx.mock
async def test_with_no_model_set_the_first_installed_one_is_detected(
    client: httpx.AsyncClient,
) -> None:
    _tags(
        "nomic-embed-text:latest", "big:latest", "small"
    )  # an embedding model is not a chat model
    chosen = await select_provider(client=client, ollama_model=None)
    assert chosen.reason == "ollama_detected"
    assert chosen.provider.is_model is True
    assert getattr(chosen.provider, "model", None) == "big:latest"


@respx.mock
async def test_detection_with_only_embedding_models_means_no_model(
    client: httpx.AsyncClient,
) -> None:
    _tags("nomic-embed-text:latest")
    chosen = await select_provider(client=client, ollama_model=None)
    assert (chosen.provider.is_model, chosen.reason) == (False, "no_model_configured")


@respx.mock
@pytest.mark.parametrize(
    "tags",
    [
        httpx.Response(500),
        httpx.Response(200, json={"models": "nope"}),
        httpx.Response(200, content=b"not json"),
        httpx.ConnectError("down"),
    ],
)
async def test_detection_failure_means_no_model_never_an_error(
    client: httpx.AsyncClient, tags: httpx.Response | Exception
) -> None:
    route = respx.get(f"{BASE}/api/tags")
    if isinstance(tags, Exception):
        route.mock(side_effect=tags)
    else:
        route.mock(return_value=tags)
    chosen = await select_provider(client=client, ollama_model=None)
    assert (chosen.provider.is_model, chosen.reason) == (False, "no_model_configured")


@respx.mock
async def test_a_configured_model_wins_over_detection(client: httpx.AsyncClient) -> None:
    _tags("other", "m")
    chosen = await select_provider(client=client, ollama_model="m")
    assert chosen.reason == "ollama_available"
    assert getattr(chosen.provider, "model", None) == "m"


@respx.mock
async def test_router_with_nothing_configured_never_reaches_for_a_paid_provider(
    client: httpx.AsyncClient,
) -> None:
    _tags()
    chosen = await select_provider(client=client, ollama_model=None)
    assert chosen.provider.name == "none"
    assert chosen.reason == "no_model_configured"
