import json
import subprocess
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from apps.api.ratelimit import SlidingWindowLimiter
from apps.api.runs import build_runs_router
from packages.runs.memory import InMemoryRunStore
from packages.runs.service import RunService
from packages.runtime.provider import ModelProvider
from packages.runtime.router import Selection
from packages.skills import project_status
from packages.skills.registry import SkillRegistry
from tests.fakes import FakeProvider

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {TOKEN}"}
NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
_GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]


@dataclass
class Env:
    client: httpx.AsyncClient
    service: RunService
    store: InMemoryRunStore
    repo: Path
    artifacts: Path


def _app(
    tmp_path: Path,
    repo: Path,
    provider: ModelProvider,
    requests: SlidingWindowLimiter | None = None,
    repo_roots: tuple[Path, ...] | None = None,
) -> tuple[FastAPI, RunService, InMemoryRunStore]:
    store = InMemoryRunStore()
    registry = SkillRegistry()
    project_status.register(registry)

    async def select() -> Selection:
        return Selection(provider, "test_selection")

    artifacts = tmp_path / "artifacts"
    service = RunService(
        store=store,
        registry=registry,
        roots=(repo,),
        artifact_root=artifacts,
        clock=lambda: NOW,
        select_provider=select,
    )
    router = build_runs_router(
        service=service,
        store=store,
        registry=registry,
        artifact_root=artifacts,
        select_provider=select,
        repo_roots=(repo,) if repo_roots is None else repo_roots,
        owner_token=SecretStr(TOKEN),
        requests=requests,
        poll_seconds=0.01,
    )
    app = FastAPI()
    app.include_router(router)
    return app, service, store


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    for args in (["init", "-b", "main"], ["commit", "--allow-empty", "-m", "first commit"]):
        subprocess.run([*_GIT, "-C", str(root), *args], check=True, capture_output=True)  # noqa: S603
    return root


@pytest.fixture
async def env(tmp_path: Path, repo: Path) -> AsyncIterator[Env]:
    app, service, store = _app(tmp_path, repo, FakeProvider(["All good."]))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield Env(client, service, store, repo, tmp_path / "artifacts")


async def _start(env: Env) -> UUID:
    response = await env.client.post(
        "/runs", headers=AUTH, json={"skill_id": "project-status", "input": {"root": str(env.repo)}}
    )
    assert response.status_code == 202
    return UUID(response.json()["id"])


async def _work(env: Env) -> None:
    claimed = await env.store.claim_next(NOW)
    assert claimed is not None
    await env.service.execute(claimed)


def _sse(text: str) -> list[dict[str, str]]:
    frames: list[dict[str, str]] = []
    for block in text.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if fields:
            frames.append(fields)
    return frames


async def test_every_route_needs_the_owner_token(env: Env) -> None:
    for method, path in (
        ("GET", "/skills"),
        ("GET", "/roots"),
        ("GET", "/runs"),
        ("POST", "/runs"),
        ("GET", f"/runs/{uuid4()}"),
        ("GET", f"/runs/{uuid4()}/events"),
        ("POST", f"/runs/{uuid4()}/cancel"),
        ("POST", "/runs/stop-all"),
        ("GET", f"/artifacts/{uuid4()}"),
        ("GET", "/status"),
    ):
        response = await env.client.request(method, path)
        assert response.status_code == 401, (method, path)


async def test_roots_lists_only_existing_approved_folders(env: Env, tmp_path: Path) -> None:
    app, _, _ = _app(tmp_path, env.repo, FakeProvider([]), repo_roots=(env.repo, tmp_path / "gone"))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/roots", headers=AUTH)
    assert response.status_code == 200
    assert response.json() == {"roots": [str(env.repo.resolve())]}


async def test_skills_list_describes_what_each_skill_may_do(env: Env) -> None:
    response = await env.client.get("/skills", headers=AUTH)
    assert response.status_code == 200
    (skill,) = response.json()
    assert skill["id"] == "project-status"
    assert skill["risk_tier"] == "read"
    assert skill["approval_required"] is False
    assert skill["manifest_hash"] == project_status.manifest.manifest_hash
    assert "root" in skill["input_schema"]["properties"]


async def test_creating_a_run_validates_the_skill_and_input(env: Env) -> None:
    unknown = await env.client.post("/runs", headers=AUTH, json={"skill_id": "nope", "input": {}})
    assert unknown.status_code == 404
    bad = await env.client.post(
        "/runs", headers=AUTH, json={"skill_id": "project-status", "input": {"x": 1}}
    )
    assert bad.status_code == 422
    extra = await env.client.post(
        "/runs", headers=AUTH, json={"skill_id": "project-status", "input": {}, "bonus": 1}
    )
    assert extra.status_code == 422


async def test_a_run_goes_from_queued_to_succeeded_with_artifacts(env: Env) -> None:
    run_id = await _start(env)
    queued = (await env.client.get(f"/runs/{run_id}", headers=AUTH)).json()
    assert queued["run"]["status"] == "queued"

    await _work(env)

    done = (await env.client.get(f"/runs/{run_id}", headers=AUTH)).json()
    assert done["run"]["status"] == "succeeded"
    assert sorted(a["relpath"].split("/")[-1] for a in done["artifacts"]) == [
        "report.json",
        "report.md",
    ]
    listed = (await env.client.get("/runs", headers=AUTH)).json()
    assert [r["id"] for r in listed] == [str(run_id)]


async def test_unknown_runs_are_404(env: Env) -> None:
    assert (await env.client.get(f"/runs/{uuid4()}", headers=AUTH)).status_code == 404
    assert (await env.client.get(f"/runs/{uuid4()}/events", headers=AUTH)).status_code == 404
    assert (await env.client.post(f"/runs/{uuid4()}/cancel", headers=AUTH)).status_code == 404


async def test_events_stream_as_sse_and_end_when_the_run_does(env: Env) -> None:
    run_id = await _start(env)
    await _work(env)

    response = await env.client.get(f"/runs/{run_id}/events", headers=AUTH)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-store"
    frames = _sse(response.text)
    assert frames[-1]["event"] == "end"
    ids = [int(f["id"]) for f in frames if "id" in f]
    assert ids == sorted(ids)
    assert ids[0] == 1
    kinds = {f["event"] for f in frames}
    assert {"status", "commentary", "artifact", "end"} <= kinds
    commentary = next(f for f in frames if f["event"] == "commentary")
    assert json.loads(commentary["data"])["source"] == "model"


async def test_a_reconnect_resumes_after_the_last_event_id(env: Env) -> None:
    run_id = await _start(env)
    await _work(env)
    everything = _sse((await env.client.get(f"/runs/{run_id}/events", headers=AUTH)).text)
    seen = [int(f["id"]) for f in everything if "id" in f]

    resumed = await env.client.get(
        f"/runs/{run_id}/events", headers={**AUTH, "Last-Event-ID": str(seen[2])}
    )

    assert [int(f["id"]) for f in _sse(resumed.text) if "id" in f] == seen[3:]
    by_query = await env.client.get(f"/runs/{run_id}/events?after={seen[-1]}", headers=AUTH)
    assert [f for f in _sse(by_query.text) if "id" in f] == []


async def test_cancelling_a_queued_run_stops_it_and_the_worker_skips_it(env: Env) -> None:
    run_id = await _start(env)
    response = await env.client.post(f"/runs/{run_id}/cancel", headers=AUTH)
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    assert await env.store.claim_next(NOW) is None


async def test_stop_all_cancels_everything_active(env: Env) -> None:
    await _start(env)
    await _start(env)
    response = await env.client.post("/runs/stop-all", headers=AUTH)
    assert response.json() == {"stopped": 2}
    assert (await env.client.post("/runs/stop-all", headers=AUTH)).json() == {"stopped": 0}


async def test_artifacts_are_served_inert_and_hash_checked(env: Env) -> None:
    run_id = await _start(env)
    await _work(env)
    detail = (await env.client.get(f"/runs/{run_id}", headers=AUTH)).json()
    markdown = next(a for a in detail["artifacts"] if a["relpath"].endswith("report.md"))

    served = await env.client.get(f"/artifacts/{markdown['id']}", headers=AUTH)

    assert served.status_code == 200
    assert served.headers["content-type"].startswith("text/plain")
    assert served.headers["x-content-type-options"] == "nosniff"
    assert "Project status" in served.text

    (env.artifacts / markdown["relpath"]).write_text("<script>alert(1)</script>", encoding="utf-8")
    tampered = await env.client.get(f"/artifacts/{markdown['id']}", headers=AUTH)
    assert tampered.status_code == 409
    assert "<script>" not in tampered.text
    assert (await env.client.get(f"/artifacts/{uuid4()}", headers=AUTH)).status_code == 404


async def test_status_reports_the_active_provider(env: Env) -> None:
    body = (await env.client.get("/status", headers=AUTH)).json()
    assert body == {"provider": "fake", "is_model": True, "reason": "test_selection"}


async def test_the_request_budget_returns_429_with_retry_after(tmp_path: Path, repo: Path) -> None:
    limiter = SlidingWindowLimiter(limit=2, window_seconds=60.0)
    app, _, _ = _app(tmp_path, repo, FakeProvider([]), requests=limiter)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/runs", headers=AUTH)).status_code == 200
        assert (await client.get("/runs", headers=AUTH)).status_code == 200
        limited = await client.get("/runs", headers=AUTH)
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) >= 1


async def test_an_artifact_whose_file_was_pruned_is_a_404(env: Env) -> None:
    run_id = await _start(env)
    await _work(env)
    detail = (await env.client.get(f"/runs/{run_id}", headers=AUTH)).json()
    first = detail["artifacts"][0]
    (env.artifacts / first["relpath"]).unlink()

    assert (await env.client.get(f"/artifacts/{first['id']}", headers=AUTH)).status_code == 404


@pytest.mark.parametrize("value", ["²".encode("latin-1"), b"9" * 5000, b"-1", b"1.5", b""])
async def test_a_malformed_last_event_id_is_ignored_not_a_server_error(
    env: Env, value: bytes
) -> None:
    run_id = await _start(env)
    await _work(env)
    everything = (await env.client.get(f"/runs/{run_id}/events", headers=AUTH)).text

    response = await env.client.get(
        f"/runs/{run_id}/events",
        headers=[(b"authorization", AUTH["Authorization"].encode()), (b"last-event-id", value)],
    )

    assert response.status_code == 200
    assert response.text == everything
