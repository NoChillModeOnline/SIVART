"""The local Chatterbox text-to-speech container (docker/chatterbox) stays buildable and private.

resemble-perth 1.0.1 (the last release) imports ``pkg_resources``, which setuptools 82 removed.
Perth swallows the ImportError and sets ``PerthImplicitWatermarker = None``, so Chatterbox fails at
model load with "'NoneType' object is not callable". These checks keep the pin and the build-time
guard in place.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = ROOT / "docker" / "chatterbox" / "Dockerfile"
COMPOSE = ROOT / "docker" / "chatterbox" / "compose.yaml"
SHA = re.compile(r"\b[0-9a-f]{40}\b")


def _dockerfile() -> str:
    return DOCKERFILE.read_text(encoding="utf-8")


def _compose() -> str:
    return COMPOSE.read_text(encoding="utf-8")


def test_setuptools_is_pinned_to_a_release_that_still_ships_pkg_resources() -> None:
    pins = re.findall(r"setuptools==(\d+)\.", _dockerfile())
    assert pins, "setuptools must be pinned to an exact version"
    assert all(int(major) < 81 for major in pins)


def test_setuptools_pin_is_installed_after_everything_else() -> None:
    text = _dockerfile()
    installs = [line for line in text.splitlines() if "uv pip install" in line]
    assert installs, "no uv pip install lines found"
    assert "setuptools==" in installs[-1]


def test_build_fails_when_the_watermarker_cannot_load() -> None:
    text = _dockerfile()
    assert "PerthImplicitWatermarker is not None" in text
    guard = text.index("PerthImplicitWatermarker is not None")
    assert guard > text.rindex("setuptools==")


def test_upstream_sources_are_pinned_to_commits() -> None:
    text = _dockerfile()
    assert "resemble-perth==1.0.1" in text
    assert "@exp" not in text
    # the server source and the chatterbox package are both pinned by commit
    assert len(set(SHA.findall(text))) >= 2
    assert "uv:latest" not in text


def test_port_is_bound_to_loopback_only() -> None:
    ports = re.findall(r'-\s*"([^"]+:4123)"', _compose())
    assert ports, "the 4123 port mapping is missing"
    assert all(mapping.startswith("127.0.0.1:") for mapping in ports)
