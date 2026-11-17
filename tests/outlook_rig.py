"""Shared fakes for the Outlook sign-in tests: a clock, a stand-in for MSAL, and a wired-up rig.

Nothing here touches the network. `FakeMsal` has the same five methods as
`msal.PublicClientApplication`.
"""

import base64
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from packages.core.settings import OUTLOOK_CALLBACK_PATH
from packages.integrations.outlook.auth import (
    MsalTokenSource,
    OutlookSignIn,
    PendingSignIns,
    SignInAttempts,
)
from packages.integrations.outlook.memory import InMemoryCalendarStore

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
CLIENT_ID = "0f1e2d3c-4b5a-4968-8776-655443322110"
REDIRECT = f"http://127.0.0.1:8765{OUTLOOK_CALLBACK_PATH}"
WORK_TENANT = "5d1c1f3e-0000-4000-8000-00000000a001"
SCHOOL_TENANT = "5d1c1f3e-0000-4000-8000-00000000b002"


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def b64(data: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


class FakeMsal:
    """Stands in for msal.PublicClientApplication: same five methods, no network."""

    def __init__(self) -> None:
        self.cache: dict[str, dict[str, Any]] = {}  # home_account_id -> account dict
        self.exchange: dict[str, Any] = {}  # what the next code exchange returns
        self.raw_exchange: dict[str, Any] | None = None  # returned exactly as given, if set
        self.silent: dict[str, dict[str, Any] | None] = {}  # per home id; missing = a good token
        self.initiated: list[dict[str, Any]] = []
        self.exchanged = 0
        self.raise_on: set[str] = set()  # method names that raise a leaky exception

    def _boom(self, name: str) -> None:
        if name in self.raise_on:
            raise RuntimeError(
                "Bearer sk-live-leaky-secret in upstream text"
            )  # pragma: allowlist secret

    def initiate_auth_code_flow(
        self,
        scopes: list[str],
        redirect_uri: str | None = None,
        state: str | None = None,
        prompt: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        self._boom("initiate_auth_code_flow")
        issued = f"state-{len(self.initiated)}-{uuid4().hex}"
        flow = {
            "state": issued,
            "code_verifier": f"verifier-{issued}",
            "auth_uri": f"https://login.microsoftonline.com/common/oauth2/v2.0/authorize?state={issued}",
            "redirect_uri": redirect_uri,
            "scope": scopes,
            "prompt": prompt,
        }
        self.initiated.append(flow)
        return flow

    def acquire_token_by_auth_code_flow(
        self,
        auth_code_flow: dict[str, Any],
        auth_response: dict[str, Any],
        scopes: list[str] | None = None,
    ) -> dict[str, Any]:
        self._boom("acquire_token_by_auth_code_flow")
        self.exchanged += 1
        if auth_response.get("state") != auth_code_flow["state"]:
            raise ValueError("state mismatch")
        if self.raw_exchange is not None:
            return self.raw_exchange
        result = dict(self.exchange)
        if "error" not in result:
            uid, utid = result["uid"], result["utid"]
            home = f"{uid}.{utid}"
            self.cache[home] = {"home_account_id": home, "username": f"{uid}@example.test"}
            result = {
                "access_token": f"at-for-{home}",  # pragma: allowlist secret
                "id_token_claims": {"tid": utid, "oid": uid},
                "client_info": b64({"uid": uid, "utid": utid}),
            }
        return result

    def get_accounts(self, username: str | None = None) -> list[dict[str, Any]]:
        self._boom("get_accounts")
        return list(self.cache.values())

    def acquire_token_silent_with_error(
        self, scopes: list[str], account: dict[str, Any] | None = None, **kwargs: Any
    ) -> dict[str, Any] | None:
        self._boom("acquire_token_silent_with_error")
        assert account is not None
        home = account["home_account_id"]
        if home in self.silent:
            return self.silent[home]
        return {"access_token": f"at-for-{home}", "expires_in": 3600}  # pragma: allowlist secret

    def remove_account(self, account: dict[str, Any]) -> None:
        self._boom("remove_account")
        self.cache.pop(account["home_account_id"], None)


def granted(uid: str, tenant: str) -> dict[str, Any]:
    return {"uid": uid, "utid": tenant}


class Rig:
    def __init__(self) -> None:
        self.clock = Clock()
        self.msal = FakeMsal()
        self.store = InMemoryCalendarStore()
        self.pending = PendingSignIns(self.clock)
        self.attempts = SignInAttempts(self.clock)
        self.signin = OutlookSignIn(
            client=self.msal,
            store=self.store,
            pending=self.pending,
            attempts=self.attempts,
            redirect_uri=REDIRECT,
            clock=self.clock,
        )
        self.tokens = MsalTokenSource(self.msal, self.store)

    async def sign_in(
        self,
        uid: str,
        tenant: str = WORK_TENANT,
        label: str = "Work",
        kind: Any = "work",
    ) -> UUID:
        self.msal.exchange = granted(uid, tenant)
        started = await self.signin.start(label, kind)
        state = self.msal.initiated[-1]["state"]
        outcome = await self.signin.complete({"code": "authcode-1", "state": state})
        assert outcome.status == "connected", outcome
        assert outcome.account_id is not None
        assert outcome.attempt_id == started.attempt_id
        return outcome.account_id
