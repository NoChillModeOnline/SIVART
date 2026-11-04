"""Signed browser session cookies, minted from the owner token.

The signing key is derived from the owner token, so rotating the token ends every session. Each
cookie also carries a generation number; signing out raises the signer's generation, which ends
every cookie issued before it, including a copied one. The generation starts at the process start
time, so restarting the API ends sessions too (a revoked cookie can never come back to life).
The cookie grants exactly what the bearer token grants, no more.
"""

import hashlib
import hmac
from collections.abc import Callable
from datetime import datetime, timedelta

from pydantic import SecretStr

SESSION_COOKIE = "sivart_session"
CSRF_HEADER = (
    "x-sivart-csrf"  # required on cookie-authenticated writes; a browser form cannot set it
)


def small_int(text: str) -> int | None:
    """The number in `text`, or None. ASCII digits only and short: int() rejects the rest."""
    return int(text) if text.isascii() and text.isdigit() and len(text) < 12 else None


class SessionSigner:
    def __init__(
        self, owner_token: SecretStr, *, ttl: timedelta, clock: Callable[[], datetime]
    ) -> None:
        self._key = hashlib.sha256(
            b"sivart-session-v1:" + owner_token.get_secret_value().encode()
        ).digest()
        self.ttl = ttl
        self._clock = clock
        self._generation = int(clock().timestamp())

    def _sign(self, generation: int, expires: int) -> str:
        message = f"session:{generation}:{expires}".encode()
        return hmac.new(self._key, message, hashlib.sha256).hexdigest()

    def issue(self) -> tuple[str, datetime]:
        expires_at = self._clock() + self.ttl
        expires = int(expires_at.timestamp())
        generation = self._generation
        return f"{generation}.{expires}.{self._sign(generation, expires)}", expires_at

    def valid(self, value: str) -> bool:
        parts = value.split(".")
        if len(parts) != 3:
            return False
        generation, expires = small_int(parts[0]), small_int(parts[1])
        if generation is None or expires is None:
            return False
        if not hmac.compare_digest(parts[2].encode(), self._sign(generation, expires).encode()):
            return False
        return generation == self._generation and expires > int(self._clock().timestamp())

    def revoke_all(self) -> None:
        """End every session issued so far. Later logins get a new generation and work."""
        self._generation += 1
