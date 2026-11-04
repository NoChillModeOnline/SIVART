"""Natural-sounding speech from a local Chatterbox text-to-speech server (OpenAI-compatible API).

The server (travisvn/chatterbox-tts-api) always answers with WAV and refuses input over 3000
characters.

The server address is validated as loopback http in settings, so text is only ever sent to this
machine. The text is untrusted display text; it is handed over as the ``input`` string and nothing
else. Failures are bare reason codes: the upstream's answer, the text and the address never appear
in errors or logs.
"""

from typing import Protocol

import httpx

MAX_AUDIO_BYTES = 20_000_000  # WAV is about 48 KB/s; 3000 characters is a few minutes
TIMEOUT_SECONDS = 60.0


class SpeechError(Exception):
    """A speech failure. ``code`` is the whole message."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Speaker(Protocol):
    async def synthesize(self, text: str) -> bytes: ...


class ChatterboxSpeaker:
    def __init__(self, *, base_url: str, voice: str, client: httpx.AsyncClient) -> None:
        self._url = f"{base_url.rstrip('/')}/v1/audio/speech"
        self._voice = voice
        self._client = client

    async def synthesize(self, text: str) -> bytes:
        payload = {"voice": self._voice, "input": text, "response_format": "wav"}
        try:
            async with self._client.stream(
                "POST", self._url, json=payload, timeout=TIMEOUT_SECONDS
            ) as response:
                if response.status_code != 200:
                    raise SpeechError("tts_failed")
                audio = bytearray()
                async for chunk in response.aiter_bytes():
                    audio.extend(chunk)
                    if len(audio) > MAX_AUDIO_BYTES:
                        raise SpeechError("tts_failed")
        except SpeechError:
            raise
        except httpx.TransportError:
            raise SpeechError("tts_unreachable") from None
        except httpx.HTTPError:
            raise SpeechError("tts_failed") from None
        if not audio:
            raise SpeechError("tts_failed")
        return bytes(audio)
