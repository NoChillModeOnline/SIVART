import json
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from apps.api.ratelimit import SlidingWindowLimiter
from apps.api.voice import MAX_SPEECH_CHARS, build_speech_router
from packages.core.settings import Settings
from packages.voice.speak import MAX_AUDIO_BYTES, ChatterboxSpeaker, SpeechError

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def speaker(handler: Any) -> ChatterboxSpeaker:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return ChatterboxSpeaker(base_url="http://127.0.0.1:4123", voice="alloy", client=client)


# --- settings -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("", None),
        ("http://127.0.0.1:8880", "http://127.0.0.1:8880"),
        (" http://localhost:8880/ ", "http://localhost:8880"),
        ("http://[::1]:8880", "http://[::1]:8880"),
        ("https://127.0.0.1:8880", None),
        ("http://example.com:8880", None),
        ("http://127.0.0.1.evil.com", None),
        ("http://user@127.0.0.1:8880", None),
        ("http://127.0.0.1@evil.com", None),
        ("ftp://127.0.0.1", None),
        ("not a url", None),
    ],
)
def test_the_speech_server_must_be_a_loopback_http_address(
    monkeypatch: pytest.MonkeyPatch, value: str, expected: str | None
) -> None:
    monkeypatch.setenv("VOICE_TTS_URL", value)
    assert Settings(_env_file=None).voice_tts_base_url == expected  # type: ignore[call-arg]


# --- speaker ------------------------------------------------------------------------------------


async def test_it_asks_chatterbox_for_wav_and_returns_the_audio() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, content=b"RIFFaudio", headers={"content-type": "audio/wav"})

    audio = await speaker(handler).synthesize("Hello there")
    assert audio == b"RIFFaudio"
    assert seen["url"] == "http://127.0.0.1:4123/v1/audio/speech"
    assert seen["body"] == {"voice": "alloy", "input": "Hello there", "response_format": "wav"}


def test_the_default_voice_is_one_chatterbox_accepts() -> None:
    assert Settings(_env_file=None).voice_tts_voice == "alloy"  # type: ignore[call-arg]


def test_the_spoken_text_limit_fits_chatterbox() -> None:
    assert MAX_SPEECH_CHARS <= 3000  # the server refuses longer input


@pytest.mark.parametrize("status", [400, 404, 500, 503])
async def test_an_upstream_error_is_a_bare_code(status: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, text="secret upstream words")

    with pytest.raises(SpeechError) as caught:
        await speaker(handler).synthesize("hi")
    assert caught.value.code == "tts_failed"
    assert "secret" not in str(caught.value)


async def test_an_unreachable_server_is_its_own_code() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused to secret-host")

    with pytest.raises(SpeechError) as caught:
        await speaker(handler).synthesize("hi")
    assert caught.value.code == "tts_unreachable"
    assert "secret" not in str(caught.value)


async def test_an_oversized_or_empty_answer_is_refused() -> None:
    def big(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * (MAX_AUDIO_BYTES + 1))

    def empty(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"")

    for handler in (big, empty):
        with pytest.raises(SpeechError) as caught:
            await speaker(handler).synthesize("hi")
        assert caught.value.code == "tts_failed"


# --- route --------------------------------------------------------------------------------------


class StubSpeaker:
    def __init__(self, result: bytes | SpeechError = b"RIFFwav") -> None:
        self.result = result
        self.texts: list[str] = []

    async def synthesize(self, text: str) -> bytes:
        self.texts.append(text)
        if isinstance(self.result, SpeechError):
            raise self.result
        return self.result


def client_for(
    stub: StubSpeaker, requests: SlidingWindowLimiter | None = None
) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(
        build_speech_router(speaker=stub, owner_token=SecretStr(TOKEN), requests=requests)
    )
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def test_the_route_needs_the_owner_token() -> None:
    async with client_for(StubSpeaker()) as client:
        denied = await client.post("/voice/speak", json={"text": "hi"})
    assert denied.status_code == 401


async def test_the_route_returns_wav_audio() -> None:
    stub = StubSpeaker(b"RIFFwav")
    async with client_for(stub) as client:
        response = await client.post("/voice/speak", json={"text": "Hello"}, headers=AUTH)
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/wav"
    assert response.content == b"RIFFwav"
    assert stub.texts == ["Hello"]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"text": ""},
        {"text": "   "},
        {"text": "x" * (MAX_SPEECH_CHARS + 1)},
        {"text": "a", "voice": "x"},
    ],
)
async def test_bad_requests_never_reach_the_speech_server(body: dict[str, Any]) -> None:
    stub = StubSpeaker()
    async with client_for(stub) as client:
        response = await client.post("/voice/speak", json=body, headers=AUTH)
    assert response.status_code == 422
    assert stub.texts == []


@pytest.mark.parametrize(("code", "status"), [("tts_unreachable", 502), ("tts_failed", 502)])
async def test_failures_are_a_status_and_a_bare_reason(code: str, status: int) -> None:
    async with client_for(StubSpeaker(SpeechError(code))) as client:
        response = await client.post("/voice/speak", json={"text": "hi"}, headers=AUTH)
    assert response.status_code == status
    assert response.json() == {"detail": code}


async def test_the_request_budget_returns_429() -> None:
    limiter = SlidingWindowLimiter(limit=1, window_seconds=60.0)
    async with client_for(StubSpeaker(), requests=limiter) as client:
        assert (
            await client.post("/voice/speak", json={"text": "a"}, headers=AUTH)
        ).status_code == 200
        limited = await client.post("/voice/speak", json={"text": "a"}, headers=AUTH)
    assert limited.status_code == 429
