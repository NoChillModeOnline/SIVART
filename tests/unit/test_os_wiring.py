from pathlib import Path

import httpx
import pytest
import respx
from sqlalchemy.ext.asyncio import create_async_engine

from apps.api.main import create_app
from packages.core.settings import Settings
from packages.runs.wiring import build_run_runtime

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
URL = "postgresql+asyncpg://app:pw@localhost:5432/none"  # pragma: allowlist secret


def make(**env: str) -> Settings:
    return Settings(_env_file=None, **env)  # type: ignore[call-arg]


@respx.mock
async def test_the_runtime_registers_project_status_and_honours_settings(tmp_path: Path) -> None:
    respx.get("http://127.0.0.1:11434/api/tags").mock(
        return_value=httpx.Response(
            200, json={"models": []}
        )  # never the real Ollama on this machine
    )
    settings = make(repo_roots=str(tmp_path), artifact_root=str(tmp_path / "out"))
    engine = create_async_engine(URL)
    runtime = build_run_runtime(settings, engine)
    try:
        assert [s.manifest.id for s in runtime.registry.all()] == [
            "meeting-prep",
            "project-briefing",
            "project-status",
            "status-note-drafter",
        ]
        selection = await runtime.select_provider()
        assert selection.provider.is_model is False  # no OLLAMA_MODEL configured
        assert selection.reason == "no_model_configured"
    finally:
        await runtime.aclose()
        await engine.dispose()


async def test_the_app_serves_the_runs_api_only_with_a_database_and_token() -> None:
    bare = create_app(make(), checks=[])
    full = create_app(make(database_url=URL, owner_api_token=TOKEN), checks=[])
    for app, expected in ((bare, 404), (full, 401)):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.get("/skills")).status_code == expected
            assert (await client.get("/session")).status_code == (404 if expected == 404 else 401)


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    out = tmp_path / "dist"
    (out / "assets").mkdir(parents=True)
    (out / "index.html").write_text("<!doctype html><title>SIVART</title>", encoding="utf-8")
    (out / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    return out


async def test_the_gui_is_served_with_a_strict_content_security_policy(
    dist: Path, tmp_path: Path
) -> None:
    app = create_app(make(web_dist=str(dist)), checks=[])
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        index = await client.get("/")
        script = await client.get("/assets/app.js")
        missing = await client.get("/assets/nope.js")
    assert index.status_code == 200
    assert "SIVART" in index.text
    policy = index.headers["content-security-policy"]
    assert "default-src 'self'" in policy
    assert "script-src 'self'" in policy
    assert "frame-ancestors 'none'" in policy
    assert "unsafe-eval" not in policy
    assert index.headers["x-content-type-options"] == "nosniff"
    assert index.headers["referrer-policy"] == "no-referrer"
    assert script.status_code == 200
    assert missing.status_code == 404


async def test_api_routes_win_over_static_files(dist: Path) -> None:
    (dist / "skills").write_text("static file named like an API route", encoding="utf-8")
    app = create_app(make(web_dist=str(dist), database_url=URL, owner_api_token=TOKEN), checks=[])
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/skills")).status_code == 401


def test_a_missing_gui_build_is_not_an_error(tmp_path: Path) -> None:
    create_app(make(web_dist=str(tmp_path / "does-not-exist")), checks=[])


async def test_unknown_routes_stay_404_for_every_method_when_the_gui_is_mounted(dist: Path) -> None:
    app = create_app(make(web_dist=str(dist)), checks=[])
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        for method in ("GET", "POST", "PUT", "DELETE", "PATCH"):
            response = await client.request(method, "/propose")
            assert response.status_code == 404, method


@pytest.mark.parametrize(
    "path",
    [
        "/..%2fsecret.txt",
        "/..%2f..%2fsecret.txt",
        "/%2e%2e/secret.txt",
        "/%2e%2e%2fsecret.txt",
        "/../secret.txt",
        "/assets/..%2f..%2fsecret.txt",
        "/assets/%2e%2e/%2e%2e/secret.txt",
        "/..%5csecret.txt",
    ],
)
async def test_static_paths_cannot_climb_out_of_the_gui_folder(dist: Path, path: str) -> None:
    (dist.parent / "secret.txt").write_text("TOPSECRET", encoding="utf-8")
    app = create_app(make(web_dist=str(dist)), checks=[])
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(path)
    assert "TOPSECRET" not in response.text
    assert response.status_code in (400, 404)
