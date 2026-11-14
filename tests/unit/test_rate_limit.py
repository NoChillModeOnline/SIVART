"""Sliding-window limits on the owner API: request budgets and a failed-auth lockout."""

import httpx
import pytest
from fastapi import APIRouter, Depends, FastAPI

from apps.api.auth import Budget, Limits
from apps.api.ratelimit import SlidingWindowLimiter
from tests.fakes import owner_access

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
GOOD = {"Authorization": f"Bearer {TOKEN}"}
BAD = {"Authorization": "Bearer not-the-token"}
WINDOW = 60.0


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


def _limiter(clock: Clock, limit: int, **kwargs: int) -> SlidingWindowLimiter:
    return SlidingWindowLimiter(limit=limit, window_seconds=WINDOW, clock=clock, **kwargs)


def test_allows_up_to_the_limit_then_reports_when_to_retry(clock: Clock) -> None:
    limiter = _limiter(clock, 3)
    for _ in range(3):
        assert limiter.retry_after("a") is None
        limiter.record("a")

    clock.now += 20

    assert limiter.retry_after("a") == pytest.approx(WINDOW - 20)


def test_checking_does_not_use_up_the_budget(clock: Clock) -> None:
    limiter = _limiter(clock, 1)

    assert all(limiter.retry_after("a") is None for _ in range(10))


def test_the_budget_returns_as_hits_leave_the_window(clock: Clock) -> None:
    limiter = _limiter(clock, 2)
    limiter.record("a")
    clock.now += 40
    limiter.record("a")
    assert limiter.retry_after("a") is not None

    clock.now += 21  # the first hit is now 61s old; the second is 21s old

    assert limiter.retry_after("a") is None


def test_clients_have_separate_budgets(clock: Clock) -> None:
    limiter = _limiter(clock, 1)
    limiter.record("a")

    assert limiter.retry_after("a") is not None
    assert limiter.retry_after("b") is None


def test_memory_is_bounded_by_the_number_of_tracked_clients(clock: Clock) -> None:
    limiter = _limiter(clock, 1, max_keys=3)

    for index in range(50):
        limiter.record(f"client-{index}")

    assert limiter.tracked_keys <= 3


def _app(clock: Clock, *, failures: int = 1000, requests: int = 1000) -> httpx.AsyncClient:
    limits = Limits.of(
        failures=failures,
        owner=requests,
        run=1000,
        propose=1000,
        window_seconds=WINDOW,
        clock=clock,
    )
    access = owner_access(TOKEN, limits=limits)
    router = APIRouter(dependencies=[Depends(access.guard(Budget.OWNER))])

    @router.get("/ping")
    async def ping() -> dict[str, str]:
        return {"ok": "yes"}

    app = FastAPI()
    app.include_router(router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def test_requests_over_the_budget_get_429_with_retry_after(clock: Clock) -> None:
    async with _app(clock, requests=3) as client:
        statuses = [(await client.get("/ping", headers=GOOD)).status_code for _ in range(3)]
        blocked = await client.get("/ping", headers=GOOD)

    assert statuses == [200, 200, 200]
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1
    assert TOKEN not in blocked.text


async def test_requests_without_the_token_do_not_spend_the_owners_budget(clock: Clock) -> None:
    async with _app(clock, requests=1) as client:
        rejected = [(await client.get("/ping", headers=BAD)).status_code for _ in range(5)]
        accepted = await client.get("/ping", headers=GOOD)

    assert rejected == [401] * 5
    assert accepted.status_code == 200


async def test_repeated_bad_tokens_lock_the_client_out_even_for_the_right_token(
    clock: Clock,
) -> None:
    async with _app(clock, failures=3) as client:
        failed = [(await client.get("/ping", headers=BAD)).status_code for _ in range(3)]
        locked_bad = await client.get("/ping", headers=BAD)
        locked_good = await client.get("/ping", headers=GOOD)
        clock.now += WINDOW + 1
        after = await client.get("/ping", headers=GOOD)

    assert failed == [401, 401, 401]
    assert locked_bad.status_code == 429
    assert locked_good.status_code == 429  # guessing must not pay off at the limit
    assert int(locked_good.headers["Retry-After"]) >= 1
    assert after.status_code == 200


async def test_successful_requests_never_count_as_failures(clock: Clock) -> None:
    async with _app(clock, failures=2) as client:
        statuses = [(await client.get("/ping", headers=GOOD)).status_code for _ in range(20)]

    assert set(statuses) == {200}
