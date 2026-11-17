"""The real MSAL object is built on first use, never at wiring time.

`msal.PublicClientApplication.__init__` asks Microsoft for the authority's configuration over the
network, so building it while the API starts would make startup (and every test that builds the app)
depend on the network.
"""

import threading
import time
from typing import Any

import pytest

from packages.integrations.outlook.auth import LazyMsalClient, MsalClient


class RecordingClient:
    """A stand-in for the real client that records what it was asked."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def initiate_auth_code_flow(
        self,
        scopes: list[str],
        redirect_uri: str | None = None,
        state: str | None = None,
        prompt: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        self.calls.append("initiate")
        return {"state": "s", "auth_uri": "https://login.microsoftonline.com/x"}

    def acquire_token_by_auth_code_flow(
        self,
        auth_code_flow: dict[str, Any],
        auth_response: dict[str, Any],
        scopes: list[str] | None = None,
    ) -> dict[str, Any]:
        self.calls.append("exchange")
        return {}

    def get_accounts(self, username: str | None = None) -> list[dict[str, Any]]:
        self.calls.append("accounts")
        return [{"home_account_id": "a.b"}]

    def acquire_token_silent_with_error(
        self, scopes: list[str], account: dict[str, Any] | None = None, **kwargs: Any
    ) -> dict[str, Any] | None:
        self.calls.append("silent")
        return None

    def remove_account(self, account: dict[str, Any]) -> None:
        self.calls.append("remove")


def test_wiring_the_client_builds_nothing() -> None:
    built: list[int] = []

    def factory() -> MsalClient:
        built.append(1)
        return RecordingClient()

    LazyMsalClient(factory)

    assert built == []  # no network, no folder, until something is actually asked


def test_the_first_call_builds_once_and_every_method_reaches_the_real_client() -> None:
    inner = RecordingClient()
    built: list[int] = []

    def factory() -> MsalClient:
        built.append(1)
        return inner

    lazy = LazyMsalClient(factory)
    lazy.initiate_auth_code_flow(["Calendars.ReadBasic"], redirect_uri="http://127.0.0.1:1/x")
    lazy.acquire_token_by_auth_code_flow({}, {})
    lazy.get_accounts()
    lazy.acquire_token_silent_with_error(["Calendars.ReadBasic"], account={})
    lazy.remove_account({})

    assert built == [1]
    assert inner.calls == ["initiate", "exchange", "accounts", "silent", "remove"]


def test_a_failed_build_is_retried_on_the_next_call_not_remembered() -> None:
    attempts: list[int] = []

    def factory() -> MsalClient:
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("Microsoft was unreachable")
        return RecordingClient()

    lazy = LazyMsalClient(factory)
    with pytest.raises(RuntimeError):
        lazy.get_accounts()

    assert lazy.get_accounts() == [{"home_account_id": "a.b"}]
    assert len(attempts) == 2


def test_two_threads_asking_at_once_build_exactly_one_client() -> None:
    built: list[int] = []
    start = threading.Barrier(8)

    def factory() -> MsalClient:
        built.append(1)
        time.sleep(0.05)  # long enough for the other threads to arrive
        return RecordingClient()

    lazy = LazyMsalClient(factory)

    def ask() -> None:
        start.wait()
        lazy.get_accounts()

    threads = [threading.Thread(target=ask) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert built == [1]
