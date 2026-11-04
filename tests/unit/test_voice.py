from collections.abc import AsyncIterator, Iterable
from types import SimpleNamespace
from typing import Any

import httpx
import numpy as np
import pytest
from fastapi import FastAPI
from numpy.typing import NDArray
from pydantic import SecretStr

from apps.api.ratelimit import SlidingWindowLimiter
from apps.api.voice import MAX_AUDIO_BYTES, build_voice_router
from packages.voice.transcribe import (
    MAX_SECONDS,
    MAX_TEXT_CHARS,
    SAMPLE_RATE,
    VoiceError,
    WhisperTranscriber,
)

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def seconds(n: float) -> NDArray[np.float32]:
    return np.zeros(int(SAMPLE_RATE * n), dtype=np.float32)


class FakeModel:
    def __init__(self, texts: list[str] | Exception) -> None:
        self.texts = texts
        self.calls = 0

    def transcribe(self, audio: Any, **options: Any) -> tuple[Iterable[Any], None]:
        self.calls += 1
        if isinstance(self.texts, Exception):
            raise self.texts
        return (SimpleNamespace(text=t) for t in self.texts), None


def make(
    model: FakeModel | Exception,
    duration: float = 2.0,
    decode_error: Exception | None = None,
) -> tuple[WhisperTranscriber, list[str]]:
    loads: list[str] = []

    def load(name: str) -> FakeModel:
        loads.append(name)
        if isinstance(model, Exception):
            raise model
        return model

    def decode(audio: bytes) -> NDArray[np.float32]:
        if decode_error is not None:
            raise decode_error
        return seconds(duration)

    return WhisperTranscriber(model="base.en", load=load, decode=decode), loads


# --- transcriber --------------------------------------------------------------------------------


async def test_joins_the_segments_into_one_trimmed_line() -> None:
    transcriber, _ = make(FakeModel([" start a run ", "on the repo\n"]))
    assert await transcriber.transcribe(b"audio") == "start a run on the repo"


async def test_the_model_loads_once_and_only_when_first_needed() -> None:
    model = FakeModel(["hi"])
    transcriber, loads = make(model)
    assert loads == []
    await transcriber.transcribe(b"a")
    await transcriber.transcribe(b"b")
    assert loads == ["base.en"]
    assert model.calls == 2


async def test_a_missing_model_is_a_clean_error_and_never_a_download() -> None:
    transcriber, loads = make(OSError("C:\\secret\\path not found"))
    with pytest.raises(VoiceError) as caught:
        await transcriber.transcribe(b"a")
    assert caught.value.code == "model_missing"
    assert "secret" not in str(caught.value)
    assert loads == ["base.en"]


@pytest.mark.parametrize(
    ("audio", "decode_error", "code"),
    [(b"", None, "audio_invalid"), (b"junk", ValueError("secret detail"), "audio_invalid")],
)
async def test_bad_audio_is_rejected_without_echoing_details(
    audio: bytes, decode_error: Exception | None, code: str
) -> None:
    transcriber, _ = make(FakeModel(["x"]), decode_error=decode_error)
    with pytest.raises(VoiceError) as caught:
        await transcriber.transcribe(audio)
    assert caught.value.code == code
    assert "secret" not in str(caught.value)


async def test_audio_longer_than_the_cap_is_refused_before_the_model_runs() -> None:
    model = FakeModel(["x"])
    transcriber, _ = make(model, duration=MAX_SECONDS + 1)
    with pytest.raises(VoiceError) as caught:
        await transcriber.transcribe(b"a")
    assert caught.value.code == "audio_too_long"
    assert model.calls == 0


async def test_a_failing_model_reports_a_code_not_its_message() -> None:
    transcriber, _ = make(FakeModel(RuntimeError("leaked words from the audio")))
    with pytest.raises(VoiceError) as caught:
        await transcriber.transcribe(b"a")
    assert caught.value.code == "transcribe_failed"
    assert "leaked" not in str(caught.value)


async def test_the_text_is_capped() -> None:
    transcriber, _ = make(FakeModel(["word " * 2000]))
    assert len(await transcriber.transcribe(b"a")) <= MAX_TEXT_CHARS


# --- API ----------------------------------------------------------------------------------------


class StubTranscriber:
    def __init__(self, result: str | VoiceError = "hello world") -> None:
        self.result = result
        self.received: list[int] = []

    async def transcribe(self, audio: bytes) -> str:
        self.received.append(len(audio))
        if isinstance(self.result, VoiceError):
            raise self.result
        return self.result


def client_for(
    transcriber: StubTranscriber, requests: SlidingWindowLimiter | None = None
) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(
        build_voice_router(transcriber=transcriber, owner_token=SecretStr(TOKEN), requests=requests)
    )
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def post(
    client: httpx.AsyncClient, body: bytes, content_type: str = "audio/webm", **kw: Any
) -> Any:
    headers = {**AUTH, "Content-Type": content_type}
    return client.post("/voice/transcribe", content=body, headers=headers, **kw)


async def test_it_needs_the_owner_token() -> None:
    async with client_for(StubTranscriber()) as client:
        denied = await client.post(
            "/voice/transcribe", content=b"x", headers={"Content-Type": "audio/webm"}
        )
    assert denied.status_code == 401


async def test_it_returns_the_transcript() -> None:
    stub = StubTranscriber("start a status run")
    async with client_for(stub) as client:
        response = await post(client, b"\x1aE\xdf\xa3audio")
    assert response.status_code == 200
    assert response.json() == {"text": "start a status run"}
    assert stub.received == [len(b"\x1aE\xdf\xa3audio")]


@pytest.mark.parametrize(
    "content_type", ["application/json", "text/plain", "application/octet-stream"]
)
async def test_only_audio_is_accepted(content_type: str) -> None:
    stub = StubTranscriber()
    async with client_for(stub) as client:
        response = await post(client, b"x", content_type)
    assert response.status_code == 415
    assert stub.received == []


async def test_an_oversized_upload_is_refused_without_reaching_the_model() -> None:
    stub = StubTranscriber()
    async with client_for(stub) as client:
        response = await post(client, b"x" * (MAX_AUDIO_BYTES + 1))
    assert response.status_code == 413
    assert stub.received == []


async def test_an_empty_upload_is_invalid() -> None:
    stub = StubTranscriber()
    async with client_for(stub) as client:
        response = await post(client, b"")
    assert response.status_code == 422
    assert stub.received == []


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("audio_invalid", 422),
        ("audio_too_long", 413),
        ("model_missing", 503),
        ("transcribe_failed", 500),
    ],
)
async def test_errors_map_to_a_status_and_a_bare_reason_code(code: str, status: int) -> None:
    async with client_for(StubTranscriber(VoiceError(code))) as client:
        response = await post(client, b"audio")
    assert response.status_code == status
    assert response.json() == {"detail": code}


async def test_the_request_budget_returns_429() -> None:
    limiter = SlidingWindowLimiter(limit=1, window_seconds=60.0)
    async with client_for(StubTranscriber(), requests=limiter) as client:
        assert (await post(client, b"audio")).status_code == 200
        limited = await post(client, b"audio")
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) >= 1


async def test_a_chunked_upload_over_the_cap_is_refused_without_a_content_length() -> None:
    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(3):  # no Content-Length is sent, so only the running total can catch it
            yield b"x" * (MAX_AUDIO_BYTES // 2)

    stub = StubTranscriber()
    async with client_for(stub) as client:
        response = await client.post(
            "/voice/transcribe", content=chunks(), headers={**AUTH, "Content-Type": "audio/webm"}
        )
    assert response.status_code == 413
    assert stub.received == []
