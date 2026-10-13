"""Proof that an AuthorizedAction was minted by the ActionGate and not built by hand."""

import hashlib
import hmac
import secrets
from datetime import datetime
from uuid import UUID

from packages.policy.models import AuthorizedAction
from packages.tools.calls import ValidatedCall, compute_fingerprint


class ActionSealer:
    """HMAC over what an action authorizes, keyed by a secret that exists only in this process.

    The gate signs; the executor verifies with the same instance. The fingerprint is recomputed
    from the tool name and arguments, so altering either invalidates the seal. The nonce and
    issue time are covered too, which lets the executor enforce single use and a maximum age.
    """

    def __init__(self) -> None:
        self._key = secrets.token_bytes(32)

    def sign(
        self,
        call: ValidatedCall,
        via: str,
        request_id: UUID | None,
        nonce: str,
        issued_at: datetime,
    ) -> str:
        parts = (
            compute_fingerprint(call.spec.name, call.arguments),
            call.idempotency_key or "",
            via,
            str(request_id or ""),
            nonce,
            issued_at.isoformat(),
        )
        return hmac.new(self._key, "|".join(parts).encode(), hashlib.sha256).hexdigest()

    def is_genuine(self, action: AuthorizedAction) -> bool:
        expected = self.sign(
            action.call, action.via, action.request_id, action.nonce, action.issued_at
        )
        return hmac.compare_digest(action.seal.encode(), expected.encode())
