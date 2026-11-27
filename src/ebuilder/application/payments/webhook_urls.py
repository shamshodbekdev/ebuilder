"""Signed per-deposit webhook URLs.

Checkout.uz does not sign its webhook calls. Each invoice is therefore created with its own
webhook URL that carries an HMAC of the deposit id under a secret only we know. A request
without a valid token is rejected before any business logic runs. Even with a valid token the
request body is never trusted: it only triggers a server-to-server status check.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ebuilder.domain.billing.entities import DepositId

_TOKEN_BYTES = 16  # 128-bit tag: far beyond brute-force range for an online endpoint


class WebhookTokenSigner:
    def __init__(self, secret: bytes) -> None:
        if len(secret) < 32:
            raise ValueError("webhook secret must be at least 32 bytes")
        self._secret = secret

    def sign(self, deposit_id: DepositId) -> str:
        digest = hmac.new(self._secret, f"checkout:{deposit_id}".encode(), hashlib.sha256)
        return base64.urlsafe_b64encode(digest.digest()[:_TOKEN_BYTES]).rstrip(b"=").decode()

    def verify(self, deposit_id: DepositId, token: str) -> bool:
        return hmac.compare_digest(self.sign(deposit_id), token)


class CheckoutWebhookUrls:
    PATH_PREFIX = "/payments/checkout/webhook"

    def __init__(self, public_url: str, signer: WebhookTokenSigner) -> None:
        self._base = public_url.rstrip("/")
        self._signer = signer

    def for_deposit(self, deposit_id: DepositId) -> str:
        return f"{self._base}{self.PATH_PREFIX}/{deposit_id}/{self._signer.sign(deposit_id)}"
