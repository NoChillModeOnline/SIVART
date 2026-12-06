"""Sign-in app credentials the owner pastes into Integrations: what is accepted and how it is kept.

The values are checked before they are kept, read back through the same checks, and never appear in
a repr. Storage is the encrypted token store when the platform has one, else memory only; there is
no plaintext fallback (ADR 0008).
"""

from typing import Any

import pytest

from packages.calendar.auth.clients import (
    SavedClients,
    checked_google_id,
    checked_google_secret,
    checked_outlook_id,
    checked_tenant,
)
from packages.calendar.auth.tokens import RefreshTokenVault
from tests.calendar_rig import MemoryPersistence

GUID = "0f1e2d3c-4b5a-4968-8776-655443322110"
GOOGLE_ID = "1234567890-abcdefghijklmnop.apps.googleusercontent.com"
GOOGLE_SECRET = "GOCSPX-abcdefgh_ijkl-mnop"  # pragma: allowlist secret


# --- what is accepted -----------------------------------------------------------------------------


@pytest.mark.parametrize("value", [GUID, GUID.upper(), f"  {GUID}\n"])
def test_an_entra_application_id_is_a_guid_trimmed(value: str) -> None:
    assert checked_outlook_id(value) == value.strip()


@pytest.mark.parametrize(
    "value",
    [
        "",
        "   ",
        "not-a-guid",
        GUID + "0",
        f"{GUID}/../x",
        "0f1e2d3c4b5a49688776655443322110",  # pragma: allowlist secret  (a GUID without hyphens)
        7,
        None,
    ],
)
def test_anything_else_is_not_an_entra_application_id(value: Any) -> None:
    assert checked_outlook_id(value) is None


def test_a_google_client_id_ends_in_the_googleusercontent_domain() -> None:
    assert checked_google_id(f" {GOOGLE_ID} ") == GOOGLE_ID
    for bad in [
        "desktop-client",
        "",
        GOOGLE_ID + ".evil.example",
        "a b.apps.googleusercontent.com",
        3,
    ]:
        assert checked_google_id(bad) is None


def test_a_google_client_secret_is_one_plain_word() -> None:
    secret = checked_google_secret(f"  {GOOGLE_SECRET} ")
    assert secret is not None
    assert secret.get_secret_value() == GOOGLE_SECRET
    for bad in ["", "short", "has space inside", "x" * 129, "bad;char12345", 5, None]:
        assert checked_google_secret(bad) is None


def test_a_secret_is_masked_in_its_repr() -> None:
    secret = checked_google_secret(GOOGLE_SECRET)
    assert secret is not None
    assert GOOGLE_SECRET not in repr(secret)
    assert GOOGLE_SECRET not in str(secret)


# --- how it is kept -------------------------------------------------------------------------------


def test_nothing_is_saved_until_something_is_saved() -> None:
    saved = SavedClients(RefreshTokenVault(None))
    assert saved.outlook() is None
    assert saved.google() is None


def test_saved_credentials_come_back_and_clearing_removes_them() -> None:
    saved = SavedClients(RefreshTokenVault(None))

    saved.save_outlook(GUID)
    saved.save_google(GOOGLE_ID, GOOGLE_SECRET)

    assert saved.outlook() == GUID
    google = saved.google()
    assert google is not None
    assert (google[0], google[1].get_secret_value()) == (GOOGLE_ID, GOOGLE_SECRET)
    saved.clear("outlook")
    assert saved.outlook() is None
    assert saved.google() is not None  # the other provider is untouched
    saved.clear("google")
    assert saved.google() is None


def test_google_needs_both_halves() -> None:
    vault = RefreshTokenVault(None)
    vault.put("google.client_id", GOOGLE_ID)  # the secret never arrived

    assert SavedClients(vault).google() is None


def test_what_is_read_back_is_checked_again() -> None:
    vault = RefreshTokenVault(None)
    vault.put("outlook.client_id", "../../etc/passwd")
    vault.put("google.client_id", "evil")
    vault.put("google.client_secret", "x")  # pragma: allowlist secret

    saved = SavedClients(vault)

    assert saved.outlook() is None
    assert saved.google() is None


def test_the_store_is_the_encrypted_file_when_there_is_one() -> None:
    file = MemoryPersistence()
    first = SavedClients(RefreshTokenVault(file))
    first.save_outlook(GUID)

    again = SavedClients(RefreshTokenVault(file))  # a restart

    assert again.outlook() == GUID
    assert again.status.persisted is True
    assert again.status.reason == "encrypted"


def test_without_encryption_the_store_is_memory_only_and_says_so() -> None:
    saved = SavedClients(RefreshTokenVault(None))
    saved.save_google(GOOGLE_ID, GOOGLE_SECRET)

    assert saved.status.persisted is False
    assert saved.status.reason == "memory_only"
    assert SavedClients(RefreshTokenVault(None)).google() is None  # a restart forgets it


TENANT = "7c9e6679-7425-40de-944b-e07fc1f90ae7"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (TENANT, TENANT),
        (f"  {TENANT.upper()} ", TENANT),
        ("common", "common"),
        ("Organizations", "organizations"),
        ("consumers", "consumers"),
    ],
)
def test_a_tenant_is_a_directory_id_or_a_named_audience_lowercased(
    value: str, expected: str
) -> None:
    assert checked_tenant(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        " ",
        "contoso.onmicrosoft.com",
        f"{TENANT}/x",
        f"{TENANT}?x=1",
        "../common",
        "a b",
        5,
        None,
    ],
)
def test_anything_else_is_not_a_tenant(value: Any) -> None:
    assert checked_tenant(value) is None


def test_a_saved_tenant_comes_back_and_is_cleared_with_the_app_id() -> None:
    saved = SavedClients(RefreshTokenVault(None))
    assert saved.tenant() is None

    saved.save_outlook(GUID, TENANT)
    assert saved.tenant() == TENANT
    saved.save_outlook(GUID, None)  # saving without one forgets an earlier one
    assert saved.tenant() is None
    saved.save_outlook(GUID, "organizations")
    saved.clear("outlook")
    assert (saved.outlook(), saved.tenant()) == (None, None)


def test_a_tenant_read_back_is_checked_again() -> None:
    vault = RefreshTokenVault(None)
    vault.put("outlook.tenant", "https://evil.example/x")

    assert SavedClients(vault).tenant() is None
