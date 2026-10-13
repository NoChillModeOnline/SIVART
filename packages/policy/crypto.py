"""Encryption at rest for the original arguments of calls that are waiting for approval."""

import json
from collections.abc import Mapping
from typing import Any, cast

from cryptography.fernet import Fernet, InvalidToken


class UnreadableArgumentsError(Exception):
    """Stored arguments could not be decrypted (wrong key, tampering, or not a token)."""


class ArgumentCipher:
    """Fernet (AES-128-CBC + HMAC-SHA256) keyed by ENCRYPTION_MASTER_KEY.

    Decrypted arguments are still re-validated and fingerprint-checked by the gate, so a
    ciphertext moved between approvals is caught even though Fernet has no associated data.
    """

    def __init__(self, key: str) -> None:
        try:
            self._fernet = Fernet(key.encode())
        except (ValueError, TypeError):
            # Never echo the key, not even a malformed one.
            raise ValueError("ENCRYPTION_MASTER_KEY is not a valid Fernet key") from None

    def seal(self, arguments: Mapping[str, Any]) -> str:
        plaintext = json.dumps(arguments, sort_keys=True, separators=(",", ":"))
        return self._fernet.encrypt(plaintext.encode()).decode()

    def open(self, sealed: str) -> dict[str, Any]:
        try:
            loaded: object = json.loads(self._fernet.decrypt(sealed.encode()))
        except (InvalidToken, ValueError, TypeError):
            raise UnreadableArgumentsError from None
        if not isinstance(loaded, dict):
            raise UnreadableArgumentsError
        return cast("dict[str, Any]", loaded)
