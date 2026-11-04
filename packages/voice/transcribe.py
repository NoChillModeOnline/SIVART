"""Local speech-to-text with faster-whisper. Audio never leaves this machine.

The model is loaded only from files already on disk (``local_files_only``): this code never
downloads anything. A missing model is the ``model_missing`` code, and
``scripts/fetch_stt_model.py`` is the one deliberate way to fetch it. Audio is decoded in memory and
never written to disk or logged. Failures are bare reason codes; the exception text (which could
echo audio-derived words or paths) is never kept.
"""

import asyncio
import io
from collections.abc import Callable, Iterable
from typing import Any, Protocol

import numpy as np
from numpy.typing import NDArray

SAMPLE_RATE = 16_000
MAX_SECONDS = 60.0
MAX_TEXT_CHARS = 2_000


class VoiceError(Exception):
    """A transcription failure. ``code`` is the whole message: no paths, audio or words."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Transcriber(Protocol):
    async def transcribe(self, audio: bytes) -> str: ...


class SpeechModel(Protocol):
    def transcribe(self, audio: Any, **options: Any) -> tuple[Iterable[Any], Any]: ...


def _default_load(name: str) -> SpeechModel:
    from faster_whisper import WhisperModel  # pyright: ignore[reportMissingTypeStubs]

    # CPU and int8 keep it light and work on any machine; local_files_only forbids downloading.
    return WhisperModel(name, device="cpu", compute_type="int8", local_files_only=True)  # type: ignore[no-any-return]


def _default_decode(audio: bytes) -> NDArray[np.float32]:
    from faster_whisper.audio import decode_audio  # pyright: ignore[reportMissingTypeStubs]

    return decode_audio(io.BytesIO(audio), sampling_rate=SAMPLE_RATE)  # type: ignore[no-any-return]


class WhisperTranscriber:
    """Loads the model on first use and runs one transcription at a time, off the event loop."""

    def __init__(
        self,
        *,
        model: str,
        load: Callable[[str], SpeechModel] = _default_load,
        decode: Callable[[bytes], NDArray[np.float32]] = _default_decode,
    ) -> None:
        self._name = model
        self._load = load
        self._decode = decode
        self._model: SpeechModel | None = None
        self._lock = asyncio.Lock()

    async def transcribe(self, audio: bytes) -> str:
        if not audio:
            raise VoiceError("audio_invalid")
        async with self._lock:
            return await asyncio.to_thread(self._run, audio)

    def _run(self, audio: bytes) -> str:
        try:
            samples = self._decode(audio)
        except Exception:
            raise VoiceError("audio_invalid") from None
        if len(samples) == 0:
            raise VoiceError("audio_invalid")
        if len(samples) / SAMPLE_RATE > MAX_SECONDS:
            raise VoiceError("audio_too_long")
        if self._model is None:
            try:
                self._model = self._load(self._name)
            except Exception:
                raise VoiceError("model_missing") from None
        try:
            segments, _ = self._model.transcribe(
                samples, language="en", beam_size=1, vad_filter=True
            )
            text = " ".join(segment.text.strip() for segment in segments)
        except Exception:
            raise VoiceError("transcribe_failed") from None
        return " ".join(text.split())[:MAX_TEXT_CHARS]
