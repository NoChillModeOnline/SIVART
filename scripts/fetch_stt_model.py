"""Download the speech-to-text model once, on purpose. The API itself never downloads anything.

    uv run python scripts/fetch_stt_model.py            # base.en (about 150 MB)
    uv run python scripts/fetch_stt_model.py small.en   # more accurate (about 500 MB)

The model is cached in the Hugging Face cache (HF_HOME). Then set VOICE_STT_MODEL to the same name.
"""

import sys

ALLOWED = ("tiny.en", "base.en", "small.en")


def main(argv: list[str]) -> int:
    name = argv[1] if len(argv) > 1 else "base.en"
    if name not in ALLOWED:
        print(f"model must be one of: {', '.join(ALLOWED)}")
        return 2
    from huggingface_hub import snapshot_download  # pyright: ignore[reportUnknownVariableType]

    snapshot_download(f"Systran/faster-whisper-{name}")
    print(f"downloaded {name}; set VOICE_STT_MODEL={name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
