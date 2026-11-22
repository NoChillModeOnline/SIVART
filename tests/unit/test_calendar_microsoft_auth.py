"""Microsoft sign-in, reconnect, disconnect and tokens, against a fake MSAL (ADR 0007)."""

from datetime import timedelta
from typing import Any

import pytest

from packages.calendar.auth.microsoft import (
    PERSONAL_TENANT_ID,
    SCOPES,
    SHARED_SCOPE,
    LazyMsalClient,
    MsalClient,
    microsoft_setup,
    scopes_for,
)
from packages.calendar.models import ConnectionStatus
from packages.calendar.provider import ConsentRequiredError, ProviderError, ReconnectRequiredError
from packages.core.settings import Settings
from tests.calendar_rig import SCHOOL_TENANT, WORK_TENANT, FakeMsal, Rig, granted


async def test_start_always_shows_the_account_picker_and_asks_only_for_read_basic() -> None:
    rig = Rig()
    await rig.start()
    flow = rig.msal.initiated[-1]
    assert flow["prompt"] == "select_account"
    assert flow["scope"] == list(SCOPES)
    assert "login_hint" not in flow


@pytest.mark.parametrize(("hint", "sent"), [("Ana@Contoso.com", "ana@contoso.com"), ("junk", None)])
async def test_a_plausible_email_hint_is_sent_lowercased_and_junk_is_dropped(
    hint: str, sent: str | None
) -> None:
    rig = Rig()
    await rig.start(login_hint=hint)
    assert rig.msal.initiated[-1].get("login_hint") == sent


async def test_a_sign_in_stores_the_connection_with_its_confirmed_email() -> None:
    rig = Rig()
    connection_id = await rig.sign_in("uid-a", email="Ana@Contoso.com")
    connection = await rig.store.get_connection(connection_id)
    assert connection is not None
    assert (connection.provider, connection.kind, connection.email) == (
        "outlook",
        "work",
        "ana@contoso.com",
    )
    assert await rig.store.subject_of(connection_id) == f"uid-a.{WORK_TENANT}"
    assert rig.attempts.recent()[0].status == "connected"


async def test_a_personal_account_is_recognised_by_its_tenant() -> None:
    rig = Rig()
    connection_id = await rig.sign_in("uid-p", tenant=PERSONAL_TENANT_ID)
    connection = await rig.store.get_connection(connection_id)
    assert connection is not None
    assert connection.kind == "personal"


async def test_a_second_account_is_a_second_connection_and_the_same_one_is_revived() -> None:
    rig = Rig()
    first = await rig.sign_in("uid-a", email="a@contoso.com")
    second = await rig.sign_in("uid-b", tenant=SCHOOL_TENANT, label="School")
    assert first != second
    await rig.store.update_connection(
        first, at=rig.clock(), status=ConnectionStatus.RECONNECT_REQUIRED
    )

    again = await rig.sign_in("uid-a", email="a.new@contoso.com", label="ignored")

    assert again == first
    revived = await rig.store.get_connection(first)
    assert revived is not None
    assert revived.status is ConnectionStatus.CONNECTED
    assert revived.email == "a.new@contoso.com"
    assert revived.label == "Work"  # the owner's first label stays
    assert len(await rig.store.list_connections()) == 2


@pytest.mark.parametrize(
    ("params", "status"),
    [
        ({"error": "access_denied"}, "abandoned"),
        ({"error": "consent_required"}, "consent_required"),
        (
            {"error": "invalid_request", "error_description": "AADSTS65001: no consent"},
            "consent_required",
        ),
        ({"error": "server_error"}, "failed"),
    ],
)
async def test_an_error_redirect_is_classified_without_asking_microsoft(
    params: dict[str, str], status: str
) -> None:
    rig = Rig()
    state = await rig.start()
    outcome = await rig.signin.complete({**params, "state": state})
    assert outcome.status == status
    assert rig.msal.exchanged == 0
    assert await rig.store.list_connections() == []


async def test_a_state_is_single_use_expires_and_must_be_ours() -> None:
    rig = Rig()
    rig.msal.exchange = granted("uid-a")
    state = await rig.start()
    assert (await rig.signin.complete({"code": "c", "state": state})).status == "connected"
    assert (await rig.signin.complete({"code": "c", "state": state})).status == "rejected"
    assert (await rig.signin.complete({"code": "c", "state": "not ours"})).status == "rejected"
    late = await rig.start()
    rig.clock.now += timedelta(minutes=11)
    assert (await rig.signin.complete({"code": "c", "state": late})).status == "rejected"


async def test_a_leaky_msal_failure_ends_as_failed_with_no_text() -> None:
    rig = Rig()
    state = await rig.start()
    rig.msal.raise_on.add("acquire_token_by_auth_code_flow")
    outcome = await rig.signin.complete({"code": "c", "state": state})
    assert outcome.status == "failed"
    assert "sk-live" not in repr(outcome)
    assert "sk-live" not in repr(rig.attempts.recent())


async def test_a_start_failure_is_a_plain_runtime_error() -> None:
    rig = Rig()
    rig.msal.raise_on.add("initiate_auth_code_flow")
    with pytest.raises(RuntimeError) as raised:
        await rig.start()
    assert "sk-live" not in str(raised.value)


async def test_each_connection_gets_its_own_token() -> None:
    rig = Rig()
    first, second = await rig.sign_in("uid-a"), await rig.sign_in("uid-b")
    assert await rig.tokens.access_token(first) == f"at-for-uid-a.{WORK_TENANT}"
    assert await rig.tokens.access_token(second) == f"at-for-uid-b.{WORK_TENANT}"


@pytest.mark.parametrize(
    ("silent", "error"),
    [
        (None, ReconnectRequiredError),
        ({"error": "invalid_grant"}, ReconnectRequiredError),
        ({"error": "x", "error_codes": [700082]}, ReconnectRequiredError),
        ({"error": "consent_required"}, ConsentRequiredError),
        ({"error": "x", "error_codes": [65001]}, ConsentRequiredError),
        ({"error": "temporarily_unavailable"}, ProviderError),
    ],
)
async def test_token_failures_map_to_what_the_owner_must_do(
    silent: dict[str, Any] | None, error: type[ProviderError]
) -> None:
    rig = Rig()
    connection_id = await rig.sign_in("uid-a")
    rig.msal.silent[f"uid-a.{WORK_TENANT}"] = silent
    with pytest.raises(error):
        await rig.tokens.access_token(connection_id)


async def test_disconnecting_one_account_leaves_the_others_signed_in() -> None:
    rig = Rig()
    first, second = await rig.sign_in("uid-a"), await rig.sign_in("uid-b")

    await rig.signin.disconnect(first)

    gone, kept = await rig.store.get_connection(first), await rig.store.get_connection(second)
    assert gone is not None
    assert gone.status is ConnectionStatus.DISCONNECTED
    assert kept is not None
    assert kept.status is ConnectionStatus.CONNECTED
    with pytest.raises(ReconnectRequiredError):
        await rig.tokens.access_token(first)
    assert await rig.tokens.access_token(second)


async def test_a_failed_sign_out_keeps_the_connection() -> None:
    rig = Rig()
    connection_id = await rig.sign_in("uid-a")
    rig.msal.raise_on.add("get_accounts")
    with pytest.raises(RuntimeError):
        await rig.signin.disconnect(connection_id)
    kept = await rig.store.get_connection(connection_id)
    assert kept is not None
    assert kept.status is ConnectionStatus.CONNECTED


def test_the_shared_scope_is_added_only_when_mailboxes_are_configured() -> None:
    plain = Settings(_env_file=None)  # type: ignore[call-arg]
    shared = Settings(_env_file=None, outlook_shared_mailboxes="team@example.test")  # type: ignore[call-arg]
    assert scopes_for(plain) == SCOPES
    assert scopes_for(shared) == (*SCOPES, SHARED_SCOPE)


def test_setup_steps_until_a_client_id_is_configured() -> None:
    missing = microsoft_setup(Settings(_env_file=None))  # type: ignore[call-arg]
    assert not missing.configured
    assert "Calendars.ReadBasic" in " ".join(missing.steps)
    ready = microsoft_setup(
        Settings(_env_file=None, outlook_client_id="0f1e2d3c-4b5a-4968-8776-655443322110")  # type: ignore[call-arg]
    )
    assert ready.configured
    assert ready.steps == ()


def test_the_lazy_client_builds_once_and_retries_a_failed_build() -> None:
    built: list[int] = []

    def factory() -> MsalClient:
        built.append(1)
        if len(built) == 1:
            raise RuntimeError("network")
        return FakeMsal()

    lazy = LazyMsalClient(factory)
    with pytest.raises(RuntimeError):
        lazy.get_accounts()
    assert lazy.get_accounts() == []
    lazy.get_accounts()
    assert len(built) == 2
