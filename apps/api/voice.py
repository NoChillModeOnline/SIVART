"""Owner-only speech-to-text endpoint.

Takes one short audio clip (the desktop's push-to-talk recording) and returns the words as text.
The text is untrusted input exactly like typed text: this route cannot start, approve or run
anything. Audio is read into memory with a hard size cap, handed to the transcriber and dropped.
Errors are bare reason codes.
"""

from collections.abc import Sequence

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from apps.api.auth import owner_guard
from apps.api.ratelimit import SlidingWindowLimiter
from apps.api.session import SessionSigner
from packages.voice.speak import Speaker, SpeechError
from packages.voice.transcribe import Transcriber, VoiceError

MAX_AUDIO_BYTES = 2_000_000  # about a minute of Opus; longer clips are refused
MAX_SPEECH_CHARS = 4_000  # matches what the desktop sends (it cuts long reports at a sentence)

_STATUS = {
    "audio_invalid": 422,
    "audio_too_long": 413,
    "model_missing": 503,
    "transcribe_failed": 500,
}


class Transcript(BaseModel):
    text: str


def build_voice_router(
    *,
    transcriber: Transcriber,
    owner_token: SecretStr | None,
    sessions: SessionSigner | None = None,
    allowed_hosts: Sequence[str] = (),
    failures: SlidingWindowLimiter | None = None,
    requests: SlidingWindowLimiter | None = None,
) -> APIRouter:
    guard = owner_guard(
        owner_token,
        failures=failures,
        requests=requests,
        sessions=sessions,
        allowed_hosts=allowed_hosts,
    )
    router = APIRouter(tags=["voice"], dependencies=[Depends(guard)])

    @router.post("/voice/transcribe")
    async def transcribe(request: Request) -> Transcript:
        content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if not content_type.startswith("audio/"):
            raise HTTPException(415, "unsupported_media")
        declared = request.headers.get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > MAX_AUDIO_BYTES:
            raise HTTPException(413, "audio_too_long")
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > MAX_AUDIO_BYTES:
                raise HTTPException(413, "audio_too_long")
        if not body:
            raise HTTPException(422, "audio_invalid")
        try:
            return Transcript(text=await transcriber.transcribe(bytes(body)))
        except VoiceError as exc:
            raise HTTPException(_STATUS.get(exc.code, 500), exc.code) from None

    return router


class SpeechRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=MAX_SPEECH_CHARS)

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text is blank")
        return value


def build_speech_router(
    *,
    speaker: Speaker,
    owner_token: SecretStr | None,
    sessions: SessionSigner | None = None,
    allowed_hosts: Sequence[str] = (),
    failures: SlidingWindowLimiter | None = None,
    requests: SlidingWindowLimiter | None = None,
) -> APIRouter:
    """Text in, MP3 out, from the local speech server. It speaks; it never acts on the text."""
    guard = owner_guard(
        owner_token,
        failures=failures,
        requests=requests,
        sessions=sessions,
        allowed_hosts=allowed_hosts,
    )
    router = APIRouter(tags=["voice"], dependencies=[Depends(guard)])

    @router.post("/voice/speak")
    async def speak(body: SpeechRequest) -> Response:
        try:
            audio = await speaker.synthesize(body.text)
        except SpeechError as exc:
            raise HTTPException(502, exc.code) from None
        return Response(content=audio, media_type="audio/mpeg")

    return router
