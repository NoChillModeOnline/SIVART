"""Signed browser session cookies, minted from the owner token. No server-side session state.

The signing key is derived from the owner token, so rotating the token ends every session.
The cookie carries only an expiry; it grants exactly what the bearer token grants, no more.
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


class SessionSigner:
    def __init__(
        self, owner_token: SecretStr, *, ttl: timedelta, clock: Callable[[], datetime]
    ) -> None:
        self._key = hashlib.sha256(
            b"sivart-session-v1:" + owner_token.get_secret_value().encode()
        ).digest()
        self.ttl = ttl
        self._clock = clock

    def _sign(self, expires: int) -> str:
        return hmac.new(self._key, f"session:{expires}".encode(), hashlib.sha256).hexdigest()

    def issue(self) -> tuple[str, datetime]:
        expires_at = self._clock() + self.ttl
        expires = int(expires_at.timestamp())
        return f"{expires}.{self._sign(expires)}", expires_at

    def valid(self, value: str) -> bool:
        expires_text, _, signature = value.partition(".")
        if not expires_text.isdigit():
            return False
        expires = int(expires_text)
        if not hmac.compare_digest(signature.encode(), self._sign(expires).encode()):
            return False
        return expires > int(self._clock().timestamp())
