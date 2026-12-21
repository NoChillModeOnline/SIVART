"""Every route the app exposes is guarded by the owner guard, or is on an explicit public list.

This is the one place that proves "every owner route is authenticated and rate limited". A new
router that forgets its guard fails here; a deliberately public route must be added to PUBLIC.
"""

from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts

from apps.api import main
from apps.api.auth import Budget, Limits, OwnerGuard
from packages.core.settings import Settings

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
GOOD = {"Authorization": f"Bearer {TOKEN}"}
URL = "postgresql+asyncpg://app:pw@localhost:5432/none"  # pragma: allowlist secret

# The only routes that may be open to anyone. Adding to this list is a conscious decision.
PUBLIC_PATHS = frozenset(
    {"/health/live", "/health/ready", "/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}
)
# Each owner route must draw from the budget its path prefix names; everything else is RUN.
BUDGET_BY_PREFIX = {
    "/approvals": Budget.OWNER,
    "/actions": Budget.OWNER,
    "/proposals": Budget.OWNER,
    "/propose": Budget.PROPOSE,
    # An explicit month refresh is the same effect as POST /actions for calendar.fetch_month.
    "/calendar/months/{month}/refresh": Budget.OWNER,
}
PUBLIC_MOUNTS = frozenset({"gui"})  # the SPA static files, mounted last when a build exists


def _settings() -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=URL,
        owner_api_token=TOKEN,
        ollama_model="sweep-model",  # mounts /propose; no request ever reaches it
        voice_stt_model="base.en",  # never loaded
        voice_tts_url="http://127.0.0.1:4123",
    )


def _app(limits: Limits | None = None, mp: pytest.MonkeyPatch | None = None) -> FastAPI:
    if limits is not None and mp is not None:

        def standard() -> Limits:
            return limits

        mp.setattr(Limits, "standard", staticmethod(standard))
    return main.create_app(_settings(), checks=[])


def _is_public(route: Any) -> bool:
    # `route` is FastAPI's effective route context: it carries the included routers' dependencies.
    path: str = route.path
    return path in PUBLIC_PATHS or (
        getattr(route, "dependant", None) is None and route.name in PUBLIC_MOUNTS
    )


def _guard_of(route: Any) -> OwnerGuard | None:
    guards = [d.call for d in route.dependant.dependencies if isinstance(d.call, OwnerGuard)]
    assert len(guards) <= 1, route.path
    return guards[0] if guards else None


def _owner_routes() -> list[tuple[str, str, Budget, bool]]:
    found: list[tuple[str, str, Budget, bool]] = []
    contexts: list[Any] = list(iter_route_contexts(_app().routes))
    for route in contexts:
        if _is_public(route):
            continue
        assert getattr(route, "dependant", None) is not None, f"unexpected route: {route.path}"
        guard = _guard_of(route)
        assert guard is not None, f"unguarded route: {sorted(route.methods)} {route.path}"
        expected = next(
            (b for p, b in BUDGET_BY_PREFIX.items() if route.path.startswith(p)), Budget.RUN
        )
        assert guard.budget is expected, f"{route.path} draws from {guard.budget}, not {expected}"
        found.extend((m, route.path, guard.budget, guard.login) for m in sorted(route.methods))
    return found


ROUTES = _owner_routes()
IDS = [f"{m} {p}" for m, p, _, _ in ROUTES]


def _fill(path: str) -> str:
    return (
        path.replace("{run_id}", str(uuid4()))
        .replace("{work_order_id}", str(uuid4()))
        .replace("{request_id}", str(uuid4()))
        .replace("{proposal_id}", str(uuid4()))
        .replace("{artifact_id}", str(uuid4()))
        .replace("{account_id}", str(uuid4()))
        .replace("{connection_id}", str(uuid4()))
        .replace("{month}", "2026-11")
        .replace("{calendar_id}", str(uuid4()))
        .replace("{provider}", "outlook")
    )


def test_the_sweep_sees_every_budget_and_only_login_is_bearer_only() -> None:
    assert {budget for _, _, budget, _ in ROUTES} == set(Budget)
    assert [(m, p) for m, p, _, login in ROUTES if login] == [("POST", "/session")]
    assert not [p for _, p, _, _ in ROUTES if "{" in _fill(p)]  # every path parameter is filled


def test_the_calendar_routes_are_swept_with_their_budgets() -> None:
    # The sign-in callbacks are deliberately not here: they are not owner routes. They live on
    # their own loopback listeners (apps/api/calendar_callback.py).
    found = {(m, p): budget for m, p, budget, _ in ROUTES if p.startswith("/calendar")}
    c = "/calendar"

    assert found == {
        ("GET", f"{c}/providers"): Budget.RUN,
        ("GET", f"{c}/connections"): Budget.RUN,
        ("PUT", f"{c}/providers/{{provider}}/credentials"): Budget.RUN,
        ("DELETE", f"{c}/providers/{{provider}}/credentials"): Budget.RUN,
        ("POST", f"{c}/connections/outlook"): Budget.RUN,
        ("POST", f"{c}/connections/google"): Budget.RUN,
        ("POST", f"{c}/connections/{{connection_id}}/reconnect"): Budget.RUN,
        ("DELETE", f"{c}/connections/{{connection_id}}"): Budget.RUN,
        ("POST", f"{c}/demo-connections"): Budget.RUN,
        ("GET", f"{c}/connections/{{connection_id}}/calendars"): Budget.RUN,
        ("PATCH", f"{c}/connections/{{connection_id}}/calendars/{{calendar_id}}"): Budget.RUN,
        ("GET", f"{c}/months/{{month}}"): Budget.RUN,
        ("POST", f"{c}/months/{{month}}/refresh"): Budget.OWNER,
    }
    assert not [p for _, p, _, _ in ROUTES if p.endswith("/callback") or "integrations" in p]


@pytest.mark.parametrize(("method", "path", "budget", "login"), ROUTES, ids=IDS)
async def test_a_request_without_credentials_is_401(
    method: str, path: str, budget: Budget, login: bool
) -> None:
    transport = httpx.ASGITransport(app=_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.request(method, _fill(path))
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize(("method", "path", "budget", "login"), ROUTES, ids=IDS)
async def test_a_spent_budget_is_429_at_the_routes_own_budget(
    monkeypatch: pytest.MonkeyPatch, method: str, path: str, budget: Budget, login: bool
) -> None:
    limits = Limits.of(failures=100, owner=100, run=100, propose=100)
    transport = httpx.ASGITransport(app=_app(limits, monkeypatch))
    for _ in range(100):
        limits.budgets[budget].record("127.0.0.1")  # the test client's address
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.request(method, _fill(path), headers=GOOD)
    assert response.status_code == 429
    assert int(response.headers["retry-after"]) >= 1
    # The other budgets are untouched: this route draws from its own budget only.
    for other in set(Budget) - {budget}:
        assert limits.budgets[other].retry_after("127.0.0.1") is None


def test_limits_must_name_every_budget_so_a_gap_fails_at_wiring() -> None:
    full = Limits.of(failures=1, owner=1, run=1, propose=1)
    with pytest.raises(ValueError, match="one limiter per Budget"):
        Limits(failures=full.failures, budgets={})
