"""The provider for local servers that speak the OpenAI chat format (LM Studio, llama.cpp, Jan)."""

import json
from collections.abc import AsyncIterator

import httpx
import pytest
import respx

from packages.runtime.openai_local import OpenAICompatProvider
from packages.runtime.provider import ProviderError, ProviderEvent

BASE = "http://127.0.0.1:1234"


def _sse(*objects: object, done: bool = True) -> bytes:
    lines = [f"data: {json.dumps(o)}\n\n" for o in objects]
    if done:
        lines.append("data: [DONE]\n\n")
    return "".join(lines).encode()


def _delta(text: str) -> dict[str, object]:
    return {"choices": [{"delta": {"content": text}}]}


async def _collect(provider: OpenAICompatProvider) -> list[ProviderEvent]:
    return [event async for event in provider.stream("system", "user")]


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(base_url=BASE) as http:
        yield http


@respx.mock
async def test_it_streams_text_then_measured_usage_at_zero_cost(client: httpx.AsyncClient) -> None:
    route = respx.post(f"{BASE}/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            content=_sse(
                _delta("Hello"),
                _delta(", world"),
                {"choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": 3}},
            ),
        )
    )
    events = await _collect(OpenAICompatProvider(client=client, model="m"))
    assert [e.text for e in events if e.kind == "text"] == ["Hello", ", world"]
    usage = events[-1].usage
    assert events[-1].kind == "usage"
    assert usage is not None
    assert (usage.input_tokens, usage.output_tokens, usage.measured, usage.billed_usd) == (
        7,
        3,
        True,
        0.0,
    )
    sent: httpx.Request = route.calls.last.request
    body = json.loads(sent.content)
    assert body["model"] == "m"
    assert body["stream"] is True
    assert body["messages"][0] == {"role": "system", "content": "system"}


@respx.mock
async def test_a_server_that_reports_no_usage_gives_an_unmeasured_zero_cost_event(
    client: httpx.AsyncClient,
) -> None:
    respx.post(f"{BASE}/v1/chat/completions").mock(
        return_value=httpx.Response(200, content=_sse(_delta("hi")))
    )
    events = await _collect(OpenAICompatProvider(client=client, model="m"))
    usage = events[-1].usage
    assert usage is not None
    assert (usage.measured, usage.billed_usd, usage.input_tokens) == (False, 0.0, None)


@respx.mock
@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (httpx.Response(500, text="secret upstream text"), "upstream_error"),
        (httpx.Response(200, content=b"data: not json\n\n"), "bad_response"),
        (httpx.Response(200, content=_sse(_delta("cut off"), done=False)), "incomplete_stream"),
        (httpx.Response(200, content=_sse({"choices": "nope"})), "bad_response"),
        (httpx.ReadTimeout("slow"), "timeout"),
        (httpx.ConnectError("down"), "upstream_error"),
    ],
)
async def test_every_failure_is_a_reason_code_and_never_upstream_text(
    client: httpx.AsyncClient, response: httpx.Response | Exception, reason: str
) -> None:
    route = respx.post(f"{BASE}/v1/chat/completions")
    if isinstance(response, Exception):
        route.mock(side_effect=response)
    else:
        route.mock(return_value=response)
    with pytest.raises(ProviderError) as caught:
        await _collect(OpenAICompatProvider(client=client, model="m"))
    assert caught.value.reason == reason
    assert "secret" not in str(caught.value)
