"""The sign-in callback: the one page Microsoft sends the browser back to (ADR 0006).

It answers two fixed strings and reflects nothing it was sent. Every way of not completing a sign-in
looks the same from outside, so a probe learns nothing, and failures are rate limited per client.
"""

from collections.abc import Mapping
from typing import Any

import pytest

from apps.api.integrations import build_callback_app
from apps.api.ratelimit import SlidingWindowLimiter
from packages.core.settings import OUTLOOK_CALLBACK_PATH
from packages.integrations.outlook.auth import SignInOutcome
from tests.outlook_rig import Rig, granted

HOSTS = ("localhost", "127.0.0.1")
OK_TEXT = b"Sign-in finished. Return to SIVART."
FAILED_TEXT = b"Sign-in did not complete. Start again from SIVART."
CLIENT = ("127.0.0.1", 50000)


class Response:
    def __init__(self, status: int, headers: Mapping[str, str], body: bytes) -> None:
        self.status = status
        self.headers = headers
        self.body = body


async def call(
    app: Any,
    *,
    method: str = "GET",
    path: str = OUTLOOK_CALLBACK_PATH,
    query: str = "",
    host: str | None = "127.0.0.1:8765",
    client: tuple[str, int] = CLIENT,
) -> Response:
    """Drive the ASGI app directly, so Host, client and method are exactly what we choose."""
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query.encode(),
        "headers": [(b"host", host.encode())] if host is not None else [],
        "client": client,
        "server": ("127.0.0.1", 8765),
    }
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    headers = {k.decode().lower(): v.decode() for k, v in start["headers"]}
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return Response(start["status"], headers, body)


class Ticker:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Setup:
    def __init__(self) -> None:
        self.rig = Rig()
        self.ticker = Ticker()
        self.limiter = SlidingWindowLimiter(limit=10, window_seconds=300, clock=self.ticker)
        self.app = build_callback_app(self.rig.signin, HOSTS, self.limiter)

    async def begin(self, uid: str = "u1") -> str:
        """Start a sign-in as the owner would, and return the state Microsoft will echo back."""
        self.rig.msal.exchange = granted(uid, "5d1c1f3e-0000-4000-8000-00000000a001")
        await self.rig.signin.start("Work", "work")
        return str(self.rig.msal.initiated[-1]["state"])


@pytest.fixture
def setup() -> Setup:
    return Setup()


def assert_fixed_security_headers(response: Response) -> None:
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["content-security-policy"] == "default-src 'none'"
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert response.headers["x-content-type-options"] == "nosniff"


# --- the allowed path


async def test_a_real_redirect_completes_the_sign_in_and_answers_the_fixed_page(
    setup: Setup,
) -> None:
    state = await setup.begin()

    response = await call(setup.app, query=f"code=authcode-1&state={state}")

    assert response.status == 200
    assert OK_TEXT in response.body
    assert_fixed_security_headers(response)
    accounts = await setup.rig.store.list_accounts()
    assert len(accounts) == 1
    assert setup.rig.attempts.recent()[0].status == "connected"


async def test_localhost_is_an_allowed_host_too(setup: Setup) -> None:
    state = await setup.begin()

    response = await call(setup.app, query=f"code=c&state={state}", host="localhost:8765")

    assert response.status == 200


# --- every way of not completing looks the same


async def _failure_cases(setup: Setup) -> dict[str, Response]:
    valid = await setup.begin("valid-user")
    cases: dict[str, Response] = {}
    cases["no state"] = await call(setup.app, query="code=c")
    cases["empty state"] = await call(setup.app, query="code=c&state=")
    cases["oversized state"] = await call(setup.app, query=f"code=c&state={'a' * 129}")
    cases["odd characters"] = await call(setup.app, query="code=c&state=a%20b%21%3Cscript%3E")
    cases["unknown state"] = await call(setup.app, query="code=c&state=never-issued")
    cases["wrong host"] = await call(
        setup.app, query=f"code=c&state={valid}", host="evil.example:8765"
    )
    cases["missing host"] = await call(setup.app, query=f"code=c&state={valid}", host=None)
    cases["duplicate state"] = await call(setup.app, query=f"state={valid}&state={valid}&code=c")
    cases["too many fields"] = await call(
        setup.app, query="&".join(f"k{i}=v" for i in range(40)) + f"&state={valid}"
    )
    return cases


async def test_every_failure_is_the_same_400_page_with_the_same_headers(setup: Setup) -> None:
    cases = await _failure_cases(setup)

    for name, response in cases.items():
        assert response.status == 400, name
        assert FAILED_TEXT in response.body, name
        assert response.body == cases["no state"].body, name
        assert_fixed_security_headers(response)


async def test_a_replayed_state_is_rejected(setup: Setup) -> None:
    state = await setup.begin()
    first = await call(setup.app, query=f"code=c&state={state}")

    replay = await call(setup.app, query=f"code=c&state={state}")

    assert (first.status, replay.status) == (200, 400)
    assert replay.body == (await call(setup.app, query="code=c")).body
    assert len(await setup.rig.store.list_accounts()) == 1  # still one


async def test_an_expired_state_is_rejected(setup: Setup) -> None:
    state = await setup.begin()
    setup.rig.clock.now = setup.rig.clock.now.replace(minute=setup.rig.clock.now.minute + 11)

    response = await call(setup.app, query=f"code=c&state={state}")

    assert response.status == 400
    assert await setup.rig.store.list_accounts() == []
    assert setup.rig.msal.exchanged == 0


async def test_a_state_issued_by_another_process_is_rejected(setup: Setup) -> None:
    other = Rig()  # another API process: its pending sign-ins are not ours
    other.msal.exchange = granted("u2", "5d1c1f3e-0000-4000-8000-00000000a001")
    await other.signin.start("Elsewhere", "work")
    foreign = str(other.msal.initiated[-1]["state"])

    response = await call(setup.app, query=f"code=c&state={foreign}")

    assert response.status == 400
    assert setup.rig.msal.exchanged == 0


async def test_the_host_is_checked_before_the_state_is_used_up(setup: Setup) -> None:
    state = await setup.begin()

    wrong = await call(setup.app, query=f"code=c&state={state}", host="evil.example")
    right = await call(setup.app, query=f"code=c&state={state}")

    assert (wrong.status, right.status) == (400, 200)  # the bad-Host probe did not burn the state


async def test_access_denied_is_an_abandoned_sign_in_and_msal_is_never_asked(
    setup: Setup,
) -> None:
    state = await setup.begin()

    response = await call(setup.app, query=f"error=access_denied&state={state}")

    assert response.status == 400
    assert setup.rig.attempts.recent()[0].status == "abandoned"
    assert setup.rig.msal.exchanged == 0
    assert await setup.rig.store.list_accounts() == []


async def test_a_consent_block_is_recorded_with_no_account_row(setup: Setup) -> None:
    state = await setup.begin()

    response = await call(
        setup.app,
        query=f"error=access_denied&error_description=AADSTS65001%3A%20no%20consent&state={state}",
    )

    assert response.status == 400
    assert FAILED_TEXT in response.body  # the browser is not told why; the owner's page is
    assert setup.rig.attempts.recent()[0].status == "consent_required"
    assert await setup.rig.store.list_accounts() == []


# --- nothing is reflected, nothing leaks


async def test_nothing_the_caller_sent_comes_back_in_any_response(
    setup: Setup, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    marker = "REFLECT-ME-0123456789"
    queries = [
        f"state={marker}&code={marker}",
        f"error={marker}&error_description={marker}&state={marker}",
        f"{marker}={marker}",
    ]

    for query in queries:
        response = await call(setup.app, query=query)
        assert marker.encode() not in response.body
        assert marker not in " ".join(response.headers.values())
    for path in (f"/{marker}", OUTLOOK_CALLBACK_PATH + f"/{marker}"):
        response = await call(setup.app, path=path)
        assert marker.encode() not in response.body
    response = await call(setup.app, method="POST", query=f"state={marker}")
    assert marker.encode() not in response.body
    out, err = capsys.readouterr()
    assert marker not in out + err + caplog.text


async def test_a_state_a_code_and_a_marker_never_reach_the_logs(
    setup: Setup, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    state = await setup.begin()

    await call(setup.app, query=f"code=THE-CODE-0123&state={state}")
    await call(setup.app, query=f"code=THE-CODE-0123&state={state}")  # a replay

    out, err = capsys.readouterr()
    haystack = out + err + caplog.text
    assert state not in haystack
    assert "THE-CODE-0123" not in haystack


async def test_an_exception_inside_the_sign_in_is_the_fixed_400_with_no_text(
    setup: Setup,
) -> None:
    class Exploding:
        async def complete(self, params: Mapping[str, str]) -> SignInOutcome:
            raise RuntimeError("Bearer sk-live-leaky-secret")  # pragma: allowlist secret

    app = build_callback_app(Exploding(), HOSTS, setup.limiter)

    response = await call(app, query="code=c&state=s")

    assert response.status == 400
    assert FAILED_TEXT in response.body
    assert b"sk-live" not in response.body


# --- only this one page exists


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"])
async def test_only_get_is_allowed_on_the_callback(setup: Setup, method: str) -> None:
    response = await call(setup.app, method=method)

    assert response.status == 405
    assert response.headers.get("allow") == "GET"
    assert_fixed_security_headers(response)


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/health/live",
        "/approvals",
        "/integrations/outlook",
        OUTLOOK_CALLBACK_PATH + "/",
        OUTLOOK_CALLBACK_PATH + "/x",
        "/INTEGRATIONS/OUTLOOK/CALLBACK",
    ],
)
async def test_any_other_path_is_a_plain_404(setup: Setup, path: str) -> None:
    response = await call(setup.app, path=path)

    assert response.status == 404
    assert_fixed_security_headers(response)


# --- failures are limited per client


async def test_the_eleventh_failure_in_five_minutes_is_a_429_with_retry_after(
    setup: Setup,
) -> None:
    for _ in range(10):
        assert (await call(setup.app, query="code=c&state=nope")).status == 400

    blocked = await call(setup.app, query="code=c&state=nope")

    assert blocked.status == 429
    assert int(blocked.headers["retry-after"]) >= 1
    assert_fixed_security_headers(blocked)


async def test_a_blocked_client_cannot_use_a_valid_state_and_the_state_survives(
    setup: Setup,
) -> None:
    state = await setup.begin()
    for _ in range(10):
        await call(setup.app, query="code=c&state=nope")

    blocked = await call(setup.app, query=f"code=c&state={state}")

    assert blocked.status == 429
    assert len(setup.rig.pending) == 1  # not claimed: the limiter runs before the lookup
    setup.ticker.now += 301  # the window passes
    assert (await call(setup.app, query=f"code=c&state={state}")).status == 200


async def test_the_limit_is_per_client(setup: Setup) -> None:
    for _ in range(10):
        await call(setup.app, query="code=c&state=nope", client=("127.0.0.1", 1))

    other = await call(setup.app, query="code=c&state=nope", client=("10.0.0.9", 1))

    assert other.status == 400  # a different client has its own budget


async def test_successful_sign_ins_do_not_spend_the_failure_budget(setup: Setup) -> None:
    for n in range(12):
        state = await setup.begin(f"user-{n}")
        assert (await call(setup.app, query=f"code=c&state={state}")).status == 200


async def test_every_non_success_spends_budget_including_cancelled_sign_ins(
    setup: Setup,
) -> None:
    for _ in range(10):
        state = await setup.begin()
        assert (await call(setup.app, query=f"error=access_denied&state={state}")).status == 400

    assert (await call(setup.app, query="code=c&state=nope")).status == 429
