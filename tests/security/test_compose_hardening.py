"""Guards on the rendered compose model (all profiles), whatever compose.yaml looks like."""

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(shutil.which("docker") is None, reason="docker CLI not available")


@pytest.fixture(scope="module")
def services() -> dict[str, dict[str, Any]]:
    env = {
        **os.environ,
        "POSTGRES_USER": "owner",
        "POSTGRES_PASSWORD": "owner-pw",  # pragma: allowlist secret
        "POSTGRES_DB": "d",
        "APP_DB_PASSWORD": "app-pw",  # pragma: allowlist secret
    }
    docker = shutil.which("docker")
    assert docker is not None
    command = [docker, "compose", "--env-file", "/dev/null", "--profile", "app"]
    result = subprocess.run(  # noqa: S603
        [*command, "config", "--format", "json"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)["services"]


def test_no_service_can_see_the_env_file(services: dict[str, dict[str, Any]]) -> None:
    env_file = ROOT / ".env"
    for name, service in services.items():
        for volume in service.get("volumes", []):
            if volume.get("type") != "bind":
                continue
            source = Path(volume["source"])
            assert not env_file.is_relative_to(source), f"{name} mounts {source}, exposing .env"


def test_bind_mounts_are_read_only(services: dict[str, dict[str, Any]]) -> None:
    for name, service in services.items():
        for volume in service.get("volumes", []):
            if volume.get("type") == "bind":
                assert volume.get("read_only") is True, f"{name} has a writable bind mount"


def test_no_privileged_containers_or_docker_socket(services: dict[str, dict[str, Any]]) -> None:
    for name, service in services.items():
        assert not service.get("privileged"), f"{name} is privileged"
        for volume in service.get("volumes", []):
            assert "docker.sock" not in str(volume.get("source")), (
                f"{name} mounts the Docker socket"
            )


@pytest.mark.parametrize("name", ["api", "worker", "discord_bot"])
def test_app_services_connect_as_the_app_role_not_the_owner(
    services: dict[str, dict[str, Any]], name: str
) -> None:
    environment = services[name]["environment"]

    expected = "://sivart_app:app-pw@postgres:"  # pragma: allowlist secret
    assert expected in environment["DATABASE_URL"]
    assert "owner-pw" not in str(environment)


def test_published_ports_bind_to_localhost_only(services: dict[str, dict[str, Any]]) -> None:
    for name, service in services.items():
        for port in service.get("ports", []):
            assert port.get("host_ip") == "127.0.0.1", f"{name} publishes {port} beyond localhost"
