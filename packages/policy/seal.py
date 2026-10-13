"""Proof that an AuthorizedAction was minted by the ActionGate and not built by hand."""

import hashlib
import hmac
import secrets
from uuid import UUID

from packages.policy.models import AuthorizedAction
from packages.tools.calls import ValidatedCall, compute_fingerprint


class ActionSealer:
    """HMAC over what an action authorizes, keyed by a secret that exists only in this process.

    The gate signs; the executor verifies with the same instance. The fingerprint is recomputed
    from the tool name and arguments, so altering either invalidates the seal.
    """

    def __init__(self) -> None:
        self._key = secrets.token_bytes(32)

    def sign(self, call: ValidatedCall, via: str, request_id: UUID | None) -> str:
        fingerprint = compute_fingerprint(call.spec.name, call.arguments)
        message = "|".join((fingerprint, call.idempotency_key or "", via, str(request_id or "")))
        return hmac.new(self._key, message.encode(), hashlib.sha256).hexdigest()

    def is_genuine(self, action: AuthorizedAction) -> bool:
        expected = self.sign(action.call, action.via, action.request_id)
        return hmac.compare_digest(action.seal.encode(), expected.encode())
