# Local Chatterbox text-to-speech server for SIVART's Speak button (docs/sivart-desktop.md, "Natural voice").
# Builds travisvn/chatterbox-tts-api (AGPLv3, run as a separate program; SIVART only calls its HTTP API) at a
# pinned commit, the same way as its docker/Dockerfile.uv.gpu, with every moving part pinned.
#
# Why this exists: resemble-perth 1.0.1 (its last release) imports pkg_resources, which setuptools 82 removed.
# Perth swallows that ImportError and sets PerthImplicitWatermarker = None, so the server's model load fails with
# "'NoneType' object is not callable". Upstream's Dockerfile installs setuptools unpinned, so every fresh build
# now gets setuptools 82+ and breaks. setuptools is pinned below 81 here, and the build stops if the watermarker
# still cannot load, so the failure shows at build time instead of on the first Speak.
FROM nvidia/cuda:12.4.1-runtime-ubuntu22.04

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends software-properties-common \
    && add-apt-repository ppa:deadsnakes/ppa \
    && apt-get update && apt-get install -y --no-install-recommends \
       python3.11 python3.11-dev python3.11-distutils git ca-certificates curl build-essential ffmpeg libsndfile1 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /bin/uv

WORKDIR /app
RUN uv venv --python /usr/bin/python3.11 /app/.venv
ENV VIRTUAL_ENV=/app/.venv
ENV PATH="/app/.venv/bin:$PATH"

# Server source (travisvn/chatterbox-tts-api, 2025-12-22).
ARG SERVER_COMMIT=a5f466128e4baa8e4cceb3bba9b7ca9de6f7ec6b
RUN git init -q /tmp/server \
    && git -C /tmp/server fetch -q --depth 1 https://github.com/travisvn/chatterbox-tts-api.git "$SERVER_COMMIT" \
    && git -C /tmp/server checkout -q FETCH_HEAD \
    && cp -r /tmp/server/app /tmp/server/main.py /tmp/server/voice-sample.mp3 /app/ \
    && rm -rf /tmp/server

RUN uv pip install torch==2.6.0 torchvision==0.21.0 torchaudio==2.6.0 --index-url https://download.pytorch.org/whl/cu124
RUN uv pip install fastapi "uvicorn[standard]" python-dotenv python-multipart requests psutil pydub sse-starlette
# The Chatterbox package the server expects (travisvn/chatterbox-multilingual, branch exp, pinned by commit).
RUN uv pip install resemble-perth==1.0.1 \
    "chatterbox-tts @ git+https://github.com/travisvn/chatterbox-multilingual.git@c33cc0286ad166f14dd143c02c2a1c3309ab4727"
# Last, so nothing above can move it: setuptools 81 deprecates pkg_resources and 82 removes it.
RUN uv pip install setuptools==80.10.2
RUN python -W ignore -c "import perth; assert perth.PerthImplicitWatermarker is not None, 'Perth watermarker cannot load'; print('watermarker OK')"

RUN mkdir -p /cache /voices /data/long_text_jobs

ENV PORT=4123 \
    HOST=0.0.0.0 \
    DEVICE=cuda \
    EXAGGERATION=0.5 \
    CFG_WEIGHT=0.5 \
    TEMPERATURE=0.8 \
    VOICE_SAMPLE_PATH=/app/voice-sample.mp3 \
    MAX_CHUNK_LENGTH=280 \
    MAX_TOTAL_LENGTH=3000 \
    MODEL_CACHE_DIR=/cache \
    VOICE_LIBRARY_DIR=/voices \
    LONG_TEXT_DATA_DIR=/data/long_text_jobs \
    NVIDIA_VISIBLE_DEVICES=all \
    NVIDIA_DRIVER_CAPABILITIES=compute,utility

EXPOSE 4123
HEALTHCHECK --interval=30s --timeout=30s --start-period=5m --retries=3 CMD curl -f http://localhost:4123/health || exit 1
CMD ["/app/.venv/bin/python", "main.py"]
