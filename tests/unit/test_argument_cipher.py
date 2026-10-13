import pytest
from cryptography.fernet import Fernet

from packages.policy.crypto import ArgumentCipher, UnreadableArgumentsError

ARGUMENTS = {"to": "a@b.c", "subject": "hi", "token": "hunter2", "nested": {"n": [1, 2]}}


def new_cipher() -> ArgumentCipher:
    return ArgumentCipher(Fernet.generate_key().decode())


def test_sealed_arguments_round_trip() -> None:
    cipher = new_cipher()

    assert cipher.open(cipher.seal(ARGUMENTS)) == ARGUMENTS


def test_sealed_text_does_not_contain_the_plaintext() -> None:
    sealed = new_cipher().seal(ARGUMENTS)

    assert "hunter2" not in sealed
    assert "subject" not in sealed


def test_another_key_cannot_open_it() -> None:
    sealed = new_cipher().seal(ARGUMENTS)

    with pytest.raises(UnreadableArgumentsError):
        new_cipher().open(sealed)


def test_tampered_text_cannot_be_opened() -> None:
    cipher = new_cipher()
    sealed = cipher.seal(ARGUMENTS)
    tampered = sealed[:-4] + ("AAAA" if not sealed.endswith("AAAA") else "BBBB")

    with pytest.raises(UnreadableArgumentsError):
        cipher.open(tampered)


def test_garbage_cannot_be_opened() -> None:
    with pytest.raises(UnreadableArgumentsError):
        new_cipher().open("not a token")


def test_invalid_key_is_rejected_without_echoing_it() -> None:
    with pytest.raises(ValueError, match="ENCRYPTION_MASTER_KEY") as info:
        ArgumentCipher("definitely-not-a-fernet-key")

    assert "definitely-not-a-fernet-key" not in str(info.value)
