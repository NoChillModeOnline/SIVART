"""Outlook sign-in and tokens (Phase 2, slice 6a): service, token source, pending flows, setup.

The service logic runs against a fake MSAL client. The last section runs the REAL `msal` library
against a stub identity provider (no network) to prove the PKCE and error handling for real.
"""

import base64
import dataclasses
import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import pytest
import requests

from packages.core.settings import OUTLOOK_CALLBACK_PATH, Settings
from packages.integrations.outlook.auth import (
    CONSENT_CODES,
    MAX_ATTEMPTS,
    MAX_PENDING_SIGN_INS,
    PERSONAL_TENANT_ID,
    SCOPES,
    SIGN_IN_TTL,
    MsalTokenSource,
    OutlookSignIn,
    PendingSignIn,
    PendingSignIns,
    SignInAttempts,
    TokenCache,
    build_msal_client,
    outlook_setup,
)
from packages.integrations.outlook.graph import AccessTokenSource
from packages.integrations.outlook.memory import InMemoryCalendarStore, StoreUnavailableError
from packages.integrations.outlook.models import AccountStatus
from packages.integrations.outlook.provider import (
    CalendarProviderError,
    ConsentRequiredError,
    SignInExpiredError,
)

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


@pytest.fixture
def rig() -> Rig:
    return Rig()


# --- pending sign-ins: single use, expiry, bound ------------------------------------------------


def _pending(clock: Clock, label: str = "Work") -> PendingSignIn:
    return PendingSignIn(
        flow={"state": "s", "code_verifier": "the-pkce-verifier-value"},
        label=label,
        kind="work",
        attempt_id=uuid4(),
        issued_at=clock(),
    )


def test_a_pending_sign_in_can_be_claimed_exactly_once() -> None:
    clock = Clock()
    pending = PendingSignIns(clock)
    pending.add("state-a", _pending(clock))

    first = pending.claim("state-a")
    second = pending.claim("state-a")

    assert first is not None
    assert second is None  # a replayed callback finds nothing
    assert pending.claim("never-issued") is None


def test_a_pending_sign_in_expires_after_the_ttl() -> None:
    clock = Clock()
    pending = PendingSignIns(clock)
    pending.add("state-a", _pending(clock))

    clock.now += SIGN_IN_TTL - timedelta(seconds=1)
    assert len(pending) == 1
    clock.now += timedelta(seconds=2)

    assert pending.claim("state-a") is None


def test_pending_sign_ins_are_bounded_and_the_oldest_is_dropped() -> None:
    clock = Clock()
    pending = PendingSignIns(clock)
    for n in range(MAX_PENDING_SIGN_INS + 3):
        clock.now += timedelta(seconds=1)
        pending.add(f"state-{n}", _pending(clock))

    assert len(pending) == MAX_PENDING_SIGN_INS
    assert pending.claim("state-0") is None  # evicted
    assert pending.claim(f"state-{MAX_PENDING_SIGN_INS + 2}") is not None


def test_a_pending_sign_in_never_shows_its_pkce_verifier() -> None:
    clock = Clock()
    entry = _pending(clock)

    for text in (repr(entry), str(entry), f"{entry}"):
        assert "the-pkce-verifier-value" not in text


def test_attempts_are_bounded_and_a_stale_pending_one_reads_as_abandoned() -> None:
    clock = Clock()
    attempts = SignInAttempts(clock)
    first = uuid4()
    attempts.begin(first, label="One", kind="work")

    assert [a.status for a in attempts.recent()] == ["pending"]
    clock.now += SIGN_IN_TTL + timedelta(seconds=1)
    assert [a.status for a in attempts.recent()] == ["abandoned"]  # nobody came back

    for n in range(MAX_ATTEMPTS + 5):
        attempts.begin(uuid4(), label=f"A{n}", kind="work")
    assert len(attempts.recent()) == MAX_ATTEMPTS
    assert all(a.attempt_id != first for a in attempts.recent())


# --- starting a sign-in ---------------------------------------------------------------------------


async def test_start_asks_microsoft_for_calendar_read_basic_only_and_offers_account_choice(
    rig: Rig,
) -> None:
    started = await rig.signin.start("Work", "work")

    flow = rig.msal.initiated[-1]
    assert flow["scope"] == list(SCOPES) == ["Calendars.ReadBasic"]
    assert flow["prompt"] == "select_account"  # so a second account can be added
    assert flow["redirect_uri"] == REDIRECT
    assert started.authorization_url == flow["auth_uri"]
    assert started.expires_in_seconds == int(SIGN_IN_TTL.total_seconds())
    assert rig.attempts.recent()[0].status == "pending"


@pytest.mark.parametrize("label", ["", "   ", "x" * 81, "bad\nlabel", "tab\there", "\x00nul"])
async def test_start_refuses_an_unusable_label(rig: Rig, label: str) -> None:
    with pytest.raises(ValueError, match="sign-in request"):
        await rig.signin.start(label, "work")

    assert rig.msal.initiated == []  # Microsoft was never asked


async def test_start_refuses_a_kind_other_than_work_or_school(rig: Rig) -> None:
    with pytest.raises(ValueError, match="sign-in request"):
        await rig.signin.start("Work", "personal")  # type: ignore[arg-type]  # personal is detected


async def test_a_failing_msal_start_reports_the_type_only(rig: Rig) -> None:
    rig.msal.raise_on = {"initiate_auth_code_flow"}

    with pytest.raises(RuntimeError) as raised:
        await rig.signin.start("Work", "work")

    assert "sk-live" not in repr(raised.value.__cause__)  # nothing leaky is chained
    assert str(raised.value) == "sign-in could not start"


# --- completing a sign-in -------------------------------------------------------------------------


async def test_a_work_sign_in_stores_a_connected_account_keyed_by_its_home_account_id(
    rig: Rig,
) -> None:
    account = await rig.sign_in("uid-1", WORK_TENANT, "Work", "work")

    stored = await rig.store.get_account(account)
    assert stored is not None
    assert (stored.provider, stored.label, stored.tenant_kind) == ("outlook", "Work", "work")
    assert stored.status is AccountStatus.CONNECTED
    assert await rig.store.msal_account_id(account) == f"uid-1.{WORK_TENANT}"
    assert rig.attempts.recent()[0].status == "connected"


async def test_a_personal_tenant_is_detected_whatever_kind_the_owner_declared(rig: Rig) -> None:
    account = await rig.sign_in("uid-2", PERSONAL_TENANT_ID, "Home", "work")

    stored = await rig.store.get_account(account)
    assert stored is not None
    assert stored.tenant_kind == "personal"


async def test_a_school_account_takes_the_kind_the_owner_declared(rig: Rig) -> None:
    account = await rig.sign_in("uid-3", SCHOOL_TENANT, "Uni", "school")

    stored = await rig.store.get_account(account)
    assert stored is not None
    assert stored.tenant_kind == "school"


async def test_the_same_sign_in_twice_refreshes_the_account_instead_of_failing(rig: Rig) -> None:
    first = await rig.sign_in("uid-1", WORK_TENANT, "Work", "work")
    await rig.store.set_account_status(first, AccountStatus.EXPIRED, at=NOW)

    second = await rig.sign_in("uid-1", WORK_TENANT, "A different label", "school")

    assert second == first  # one row, not two
    stored = await rig.store.get_account(first)
    assert stored is not None
    assert stored.status is AccountStatus.CONNECTED  # revived
    assert (stored.label, stored.tenant_kind) == ("Work", "work")  # the owner's first choices stay
    assert len(await rig.store.list_accounts()) == 1


async def test_signing_in_again_revives_a_removed_account(rig: Rig) -> None:
    first = await rig.sign_in("uid-1", WORK_TENANT)
    await rig.signin.sign_out(first)

    again = await rig.sign_in("uid-1", WORK_TENANT)

    assert again == first
    stored = await rig.store.get_account(first)
    assert stored is not None
    assert stored.status is AccountStatus.CONNECTED


async def test_losing_the_race_to_add_the_same_sign_in_is_treated_as_a_refresh(rig: Rig) -> None:
    class Racy(InMemoryCalendarStore):
        def __init__(self) -> None:
            super().__init__()
            self.lookups = 0

        async def account_for_sign_in(self, provider: str, msal_account_id: str):  # type: ignore[no-untyped-def]
            self.lookups += 1
            if self.lookups == 1:
                return None  # not there yet when we look, there by the time we add
            return await super().account_for_sign_in(provider, msal_account_id)

    racy = Racy()
    rig.store = racy
    rig.signin = OutlookSignIn(
        client=rig.msal,
        store=racy,
        pending=rig.pending,
        attempts=rig.attempts,
        redirect_uri=REDIRECT,
        clock=rig.clock,
    )
    first = await rig.sign_in("uid-9", WORK_TENANT)
    racy.lookups = 0

    second = await rig.sign_in("uid-9", WORK_TENANT)  # its first lookup misses, the add collides

    assert second == first
    assert len(await racy.list_accounts()) == 1


@pytest.mark.parametrize("params", [{"code": "c"}, {"code": "c", "state": ""}, {}])
async def test_a_callback_without_a_usable_state_is_rejected_and_msal_is_not_asked(
    rig: Rig, params: dict[str, str]
) -> None:
    outcome = await rig.signin.complete(params)

    assert outcome.status == "rejected"
    assert rig.msal.exchanged == 0


async def test_an_unknown_replayed_or_expired_state_is_rejected(rig: Rig) -> None:
    rig.msal.exchange = granted("uid-1", WORK_TENANT)
    await rig.signin.start("Work", "work")
    state = rig.msal.initiated[-1]["state"]

    unknown = await rig.signin.complete({"code": "c", "state": "other-process-state"})
    first = await rig.signin.complete({"code": "c", "state": state})
    replay = await rig.signin.complete({"code": "c", "state": state})
    await rig.signin.start("Work", "work")
    rig.clock.now += SIGN_IN_TTL + timedelta(seconds=1)
    expired = await rig.signin.complete({"code": "c", "state": rig.msal.initiated[-1]["state"]})

    assert (unknown.status, first.status, replay.status, expired.status) == (
        "rejected",
        "connected",
        "rejected",
        "rejected",
    )
    assert rig.msal.exchanged == 1  # only the one valid callback reached MSAL


class CountingPending(PendingSignIns):
    """Counts lookups, so a test can see that junk never even reaches the pending store."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(clock)
        self.lookups: list[str] = []

    def claim(self, state: str) -> PendingSignIn | None:
        self.lookups.append(state)
        return super().claim(state)


@pytest.mark.parametrize("state", ["a" * 129, "has space", "semi;colon", "new\nline", "é" * 5])
async def test_an_oversized_or_odd_state_is_rejected_before_any_lookup(
    rig: Rig, state: str
) -> None:
    counting = CountingPending(rig.clock)
    signin = OutlookSignIn(
        client=rig.msal,
        store=rig.store,
        pending=counting,
        attempts=rig.attempts,
        redirect_uri=REDIRECT,
        clock=rig.clock,
    )

    outcome = await signin.complete({"code": "c", "state": state})

    assert outcome.status == "rejected"
    assert counting.lookups == []  # the shape check runs first: junk costs nothing


async def test_access_denied_on_the_redirect_is_an_abandoned_sign_in_with_no_account(
    rig: Rig,
) -> None:
    started = await rig.signin.start("Work", "work")
    state = rig.msal.initiated[-1]["state"]

    outcome = await rig.signin.complete(
        {"error": "access_denied", "error_description": "user said no", "state": state}
    )

    assert (outcome.status, outcome.attempt_id) == ("abandoned", started.attempt_id)
    assert await rig.store.list_accounts() == []
    assert rig.msal.exchanged == 0  # an error redirect is classified without calling MSAL
    assert rig.attempts.recent()[0].status == "abandoned"


@pytest.mark.parametrize(
    "params",
    [
        {"error": "consent_required"},
        {"error": "access_denied", "error_description": "AADSTS65001: the user has not consented"},
        {"error": "access_denied", "error_description": "AADSTS90094: admin consent is needed"},
        {"error": "server_error", "error_description": "AADSTS650056: misconfigured application"},
    ],
)
async def test_a_consent_block_on_the_redirect_is_consent_required_with_no_account(
    rig: Rig, params: dict[str, str]
) -> None:
    await rig.signin.start("Work", "work")
    state = rig.msal.initiated[-1]["state"]

    outcome = await rig.signin.complete({**params, "state": state})

    assert outcome.status == "consent_required"
    assert await rig.store.list_accounts() == []  # no id token, so no account to hold a status
    assert rig.attempts.recent()[0].status == "consent_required"
    assert "AADSTS" not in repr(outcome)  # the description is not kept


@pytest.mark.parametrize(
    "result",
    [
        {"error": "consent_required", "error_description": "x"},
        {"error": "invalid_request", "error_codes": [90094], "error_description": "x"},
        {"error": "invalid_grant", "error_codes": [65001], "error_description": "x"},
    ],
)
async def test_a_consent_block_at_the_token_endpoint_is_consent_required(
    rig: Rig, result: dict[str, Any]
) -> None:
    rig.msal.exchange = result
    await rig.signin.start("Work", "work")
    state = rig.msal.initiated[-1]["state"]

    outcome = await rig.signin.complete({"code": "c", "state": state})

    assert outcome.status == "consent_required"
    assert await rig.store.list_accounts() == []


async def test_any_other_token_error_is_a_failed_sign_in_with_no_account(rig: Rig) -> None:
    rig.msal.exchange = {"error": "invalid_client", "error_description": "AADSTS7000218 secret?"}
    await rig.signin.start("Work", "work")
    state = rig.msal.initiated[-1]["state"]

    outcome = await rig.signin.complete({"code": "c", "state": state})

    assert outcome.status == "failed"
    assert "7000218" not in repr(outcome)
    assert await rig.store.list_accounts() == []


async def test_a_state_mismatch_inside_msal_is_a_failed_sign_in(rig: Rig) -> None:
    await rig.signin.start("Work", "work")
    state = rig.msal.initiated[-1]["state"]
    entry = rig.pending.claim(state)
    assert entry is not None
    rig.pending.add(state, dataclasses.replace(entry, flow={**entry.flow, "state": "x"}))

    outcome = await rig.signin.complete({"code": "c", "state": state})

    assert outcome.status == "failed"  # MSAL raised ValueError


async def test_an_unreadable_store_ends_the_sign_in_as_failed_without_leaking(rig: Rig) -> None:
    rig.msal.exchange = granted("uid-1", WORK_TENANT)
    await rig.signin.start("Work", "work")
    state = rig.msal.initiated[-1]["state"]
    rig.store.fail_on = {"*"}

    outcome = await rig.signin.complete({"code": "c", "state": state})

    assert outcome.status == "failed"
    rig.store.fail_on = set()
    assert await rig.store.list_accounts() == []


async def test_a_leaky_msal_exception_is_a_failed_sign_in_that_carries_no_text(rig: Rig) -> None:
    await rig.signin.start("Work", "work")
    state = rig.msal.initiated[-1]["state"]
    rig.msal.raise_on = {"acquire_token_by_auth_code_flow"}

    outcome = await rig.signin.complete({"code": "c", "state": state})

    assert outcome.status == "failed"
    assert "sk-live" not in repr(outcome)


# --- identity details, odd answers and persistent failures -------------------------------------


def _claims(**claims: str) -> dict[str, Any]:
    return {"access_token": "at", "id_token_claims": claims}


async def _complete_with(rig: Rig, answer: dict[str, Any]) -> Any:
    rig.msal.raw_exchange = answer
    await rig.signin.start("Work", "work")
    state = rig.msal.initiated[-1]["state"]
    return await rig.signin.complete({"code": "c", "state": state})


async def test_without_client_info_the_home_account_id_comes_from_the_id_token(rig: Rig) -> None:
    outcome = await _complete_with(rig, _claims(oid="oid-7", tid=WORK_TENANT))

    assert outcome.status == "connected"
    assert await rig.store.msal_account_id(outcome.account_id) == f"oid-7.{WORK_TENANT}"


async def test_garbled_client_info_falls_back_to_the_id_token(rig: Rig) -> None:
    answer = {**_claims(oid="oid-8", tid=WORK_TENANT), "client_info": "%%%not-base64%%%"}

    outcome = await _complete_with(rig, answer)

    assert outcome.status == "connected"
    assert await rig.store.msal_account_id(outcome.account_id) == f"oid-8.{WORK_TENANT}"


@pytest.mark.parametrize(
    "answer",
    [
        {"access_token": "at"},  # no identity at all
        {"access_token": "at", "id_token_claims": {"tid": WORK_TENANT}},  # no oid
        {"access_token": "at", "id_token_claims": "not a dict"},
        {**_claims(oid="o", tid=WORK_TENANT), "client_info": b64({"uid": 1, "utid": 2})},
    ],
)
async def test_a_sign_in_with_no_usable_identity_fails_and_stores_nothing(
    rig: Rig, answer: dict[str, Any]
) -> None:
    if "client_info" in answer:  # valid JSON but wrong types: must not be trusted, and no id token
        answer = {"access_token": "at", "client_info": answer["client_info"]}

    outcome = await _complete_with(rig, answer)

    assert outcome.status == "failed"
    assert await rig.store.list_accounts() == []


async def test_a_store_that_keeps_failing_to_add_ends_the_sign_in_as_failed(rig: Rig) -> None:
    class AddFails(InMemoryCalendarStore):
        async def add_account(self, *args: Any, **kwargs: Any) -> None:
            raise StoreUnavailableError

    store = AddFails()
    signin = OutlookSignIn(
        client=rig.msal,
        store=store,
        pending=rig.pending,
        attempts=rig.attempts,
        redirect_uri=REDIRECT,
        clock=rig.clock,
    )
    rig.msal.exchange = granted("uid-1", WORK_TENANT)
    await signin.start("Work", "work")

    outcome = await signin.complete({"code": "c", "state": rig.msal.initiated[-1]["state"]})

    assert outcome.status == "failed"
    assert await store.list_accounts() == []  # and no half-made account


async def test_an_msal_flow_without_a_state_or_address_is_a_start_failure(rig: Rig) -> None:
    original = rig.msal.initiate_auth_code_flow

    def broken(*args: Any, **kwargs: Any) -> dict[str, Any]:
        flow = original(*args, **kwargs)
        flow["state"] = None
        return flow

    rig.msal.initiate_auth_code_flow = broken  # type: ignore[method-assign]

    with pytest.raises(RuntimeError, match="sign-in could not start"):
        await rig.signin.start("Work", "work")
    assert len(rig.pending) == 0  # nothing half-registered


# --- tokens for several accounts ------------------------------------------------------------------


async def test_two_accounts_of_different_kinds_keep_separate_tokens(rig: Rig) -> None:
    work = await rig.sign_in("uid-w", WORK_TENANT, "Work", "work")
    personal = await rig.sign_in("uid-p", PERSONAL_TENANT_ID, "Home", "work")

    work_token = await rig.tokens.access_token(work)
    personal_token = await rig.tokens.access_token(personal)

    assert work_token == f"at-for-uid-w.{WORK_TENANT}"
    assert personal_token == f"at-for-uid-p.{PERSONAL_TENANT_ID}"
    assert work_token != personal_token


async def test_signing_one_out_leaves_the_other_connected(rig: Rig) -> None:
    work = await rig.sign_in("uid-w", WORK_TENANT, "Work", "work")
    personal = await rig.sign_in("uid-p", PERSONAL_TENANT_ID, "Home", "work")

    await rig.signin.sign_out(work)

    assert [a["home_account_id"] for a in rig.msal.cache.values()] == [
        f"uid-p.{PERSONAL_TENANT_ID}"
    ]
    stored = {a.id: a.status for a in await rig.store.list_accounts()}
    assert stored[work] is AccountStatus.DISCONNECTED
    assert stored[personal] is AccountStatus.CONNECTED
    assert await rig.tokens.access_token(personal) == f"at-for-uid-p.{PERSONAL_TENANT_ID}"
    with pytest.raises(SignInExpiredError):
        await rig.tokens.access_token(work)  # its tokens are gone


async def test_signing_out_an_account_msal_no_longer_knows_still_disconnects_it(rig: Rig) -> None:
    work = await rig.sign_in("uid-w", WORK_TENANT)
    rig.msal.cache.clear()  # e.g. the cache file was deleted

    await rig.signin.sign_out(work)

    stored = await rig.store.get_account(work)
    assert stored is not None
    assert stored.status is AccountStatus.DISCONNECTED


@pytest.mark.parametrize(
    "result",
    [
        None,  # silent returned nothing for a known account
        {"error": "invalid_grant", "error_codes": [70008]},
        {"error": "interaction_required", "error_codes": [50173]},
        {"error": "login_required"},
        {"error": "invalid_request", "error_codes": [700082]},
    ],
)
async def test_an_expired_or_revoked_sign_in_is_sign_in_expired(
    rig: Rig, result: dict[str, Any] | None
) -> None:
    account = await rig.sign_in("uid-w", WORK_TENANT)
    rig.msal.silent[f"uid-w.{WORK_TENANT}"] = result

    with pytest.raises(SignInExpiredError):
        await rig.tokens.access_token(account)


async def test_an_account_msal_does_not_know_or_that_never_signed_in_is_sign_in_expired(
    rig: Rig,
) -> None:
    account = await rig.sign_in("uid-w", WORK_TENANT)
    rig.msal.cache.clear()

    with pytest.raises(SignInExpiredError):
        await rig.tokens.access_token(account)
    with pytest.raises(SignInExpiredError):
        await rig.tokens.access_token(uuid4())  # no such account at all


@pytest.mark.parametrize("code", sorted(CONSENT_CODES))
async def test_every_consent_block_code_is_consent_required(rig: Rig, code: int) -> None:
    account = await rig.sign_in("uid-w", WORK_TENANT)
    rig.msal.silent[f"uid-w.{WORK_TENANT}"] = {"error": "invalid_grant", "error_codes": [code]}

    with pytest.raises(ConsentRequiredError):
        await rig.tokens.access_token(account)


async def test_junk_in_the_error_code_list_is_ignored_but_a_real_code_beside_it_counts(
    rig: Rig,
) -> None:
    account = await rig.sign_in("uid-w", WORK_TENANT)
    rig.msal.silent[f"uid-w.{WORK_TENANT}"] = {
        "error": "invalid_request",
        "error_codes": ["not-a-number", None, "65001", 3.5],
    }

    with pytest.raises(ConsentRequiredError):
        await rig.tokens.access_token(account)


async def test_the_consent_required_error_name_is_enough_without_a_code(rig: Rig) -> None:
    account = await rig.sign_in("uid-w", WORK_TENANT)
    rig.msal.silent[f"uid-w.{WORK_TENANT}"] = {"error": "consent_required"}

    with pytest.raises(ConsentRequiredError):
        await rig.tokens.access_token(account)


@pytest.mark.parametrize(
    "result",
    [
        ["not", "a", "dict"],  # type: ignore[list-item]
        {"error": "temporarily_unavailable", "error_description": "AADSTS90033 text"},
        {"error": "server_error"},
        {"error": "invalid_client", "error_codes": [7000218]},
        {"access_token": ""},  # no usable token
        {},
        {"access_token": 12345},
    ],
)
async def test_any_other_failure_is_a_plain_provider_error_with_only_its_code(
    rig: Rig, result: dict[str, Any]
) -> None:
    account = await rig.sign_in("uid-w", WORK_TENANT)
    rig.msal.silent[f"uid-w.{WORK_TENANT}"] = result

    with pytest.raises(CalendarProviderError) as raised:
        await rig.tokens.access_token(account)

    assert type(raised.value) is CalendarProviderError
    assert str(raised.value) == "error"  # the code only, never MSAL's text


@pytest.mark.parametrize(
    "method", ["get_accounts", "acquire_token_silent_with_error", "remove_account"]
)
async def test_an_exception_inside_msal_never_escapes_with_its_text(rig: Rig, method: str) -> None:
    account = await rig.sign_in("uid-w", WORK_TENANT)
    rig.msal.raise_on = {method}

    if method == "remove_account":
        with pytest.raises(RuntimeError) as sign_out_error:
            await rig.signin.sign_out(account)
        assert "sk-live" not in repr(sign_out_error.value) + repr(sign_out_error.value.__cause__)
        return
    with pytest.raises(CalendarProviderError) as raised:
        await rig.tokens.access_token(account)
    assert str(raised.value) == "error"
    assert raised.value.__cause__ is None  # `from None`: nothing leaky is chained


async def test_an_unreadable_store_makes_the_token_source_fail_plainly(rig: Rig) -> None:
    account = await rig.sign_in("uid-w", WORK_TENANT)
    rig.store.fail_on = {"msal_account_id"}

    with pytest.raises(CalendarProviderError) as raised:
        await rig.tokens.access_token(account)

    assert str(raised.value) == "error"
    assert not isinstance(raised.value.__cause__, StoreUnavailableError)


def test_the_token_source_satisfies_the_graph_providers_protocol(rig: Rig) -> None:
    source: AccessTokenSource = rig.tokens

    assert source is rig.tokens


def test_the_requested_scope_is_only_calendar_read_basic() -> None:
    assert SCOPES == ("Calendars.ReadBasic",)
    assert "offline_access" not in SCOPES  # MSAL adds it itself; passing it raises
    assert PERSONAL_TENANT_ID == "9188040d-6c67-4c5b-b112-36a304b66dad"


def make_settings(**values: str) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


# --- missing credentials --------------------------------------------------------------------------


def test_missing_credentials_give_disconnected_with_setup_text_and_no_events() -> None:
    setup = outlook_setup(Settings(_env_file=None))  # type: ignore[call-arg]

    assert setup.state == "disconnected"
    assert setup.configured is False
    assert len(setup.steps) >= 3
    joined = " ".join(setup.steps)
    for needle in ("OUTLOOK_CLIENT_ID", "Entra", OUTLOOK_CALLBACK_PATH):
        assert needle in joined  # the owner can follow the steps without opening the docs
    assert all(not step.endswith("  ") and step.strip() for step in setup.steps)


def test_a_configured_install_has_no_setup_steps() -> None:
    setup = outlook_setup(Settings(_env_file=None, outlook_client_id=CLIENT_ID))  # type: ignore[call-arg]

    assert (setup.state, setup.configured, setup.steps) == ("configured", True, ())


def test_a_bad_authority_gets_a_specific_setup_step_and_the_rest_stay_quiet() -> None:
    settings = make_settings(
        outlook_client_id=CLIENT_ID, outlook_authority="https://evil.example/common"
    )

    setup = outlook_setup(settings)

    assert setup.state == "disconnected"
    assert [step for step in setup.steps if "OUTLOOK_AUTHORITY" in step]
    assert not any(
        "OUTLOOK_CLIENT_ID" in step or "OUTLOOK_REDIRECT_URI" in step for step in setup.steps
    )


def test_a_bad_redirect_gets_a_specific_setup_step_not_a_crash() -> None:
    settings = make_settings(
        outlook_client_id=CLIENT_ID, outlook_redirect_uri="http://example.com/x"
    )

    setup = outlook_setup(settings)

    assert setup.state == "disconnected"
    assert any("OUTLOOK_REDIRECT_URI" in step for step in setup.steps)
    assert not any("OUTLOOK_CLIENT_ID" in step for step in setup.steps)  # that part is fine


# --- the REAL msal library against a stub identity provider (no network) --------------------------

AUTHORITY = "https://login.microsoftonline.com/common"
TOKEN_ENDPOINT = "https://login.test/token"


def body_text(body: object) -> str:
    if isinstance(body, bytes):
        return body.decode()
    return body if isinstance(body, str) else ""


class StubIdentityProvider(requests.Session):
    """A requests.Session that answers MSAL's discovery and token calls from memory."""

    def __init__(self, respond: Callable[[dict[str, str]], tuple[int, dict[str, Any]]]) -> None:
        super().__init__()
        self.respond = respond
        self.token_calls: list[dict[str, str]] = []
        self.other_calls: list[str] = []

    def send(self, request: requests.PreparedRequest, **kwargs: Any) -> requests.Response:
        url = request.url or ""
        status, body = 404, {}
        if "openid-configuration" in url:
            status, body = (
                200,
                {
                    "authorization_endpoint": "https://login.test/authorize",
                    "token_endpoint": TOKEN_ENDPOINT,
                    "issuer": "https://login.test/issuer",
                },
            )
        elif url.startswith(TOKEN_ENDPOINT):
            form = {k: v[0] for k, v in parse_qs(body_text(request.body)).items()}
            self.token_calls.append(form)
            status, body = self.respond(form)
        else:
            self.other_calls.append(url)
        response = requests.Response()
        response.status_code = status
        response._content = json.dumps(body).encode()  # pyright: ignore[reportPrivateUsage]
        response.headers["Content-Type"] = "application/json"
        response.url = url
        response.request = request
        response.encoding = "utf-8"
        return response


def make_jwt(claims: dict[str, Any]) -> str:
    return f"{b64({'alg': 'none'})}.{b64(claims)}.c2ln"


class RealRig:
    """A real PublicClientApplication behind our adapter, with a stub identity provider."""

    def __init__(
        self, respond: Callable[[dict[str, str], str], tuple[int, dict[str, Any]]]
    ) -> None:
        self.nonce = ""
        self.stub = StubIdentityProvider(lambda form: respond(form, self.nonce))
        self.cache = TokenCache.in_memory()
        self.client = build_msal_client(
            client_id=CLIENT_ID,
            authority=AUTHORITY,
            cache=self.cache,
            http_client=self.stub,
            instance_discovery=False,
        )
        self.store = InMemoryCalendarStore()
        self.clock = Clock()
        self.pending = PendingSignIns(self.clock)
        self.signin = OutlookSignIn(
            client=self.client,
            store=self.store,
            pending=self.pending,
            attempts=SignInAttempts(self.clock),
            redirect_uri=REDIRECT,
            clock=self.clock,
        )
        self.tokens = MsalTokenSource(self.client, self.store)

    async def begin(self, label: str = "Work") -> dict[str, list[str]]:
        started = await self.signin.start(label, "work")
        query = parse_qs(urlsplit(started.authorization_url).query)
        self.nonce = query["nonce"][0]
        self.state = query["state"][0]
        return query


def good_tokens(
    uid: str = "uid-1", tenant: str = WORK_TENANT, expires_in: int = 3600
) -> Callable[[dict[str, str], str], tuple[int, dict[str, Any]]]:
    def respond(form: dict[str, str], nonce: str) -> tuple[int, dict[str, Any]]:
        if form["grant_type"] == "refresh_token":
            return 200, {"access_token": "at-refreshed", "expires_in": 3600, "token_type": "Bearer"}
        claims = {
            "iss": "https://login.test/issuer",
            "aud": CLIENT_ID,
            "exp": 4_102_444_800,
            "iat": 1_700_000_000,
            "nonce": nonce,
            "tid": tenant,
            "oid": uid,
            "sub": uid,
            "preferred_username": f"{uid}@example.test",
        }
        return 200, {
            "access_token": "at-first",  # pragma: allowlist secret
            "refresh_token": "rt-first",  # pragma: allowlist secret
            "expires_in": expires_in,
            "token_type": "Bearer",
            "scope": "Calendars.ReadBasic",
            "id_token": make_jwt(claims),
            "client_info": b64({"uid": uid, "utid": tenant}),
        }

    return respond


async def test_real_msal_sends_a_matching_s256_verifier_the_right_scope_and_no_secret() -> None:
    real = RealRig(good_tokens())

    query = await real.begin()
    outcome = await real.signin.complete({"code": "the-auth-code", "state": real.state})

    assert outcome.status == "connected"
    assert query["code_challenge_method"] == ["S256"]
    assert query["client_id"] == [CLIENT_ID]
    assert query["redirect_uri"] == [REDIRECT]
    assert query["prompt"] == ["select_account"]
    assert "Calendars.ReadBasic" in query["scope"][0]
    (exchange,) = real.stub.token_calls
    assert exchange["grant_type"] == "authorization_code"
    assert exchange["code"] == "the-auth-code"
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(exchange["code_verifier"].encode()).digest())
        .decode()
        .rstrip("=")
    )
    assert challenge == query["code_challenge"][0]  # the verifier really matches the challenge
    assert "client_secret" not in exchange  # a public client has none
    assert exchange["client_id"] == CLIENT_ID
    assert real.stub.other_calls == []  # nothing but discovery and the token endpoint


async def test_real_msal_gives_the_account_its_home_account_id_and_tenant_kind() -> None:
    work = RealRig(good_tokens("uid-1", WORK_TENANT))
    personal = RealRig(good_tokens("uid-2", PERSONAL_TENANT_ID))

    await work.begin()
    await personal.begin()
    one = await work.signin.complete({"code": "c", "state": work.state})
    two = await personal.signin.complete({"code": "c", "state": personal.state})

    assert one.account_id is not None
    assert two.account_id is not None
    assert await work.store.msal_account_id(one.account_id) == f"uid-1.{WORK_TENANT}"
    stored = await personal.store.get_account(two.account_id)
    assert stored is not None
    assert stored.tenant_kind == "personal"


async def test_real_msal_state_mismatch_is_a_failed_sign_in() -> None:
    real = RealRig(good_tokens())
    await real.begin()
    entry = real.pending.claim(real.state)
    assert entry is not None
    real.pending.add("forged-state", entry)  # stored under the wrong key

    outcome = await real.signin.complete({"code": "c", "state": "forged-state"})

    assert outcome.status == "failed"  # MSAL itself refuses a state that is not the flow's
    assert real.stub.token_calls == []  # and it never reached the token endpoint


async def _real_rig_with_expiring_token(
    refresh_answer: dict[str, tuple[int, dict[str, Any]]],
) -> tuple[RealRig, UUID]:
    """Sign in through real MSAL with an access token that expires at once, so every later
    `access_token` call has to refresh. `refresh_answer` says how Microsoft answers the refresh."""

    def respond(form: dict[str, str], nonce: str) -> tuple[int, dict[str, Any]]:
        if form["grant_type"] == "refresh_token" and refresh_answer:
            return refresh_answer["refresh"]
        return good_tokens(expires_in=1)(form, nonce)

    real = RealRig(respond)
    await real.begin()
    outcome = await real.signin.complete({"code": "c", "state": real.state})
    assert outcome.account_id is not None
    return real, outcome.account_id


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (
            (
                400,
                {
                    "error": "invalid_grant",
                    "error_codes": [70008],
                    "error_description": "AADSTS70008",
                },
            ),
            SignInExpiredError,
        ),
        (
            (
                400,
                {
                    "error": "invalid_grant",
                    "error_codes": [50173],
                    "error_description": "AADSTS50173",
                },
            ),
            SignInExpiredError,
        ),
        (
            (
                400,
                {
                    "error": "invalid_grant",
                    "error_codes": [65001],
                    "error_description": "AADSTS65001",
                },
            ),
            ConsentRequiredError,
        ),
        (
            (
                400,
                {
                    "error": "invalid_request",
                    "error_codes": [90094],
                    "error_description": "AADSTS90094",
                },
            ),
            ConsentRequiredError,
        ),
        (
            (400, {"error": "consent_required", "error_description": "needs consent"}),
            ConsentRequiredError,
        ),
        (
            (
                500,
                {"error": "server_error", "error_description": "AADSTS500 text that must not leak"},
            ),
            CalendarProviderError,
        ),
    ],
)
async def test_real_msal_refresh_failures_map_to_the_right_error(
    answer: tuple[int, dict[str, Any]], expected: type[CalendarProviderError]
) -> None:
    real, account = await _real_rig_with_expiring_token({"refresh": answer})

    with pytest.raises(expected) as raised:
        await real.tokens.access_token(account)

    assert type(raised.value) is expected  # exactly this error, not a subclass or a neighbour
    assert str(raised.value) == expected.code  # the code only: Microsoft's text is dropped
    assert all(call.get("client_id") == CLIENT_ID for call in real.stub.token_calls)
    assert all("client_secret" not in call for call in real.stub.token_calls)


async def test_real_msal_silent_token_refreshes_when_microsoft_is_healthy() -> None:
    real, account = await _real_rig_with_expiring_token({})  # no failure injected

    token = await real.tokens.access_token(account)

    assert token == "at-refreshed"  # pragma: allowlist secret
    assert [c["grant_type"] for c in real.stub.token_calls] == [
        "authorization_code",
        "refresh_token",
    ]


async def test_real_msal_serves_a_fresh_token_from_its_cache_without_calling_microsoft() -> None:
    real = RealRig(good_tokens(expires_in=3600))
    await real.begin()
    outcome = await real.signin.complete({"code": "c", "state": real.state})
    assert outcome.account_id is not None
    calls_after_sign_in = len(real.stub.token_calls)

    first = await real.tokens.access_token(outcome.account_id)
    second = await real.tokens.access_token(outcome.account_id)

    assert first == second == "at-first"  # pragma: allowlist secret
    assert len(real.stub.token_calls) == calls_after_sign_in  # the cache answered, not Microsoft


async def test_real_msal_consent_block_at_the_token_endpoint_is_consent_required() -> None:
    def respond(form: dict[str, str], nonce: str) -> tuple[int, dict[str, Any]]:
        return 400, {
            "error": "invalid_grant",
            "error_codes": [90094],
            "error_description": "AADSTS90094: admin consent is required",
        }

    real = RealRig(respond)
    await real.begin()

    outcome = await real.signin.complete({"code": "c", "state": real.state})

    assert outcome.status == "consent_required"
    assert await real.store.list_accounts() == []


async def test_real_msal_two_accounts_in_one_cache_sign_out_removes_only_one() -> None:
    sequence = iter([("uid-w", WORK_TENANT), ("uid-p", PERSONAL_TENANT_ID)])
    current: dict[str, str] = {}

    def respond(form: dict[str, str], nonce: str) -> tuple[int, dict[str, Any]]:
        return good_tokens(current["uid"], current["tenant"])(form, nonce)

    real = RealRig(respond)
    accounts: list[UUID] = []
    for uid, tenant in sequence:
        current.update(uid=uid, tenant=tenant)
        await real.begin(label=uid)
        outcome = await real.signin.complete({"code": "c", "state": real.state})
        assert outcome.account_id is not None
        accounts.append(outcome.account_id)
    assert {a["home_account_id"] for a in real.client.get_accounts()} == {
        f"uid-w.{WORK_TENANT}",
        f"uid-p.{PERSONAL_TENANT_ID}",
    }

    await real.signin.sign_out(accounts[0])

    assert [a["home_account_id"] for a in real.client.get_accounts()] == [
        f"uid-p.{PERSONAL_TENANT_ID}"
    ]
    assert await real.tokens.access_token(accounts[1]) == "at-first"  # pragma: allowlist secret
    with pytest.raises(SignInExpiredError):
        await real.tokens.access_token(accounts[0])
