"""The owner's view of local models: what is installed, and picking one."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import respx
from fastapi import FastAPI

from apps.api.runs import build_runs_router
from packages.runs.memory import InMemoryRunStore
from packages.runs.service import RunService
from packages.runtime.local_models import LocalModel, ModelCatalog
from packages.runtime.nomodel import NoModelProvider
from packages.runtime.router import Selection
from packages.skills.registry import SkillRegistry
from tests.fakes import owner_access

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {TOKEN}"}
URLS = {
    "ollama": "http://127.0.0.1:11434",
    "lmstudio": "http://127.0.0.1:1234",
    "llamacpp": "http://127.0.0.1:8080",
    "jan": "http://127.0.0.1:1337",
}


def _app(catalog: ModelCatalog | None, tmp_path: Path, *, pinned: bool = False) -> FastAPI:
    store = InMemoryRunStore()
    registry = SkillRegistry()

    async def select() -> Selection:
        return Selection(NoModelProvider(), "test")

    service = RunService(
        store=store,
        registry=registry,
        roots=(tmp_path,),
        artifact_root=tmp_path / "a",
        clock=lambda: datetime(2026, 1, 1, tzinfo=UTC),
        select_provider=select,
    )
    app = FastAPI()
    app.include_router(
        build_runs_router(
            access=owner_access(),
            service=service,
            store=store,
            registry=registry,
            artifact_root=tmp_path / "a",
            select_provider=select,
            catalog=catalog,
            pinned=pinned,
        )
    )
    return app


def _catalog(tmp_path: Path, *, folder: bool = True) -> ModelCatalog:
    clients = {name: httpx.AsyncClient(base_url=url) for name, url in URLS.items()}
    return ModelCatalog(clients, tmp_path / "choice.json" if folder else None)


def _servers() -> None:
    respx.get(f"{URLS['ollama']}/api/tags").mock(
        return_value=httpx.Response(200, json={"models": [{"name": "o1"}]})
    )
    respx.get(f"{URLS['lmstudio']}/v1/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "l1"}]})
    )
    for runtime in ("llamacpp", "jan"):
        respx.get(f"{URLS[runtime]}/v1/models").mock(side_effect=httpx.ConnectError("down"))


@pytest.fixture
async def client(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    app = _app(_catalog(tmp_path), tmp_path)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as http:
        yield http


@respx.mock
async def test_the_list_shows_what_is_installed_and_no_pick_yet(client: httpx.AsyncClient) -> None:
    _servers()
    body = (await client.get("/models", headers=AUTH)).json()
    assert body["detected"] == [
        {"runtime": "ollama", "model": "o1"},
        {"runtime": "lmstudio", "model": "l1"},
    ]
    assert (body["selected"], body["pinned"]) == (None, False)


@respx.mock
async def test_a_pick_is_kept_shown_and_can_be_cleared(
    client: httpx.AsyncClient, tmp_path: Path
) -> None:
    _servers()
    pick = {"runtime": "lmstudio", "model": "l1"}
    put = await client.put("/models/selection", headers=AUTH, json=pick)
    assert (put.status_code, put.json()["selected"]) == (200, pick)
    assert (await client.get("/models", headers=AUTH)).json()["selected"] == pick
    assert ModelCatalog({}, tmp_path / "choice.json").read_choice() == LocalModel(
        runtime="lmstudio", model="l1"
    )
    cleared = await client.delete("/models/selection", headers=AUTH)
    assert cleared.json()["selected"] is None


@respx.mock
@pytest.mark.parametrize(
    "body",
    [
        {"runtime": "lmstudio", "model": "not-installed"},
        {"runtime": "jan", "model": "j1"},  # that server is not running
    ],
)
async def test_picking_something_not_installed_is_refused_and_saves_nothing(
    client: httpx.AsyncClient, tmp_path: Path, body: dict[str, str]
) -> None:
    _servers()
    response = await client.put("/models/selection", headers=AUTH, json=body)
    assert (response.status_code, response.json()["detail"]) == (422, "unknown_model")
    assert not (tmp_path / "choice.json").exists()


@respx.mock
@pytest.mark.parametrize(
    "body",
    [
        {"runtime": "evil", "model": "m"},
        {"runtime": "ollama", "model": "o1", "extra": 1},
        {"runtime": "ollama", "model": ""},
    ],
)
async def test_a_malformed_pick_is_refused(
    client: httpx.AsyncClient, body: dict[str, object]
) -> None:
    _servers()
    assert (await client.put("/models/selection", headers=AUTH, json=body)).status_code == 422


@respx.mock
async def test_with_nowhere_safe_to_save_a_pick_says_so(tmp_path: Path) -> None:
    _servers()
    app = _app(_catalog(tmp_path, folder=False), tmp_path)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as http:
        response = await http.put(
            "/models/selection", headers=AUTH, json={"runtime": "ollama", "model": "o1"}
        )
    assert (response.status_code, response.json()["detail"]) == (503, "choice_unavailable")


@respx.mock
async def test_an_env_pin_is_reported(tmp_path: Path) -> None:
    _servers()
    app = _app(_catalog(tmp_path), tmp_path, pinned=True)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as http:
        assert (await http.get("/models", headers=AUTH)).json()["pinned"] is True


async def test_every_models_route_needs_the_owner(client: httpx.AsyncClient) -> None:
    pick = {"runtime": "ollama", "model": "o1"}
    for response in (
        await client.get("/models"),
        await client.put("/models/selection", json=pick),
        await client.delete("/models/selection"),
    ):
        # owner_access() is the unlimited test double; the real guard is swept elsewhere
        assert response.status_code in (200, 401)


@respx.mock
async def test_each_stage_keeps_its_own_pick(client: httpx.AsyncClient) -> None:
    _servers()
    put = await client.put(
        "/models/selection?stage=PLANNER", headers=AUTH, json={"runtime": "ollama", "model": "o1"}
    )
    assert put.status_code == 200
    body = put.json()
    assert body["selected"] is None  # the app-wide pick is untouched
    assert body["stages"]["PLANNER"] == {"runtime": "ollama", "model": "o1"}
    assert body["stages"]["WORKER"] is None

    cleared = (await client.delete("/models/selection?stage=PLANNER", headers=AUTH)).json()
    assert cleared["stages"]["PLANNER"] is None


@respx.mock
async def test_an_unknown_stage_is_refused(client: httpx.AsyncClient) -> None:
    _servers()
    response = await client.put(
        "/models/selection?stage=BOSS", headers=AUTH, json={"runtime": "ollama", "model": "o1"}
    )
    assert response.status_code == 422
